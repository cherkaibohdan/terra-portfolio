"""Bounded triangle geometry and conservative, winding-independent surface roles.

The labels are geometric draft evidence, not semantic truth: ``floor`` is a lower
observed surface with another surface above it, not proof of walkable ground.
Single surfaces, intersecting geometry, and stacked levels stay ambiguous. Nothing
in this module infers geology, north, survey registration, or units from a file.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import struct

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components


@dataclass
class MeshData:
    vertices: np.ndarray
    faces: np.ndarray
    face_normals: np.ndarray
    face_centers: np.ndarray
    face_areas: np.ndarray
    face_adjacency: np.ndarray
    component_ids: np.ndarray
    stats: dict = field(default_factory=dict)

    @property
    def bounds(self) -> np.ndarray:
        return np.array([self.vertices.min(axis=0), self.vertices.max(axis=0)])


@dataclass
class SurfaceClassification:
    floor: np.ndarray
    wall: np.ndarray
    ceiling: np.ndarray
    ambiguous: np.ndarray
    region_ids: np.ndarray
    lower_z: np.ndarray
    upper_z: np.ndarray
    stats: dict = field(default_factory=dict)
    # Number of distinct observed vertical surfaces at each queried face center.
    # -1 means not queried (vertical/transition facet or exhausted work budget).
    layer_count: np.ndarray | None = None


def _positive_limit(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return int(value)


def _adjacency(faces: np.ndarray) -> tuple[np.ndarray, int, int]:
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    owner = np.tile(np.arange(len(faces)), 3)
    order = np.lexsort((edges[:, 1], edges[:, 0]))
    edges, owner = edges[order], owner[order]
    starts = np.r_[0, np.flatnonzero(np.any(edges[1:] != edges[:-1], axis=1)) + 1]
    counts = np.diff(np.r_[starts, len(edges)])
    # A star connects every face on a non-manifold edge without quadratic pairs.
    repeat = np.repeat(owner[starts], counts)
    not_first = np.ones(len(edges), bool)
    not_first[starts] = False
    pairs = np.column_stack([repeat[not_first], owner[not_first]])
    return pairs, int(np.sum(counts == 1)), int(np.sum(counts > 2))


def _components(n_faces, adjacency):
    if not len(adjacency):
        return np.arange(n_faces, dtype=np.int32)
    graph = sparse.coo_matrix((np.ones(len(adjacency), dtype=np.uint8),
                               (adjacency[:, 0], adjacency[:, 1])), shape=(n_faces, n_faces)).tocsr()
    return connected_components(graph, directed=False, return_labels=True)[1]


def mesh_from_arrays(vertices, faces, *, y_up=False, max_vertices=1_000_000,
                     max_faces=2_000_000) -> MeshData:
    """Validate a triangle mesh without merging vertices, decimating, or fixing it.

    Non-finite vertices, non-integral/out-of-range faces and zero-area faces raise
    ValueError. Negative scale/winding is allowed. Exact input edge connectivity
    is preserved; a triangle soup remains a triangle soup. ``y_up`` rotates
    (x, y, z) to (x, -z, y); no scale/unit conversion is performed.
    """
    max_vertices = _positive_limit(max_vertices, 'max_vertices')
    max_faces = _positive_limit(max_faces, 'max_faces')
    v, f = np.asarray(vertices), np.asarray(faces)
    if v.ndim != 2 or v.shape[1:] != (3,) or not len(v):
        raise ValueError('vertices must be a nonempty (N, 3) array')
    if f.ndim != 2 or f.shape[1:] != (3,) or not len(f):
        raise ValueError('faces must be a nonempty (F, 3) triangle array')
    if len(v) > max_vertices or len(f) > max_faces:
        raise ValueError('mesh exceeds vertex/face limit; use a smaller input mesh')
    if not np.issubdtype(v.dtype, np.number) or np.iscomplexobj(v):
        raise ValueError('vertices must contain finite real coordinates')
    if not np.issubdtype(f.dtype, np.integer) or np.issubdtype(f.dtype, np.bool_):
        raise ValueError('face indices must have integer dtype')
    v = np.array(v, dtype=np.float64, copy=True)
    if not np.isfinite(v).all():
        raise ValueError('vertices must contain finite real coordinates')
    if np.any(f < 0) or np.any(f >= len(v)):
        raise ValueError('face indices are outside the vertex array')
    f = np.array(f, dtype=np.int64, copy=True)
    if y_up:
        v = np.column_stack([v[:, 0], -v[:, 2], v[:, 1]])
    centers = np.empty((len(f), 3), np.float64)
    normals = np.empty_like(centers)
    areas = np.empty(len(f), np.float64)
    # Chunk to avoid materializing the complete F*3*3 triangle array.
    for start in range(0, len(f), 100_000):
        sl = slice(start, start + 100_000)
        tri = v[f[sl]]
        with np.errstate(over='ignore', invalid='ignore'):
            cross = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            length = np.linalg.norm(cross, axis=1)
            centers[sl] = tri[:, 0] + ((tri[:, 1] - tri[:, 0]) + (tri[:, 2] - tri[:, 0])) / 3
        if not np.isfinite(length).all() or np.any(length <= np.finfo(float).tiny):
            raise ValueError('mesh contains degenerate or numerically unrepresentable triangles')
        areas[sl] = length / 2
        normals[sl] = cross / length[:, None]
    if not np.isfinite(centers).all():
        raise ValueError('mesh geometry exceeds numerical coordinate range')
    adjacency, boundaries, nonmanifold = _adjacency(f)
    components = _components(len(f), adjacency)
    stats = dict(vertex_count=len(v), face_count=len(f), component_count=int(components.max() + 1),
                 boundary_edge_count=boundaries, nonmanifold_edge_count=nonmanifold,
                 area=float(areas.sum()), bounds=np.array([v.min(0), v.max(0)]).tolist(),
                 extents=np.ptp(v, axis=0).tolist(), y_up_to_z_up=bool(y_up),
                 units='input units; no inferred scale')
    return MeshData(v, f, normals, centers, areas, adjacency, components, stats)


def _gltf_preflight(path, max_vertices, max_faces, max_file_bytes):
    """Read bounded JSON before trimesh allocates GLB buffers/textures/instances."""
    with path.open('rb') as handle:
        if path.suffix.lower() == '.glb':
            header = handle.read(20)
            if len(header) != 20:
                raise ValueError('invalid GLB header')
            magic, version, total, length, kind = struct.unpack('<4s4I', header)
            if magic != b'glTF' or version != 2 or kind != 0x4E4F534A:
                raise ValueError('expected a glTF 2 binary with JSON first chunk')
            if total != path.stat().st_size or length > min(max_file_bytes, 16 * 1024**2):
                raise ValueError('invalid or oversized GLB JSON/header')
            document = json.loads(handle.read(length))
        else:
            if path.stat().st_size > 16 * 1024**2:
                raise ValueError('glTF JSON exceeds metadata limit')
            document = json.load(handle)
    accessors = document.get('accessors', [])
    mesh_sizes = []
    for mesh in document.get('meshes', []):
        nv = nf = 0
        for primitive in mesh.get('primitives', []):
            if primitive.get('mode', 4) != 4:
                raise ValueError('only triangle mesh primitives are supported')
            try:
                count = int(accessors[primitive['attributes']['POSITION']]['count'])
                indices = int(accessors[primitive['indices']]['count']) if 'indices' in primitive else count
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                raise ValueError('invalid glTF mesh accessor metadata') from exc
            if count < 1 or indices < 3 or indices % 3:
                raise ValueError('invalid glTF triangle/vertex counts')
            nv += count
            nf += indices // 3
        mesh_sizes.append((nv, nf))
    # Count declared instances even if an unused scene references them. Conservative
    # rejection is preferable to allocating unexpected duplication on a small machine.
    instances = [node['mesh'] for node in document.get('nodes', []) if 'mesh' in node]
    if not instances:
        instances = range(len(mesh_sizes))
    try:
        nv = sum(mesh_sizes[i][0] for i in instances)
        nf = sum(mesh_sizes[i][1] for i in instances)
    except (IndexError, TypeError) as exc:
        raise ValueError('invalid glTF mesh instance') from exc
    if nv > max_vertices or nf > max_faces:
        raise ValueError('mesh exceeds vertex/face limit in glTF metadata')
    # External glTF buffers can be much larger than the JSON file.
    if sum(int(b.get('byteLength', 0)) for b in document.get('buffers', [])) > max_file_bytes:
        raise ValueError('glTF buffers exceed byte limit')


def load_mesh(path: str | Path, *, y_up: bool | None = None, max_vertices=1_000_000,
              max_faces=2_000_000, max_file_bytes=256 * 1024**2) -> MeshData:
    """Load finite triangle geometry, apply every scene instance, then change axes.

    GLB/GLTF default to their specified Y-up convention. Other formats default to
    Z-up; callers must explicitly select ``y_up=True`` for Y-up OBJ/STL/PLY.
    Geometry and instance counts are bounded; oversize input is rejected, never
    sampled into a disconnected mesh. Textures are skipped. GLTF gets a metadata
    preflight; other formats are byte-bounded before parsing and count-bounded
    before transformed copies are made. Source filenames are not retained.
    """
    import trimesh
    path = Path(path)
    max_vertices = _positive_limit(max_vertices, 'max_vertices')
    max_faces = _positive_limit(max_faces, 'max_faces')
    max_file_bytes = _positive_limit(max_file_bytes, 'max_file_bytes')
    if path.stat().st_size > max_file_bytes:
        raise ValueError('mesh file exceeds byte limit')
    if path.suffix.lower() in ('.glb', '.gltf'):
        _gltf_preflight(path, max_vertices, max_faces, max_file_bytes)
    scene = trimesh.load(str(path), force='scene', process=False, skip_materials=True)
    parts = []
    nv = nf = 0
    for name in sorted(scene.graph.nodes_geometry):
        transform, geometry_name = scene.graph[name]
        geometry = scene.geometry[geometry_name]
        if not isinstance(geometry, trimesh.Trimesh):
            raise ValueError('scene contains non-triangle geometry')
        nv += len(geometry.vertices)
        nf += len(geometry.faces)
        if nv > max_vertices or nf > max_faces:
            raise ValueError('instanced mesh exceeds vertex/face limit')
        if not np.isfinite(transform).all() or not np.allclose(transform[3], [0, 0, 0, 1]):
            raise ValueError('scene transform must be finite and affine')
        parts.append((geometry, transform))
    if not parts:
        raise ValueError('scene contains no triangle mesh')
    vertices, faces = [], []
    offset = 0
    for geometry, transform in parts:
        transformed = geometry.vertices @ transform[:3, :3].T + transform[:3, 3]
        vertices.append(transformed)
        faces.append(np.asarray(geometry.faces) + offset)
        offset += len(geometry.vertices)
    if y_up is None:
        y_up = path.suffix.lower() in ('.glb', '.gltf')
    result = mesh_from_arrays(np.concatenate(vertices), np.concatenate(faces), y_up=y_up,
                              max_vertices=max_vertices, max_faces=max_faces)
    result.stats['instance_count'] = len(parts)
    return result


def _surface_layers(mesh, query_ids, vertical_tolerance, max_pairs, bin_size):
    """Exact projected-triangle intersections at query centroids, spatially binned."""
    n = len(mesh.faces)
    lower, upper = np.full(n, np.nan), np.full(n, np.nan)
    layers = np.full(n, -1, np.int16)
    if not len(query_ids):
        return lower, upper, layers, dict(intersection_pairs=0, unqueried_horizontal_faces=0)
    # Exclude almost vertical triangles with vanishing projection. They do not
    # establish a horizontal floor/roof but remain wall evidence in the caller.
    projected = np.flatnonzero(np.abs(mesh.face_normals[:, 2]) >= 0.05)
    tri = mesh.vertices[mesh.faces[projected]]
    xy_min, xy_max = tri[:, :, :2].min(1), tri[:, :, :2].max(1)
    origin = mesh.vertices[:, :2].min(0)
    span = np.ptp(mesh.vertices[:, :2], axis=0)
    if bin_size is None:
        projected_area = mesh.face_areas[projected] * np.abs(mesh.face_normals[projected, 2])
        bin_size = max(3 * float(np.sqrt(np.median(projected_area))),
                       float(span.max()) / 256, 0.02)
    if not np.isfinite(bin_size) or bin_size <= 0:
        raise ValueError('bin_size must be finite and positive')
    with np.errstate(over='ignore', invalid='ignore'):
        dimensions = np.maximum(np.floor(span / bin_size) + 1, 1)
    if not np.isfinite(dimensions).all() or np.prod(dimensions) > 1_000_000:
        raise ValueError('bin_size would exceed one million spatial bins')
    dims = dimensions.astype(np.int64)
    begin = np.floor((xy_min - origin) / bin_size).astype(int)
    end = np.floor((xy_max - origin) / bin_size).astype(int)
    placements = np.prod(end - begin + 1, axis=1)
    if placements.sum() > 10_000_000:
        raise ValueError('projected mesh exceeds spatial-bin work limit; increase bin_size')
    # Most real mesh triangles touch 1-4 bins; vectorized expansion avoids Python
    # work per face while limiting the resulting index to 10 million entries.
    owners = np.repeat(np.arange(len(projected)), placements)
    offsets = np.arange(len(owners)) - np.repeat(np.cumsum(placements) - placements, placements)
    width = end[:, 1] - begin[:, 1] + 1
    bx = begin[owners, 0] + offsets // width[owners]
    by = begin[owners, 1] + offsets % width[owners]
    keys = bx * dims[1] + by
    order = np.argsort(keys, kind='stable')
    keys, owners = keys[order], owners[order]
    unique, starts, counts = np.unique(keys, return_index=True, return_counts=True)
    qxy = mesh.face_centers[query_ids, :2]
    qij = np.floor((qxy - origin) / bin_size).astype(int)
    qkey = qij[:, 0] * dims[1] + qij[:, 1]
    qorder = np.argsort(qkey, kind='stable')
    qkey, qids = qkey[qorder], query_ids[qorder]
    qunique, qstarts, qcounts = np.unique(qkey, return_index=True, return_counts=True)
    used = 0
    for key, qstart, qcount in zip(qunique, qstarts, qcounts):
        pos = np.searchsorted(unique, key)
        if pos == len(unique) or unique[pos] != key:
            continue
        candidates = owners[starts[pos]:starts[pos] + counts[pos]]
        t = tri[candidates]
        a = t[:, 0, :2]
        v0, v1 = t[:, 1, :2] - a, t[:, 2, :2] - a
        denom = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
        # Full pair cap is deterministic. Uncomputed roles are explicitly unknown.
        chunk = max(1, 262_144 // len(candidates))
        for offset in range(0, qcount, chunk):
            ids = qids[qstart + offset:qstart + min(offset + chunk, qcount)]
            pairs = len(ids) * len(candidates)
            if used + pairs > max_pairs:
                continue
            used += pairs
            delta = mesh.face_centers[ids, None, :2] - a[None, :, :]
            u = (delta[:, :, 0] * v1[None, :, 1] - delta[:, :, 1] * v1[None, :, 0]) / denom
            v = (v0[None, :, 0] * delta[:, :, 1] - v0[None, :, 1] * delta[:, :, 0]) / denom
            inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
            z = t[None, :, 0, 2] + u * (t[None, :, 1, 2] - t[None, :, 0, 2]) + v * (t[None, :, 2, 2] - t[None, :, 0, 2])
            z[~inside] = np.inf
            z.sort(axis=1)
            finite = np.isfinite(z)
            num = finite.sum(axis=1)
            valid = num > 0
            if not valid.any():
                layers[ids] = 0
                continue
            low = z[:, 0]
            high = z[np.arange(len(ids)), np.maximum(num - 1, 0)]
            with np.errstate(invalid='ignore'):
                different = (np.diff(z, axis=1) > vertical_tolerance) & finite[:, 1:]
            count = valid.astype(np.int16) + different.sum(axis=1)
            lower[ids[valid]], upper[ids[valid]] = low[valid], high[valid]
            layers[ids] = np.minimum(count, np.iinfo(np.int16).max).astype(np.int16)
    return lower, upper, layers, dict(intersection_pairs=used,
                                      unqueried_horizontal_faces=int(np.sum(layers[query_ids] < 0)),
                                      spatial_bin_size=float(bin_size))


def classify_surfaces(mesh: MeshData, *, horizontal_cos=0.70, wall_cos=0.35,
                      min_clearance=0.20, vertical_tolerance=0.05,
                      min_wall_span=0.20, max_intersection_pairs=80_000_000,
                      bin_size=None) -> SurfaceClassification:
    """Partition faces into conservative geometric roles, independent of winding.

    A horizontal-ish triangle becomes floor/ceiling only when its center is on
    the lower/upper of exactly TWO vertically intersected surface layers with a
    minimum gap. Three or more layers (e.g. stacked passages/overhangs) and a lone
    scan surface remain ambiguous. Thin gaps and slope transitions are unknown.
    Walls require steep normals plus a connected steep region's vertical span.
    Face-center evidence does not certify the complete triangle or traversability.
    Defaults are in input units; metre-valued thresholds require metre-scale data.
    ``region_ids`` connects shared-edge faces of the same resulting role. A
    finite work budget leaves excess horizontal faces ambiguous and reports how
    many were not queried. No floor/ceiling identity is inferred from winding.
    """
    vals = [horizontal_cos, wall_cos, min_clearance, vertical_tolerance, min_wall_span]
    if not np.isfinite(vals).all() or not 0 <= wall_cos < horizontal_cos <= 1:
        raise ValueError('normal thresholds must satisfy 0 <= wall_cos < horizontal_cos <= 1')
    if min_clearance <= 0 or vertical_tolerance <= 0 or min_wall_span < 0 or min_clearance <= vertical_tolerance:
        raise ValueError('require min_clearance > vertical_tolerance > 0 and min_wall_span >= 0')
    max_intersection_pairs = _positive_limit(max_intersection_pairs, 'max_intersection_pairs')
    nz = np.abs(mesh.face_normals[:, 2])
    query = np.flatnonzero(nz >= horizontal_cos)
    lower, upper, layers, stats = _surface_layers(mesh, query, vertical_tolerance,
                                                max_intersection_pairs, bin_size)
    established = (layers == 2) & ((upper - lower) >= min_clearance)
    floor = established & (np.abs(mesh.face_centers[:, 2] - lower) <= vertical_tolerance)
    ceiling = established & (np.abs(mesh.face_centers[:, 2] - upper) <= vertical_tolerance)
    steep = nz <= wall_cos
    adjacency = mesh.face_adjacency
    steep_edges = adjacency[steep[adjacency].all(axis=1)]
    steep_regions = _components(len(mesh.faces), steep_edges)
    zvertices = mesh.vertices[mesh.faces, 2]
    zlo = np.full(steep_regions.max() + 1, np.inf)
    zhi = np.full_like(zlo, -np.inf)
    np.minimum.at(zlo, steep_regions[steep], zvertices[steep].min(axis=1))
    np.maximum.at(zhi, steep_regions[steep], zvertices[steep].max(axis=1))
    wall = steep & ((zhi[steep_regions] - zlo[steep_regions]) >= min_wall_span)
    ambiguous = ~(floor | wall | ceiling)
    labels = floor.astype(np.uint8) + wall.astype(np.uint8) * 2 + ceiling.astype(np.uint8) * 3
    same_edges = adjacency[labels[adjacency[:, 0]] == labels[adjacency[:, 1]]]
    regions = _components(len(mesh.faces), same_edges)
    for name, mask in [('floor', floor), ('wall', wall), ('ceiling', ceiling), ('ambiguous', ambiguous)]:
        stats[f'{name}_faces'] = int(mask.sum())
        stats[f'{name}_area'] = float(mesh.face_areas[mask].sum())
        stats[f'{name}_regions'] = int(np.unique(regions[mask]).size)
    stats.update(stacked_or_overhang_faces=int(np.sum(layers > 2)),
                 single_surface_faces=int(np.sum(layers == 1)),
                 role_definition='geometric candidates, not validated traversable floor or geological material',
                 winding_independent=True)
    return SurfaceClassification(floor, wall, ceiling, ambiguous, regions, lower, upper, stats, layers)


def sample_mesh_surface(mesh: MeshData, count: int, *, seed=0) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic area-weighted triangle samples and their source face indices."""
    count = _positive_limit(count, 'count')
    if count > 2_000_000:
        raise ValueError('surface sampling exceeds two million point limit')
    rng = np.random.default_rng(seed)
    faces = rng.choice(len(mesh.faces), size=count, p=mesh.face_areas / mesh.face_areas.sum())
    u, v = rng.random((2, count))
    root = np.sqrt(u)
    weights = np.column_stack([1 - root, root * (1 - v), root * v])
    tri = mesh.vertices[mesh.faces[faces]]
    return np.einsum('ni,nij->nj', weights, tri), faces
