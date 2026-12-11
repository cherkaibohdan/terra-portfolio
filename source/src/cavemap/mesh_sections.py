"""Exact mesh slices and projected elevation outlines, in the input's Z-up frame.

A slice measures the actual triangle-plane intersection. Open curves are retained
as open and never given an area. An elevation is a projection of the scanned
surface, not an assertion that unseen space is solid or a measured cross-section.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.spatial import cKDTree
from shapely.geometry import Polygon
from shapely import union_all


@dataclass
class MeshSection:
    origin: np.ndarray
    normal: np.ndarray
    horizontal_axis: np.ndarray
    vertical_axis: np.ndarray
    polylines: list[np.ndarray] = field(default_factory=list)
    closed: list[bool] = field(default_factory=list)
    width: float | None = None
    height: float | None = None
    area: float | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class MeshProfile:
    origin: np.ndarray
    horizontal_axis: np.ndarray
    vertical_axis: np.ndarray
    heading_degrees: float
    projection_tolerance_m: float = 0.0
    polylines: list[np.ndarray] = field(default_factory=list)
    closed: list[bool] = field(default_factory=list)
    width: float | None = None
    height: float | None = None
    warnings: list[str] = field(default_factory=list)


def _mesh_arrays(vertices, faces):
    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(faces)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or len(vertices) < 3:
        raise ValueError("vertices must be a nonempty (N, 3) array")
    if not np.isfinite(vertices).all():
        raise ValueError("vertices contain non-finite coordinates")
    if faces.ndim != 2 or faces.shape[1] != 3 or len(faces) == 0:
        raise ValueError("faces must be a nonempty (M, 3) triangle array")
    if not np.issubdtype(faces.dtype, np.integer):
        raise ValueError("face indices must be integers")
    if faces.min() < 0 or faces.max() >= len(vertices):
        raise ValueError("face index is outside the vertex array")
    return vertices, faces.astype(np.int64, copy=False)


def _vector(value, name):
    value = np.asarray(value, dtype=float)
    if value.shape != (3,) or not np.isfinite(value).all():
        raise ValueError(f"{name} must be a finite 3-vector")
    return value


def _unit(value, name):
    value = _vector(value, name)
    length = np.linalg.norm(value)
    if length < 1e-12:
        raise ValueError(f"{name} must be nonzero")
    return value / length


def _frame(normal, horizontal_axis):
    normal = _unit(normal, "normal")
    if horizontal_axis is None:
        horizontal_axis = np.cross([0.0, 0.0, 1.0], normal)
        if np.linalg.norm(horizontal_axis) < 1e-10:
            horizontal_axis = np.array([1.0, 0.0, 0.0])
    horizontal_axis = _vector(horizontal_axis, "horizontal_axis")
    horizontal_axis = horizontal_axis - normal * np.dot(horizontal_axis, normal)
    horizontal_axis = _unit(horizontal_axis, "horizontal_axis projected onto the plane")
    vertical_axis = np.cross(normal, horizontal_axis)
    return normal, horizontal_axis, vertical_axis


def _join_segments(segments, tolerance):
    """Join only matching endpoints; branching intersections remain explicit."""
    if not len(segments):
        return [], [], []
    points = np.asarray(segments).reshape(-1, 2)
    parent = np.arange(len(points))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return int(i)

    for a, b in cKDTree(points).query_pairs(tolerance):
        a, b = root(a), root(b)
        if a != b:
            parent[max(a, b)] = min(a, b)
    labels = np.array([root(i) for i in range(len(points))])
    roots, inverse = np.unique(labels, return_inverse=True)
    centers = np.zeros((len(roots), 2))
    np.add.at(centers, inverse, points)
    centers /= np.bincount(inverse)[:, None]
    # Canonical coordinate order makes curves stable under face permutation.
    order = np.lexsort((centers[:, 1], centers[:, 0]))
    remap = np.empty(len(order), dtype=int)
    remap[order] = np.arange(len(order))
    centers = centers[order]
    inverse = remap[inverse]
    edges = {tuple(sorted((int(a), int(b)))) for a, b in inverse.reshape(-1, 2) if a != b}
    adjacency = {i: set() for edge in edges for i in edge}
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    warnings = []
    if any(len(nbs) > 2 for nbs in adjacency.values()):
        warnings.append("Branching intersection: section topology is ambiguous; area suppressed.")
    remaining = set(edges)
    lines, closed = [], []

    def walk(start, neighbor):
        path = [start, neighbor]
        remaining.remove(tuple(sorted((start, neighbor))))
        current = neighbor
        while current != start and len(adjacency[current]) == 2:
            candidates = sorted(n for n in adjacency[current] if tuple(sorted((current, n))) in remaining)
            if not candidates:
                break
            nxt = candidates[0]
            remaining.remove(tuple(sorted((current, nxt))))
            path.append(nxt)
            current = nxt
        lines.append(centers[path])
        closed.append(bool(path[0] == path[-1]))

    for start in sorted(adjacency):
        if len(adjacency[start]) == 2:
            continue
        for neighbor in sorted(adjacency[start]):
            if tuple(sorted((start, neighbor))) in remaining:
                walk(start, neighbor)
    while remaining:
        start, neighbor = min(remaining)
        walk(start, neighbor)
    return lines, closed, warnings


def _section_area(lines, closed, warnings):
    if not lines:
        warnings.append("No triangle-plane intersection found.")
        return None
    if not all(closed):
        warnings.append("Open section curves: missing surface or scan boundary; area suppressed.")
        return None
    if warnings:
        return None
    polygons = [Polygon(line) for line in lines]
    if any(not p.is_valid or p.area <= 0 for p in polygons):
        warnings.append("Invalid closed section curve; area suppressed.")
        return None
    for i, p in enumerate(polygons):
        for q in polygons[i + 1:]:
            if p.boundary.intersects(q.boundary):
                warnings.append("Intersecting closed section curves; area suppressed.")
                return None
    # Even/odd nesting supports both disconnected sections and holes. This is
    # geometric enclosed area, without assigning a traversable/passage meaning.
    area = 0.0
    for i, p in enumerate(polygons):
        depth = sum(q.contains(p) for j, q in enumerate(polygons) if j != i)
        area += (-1 if depth % 2 else 1) * p.area
    return float(area)


def slice_mesh(vertices, faces, origin, normal, horizontal_axis=None,
               tolerance: float | None = None) -> MeshSection:
    """Intersect triangles with a plane, preserving distinct and open curves.

    Coordinates of each output curve are (horizontal, vertical) metres relative
    to ``origin``. ``normal`` selects the plane; axes are unit orthogonal vectors.
    ``tolerance`` joins numerical endpoint coincidences, not missing scan gaps.
    Default tolerance is 1e-9 times the mesh extent (at least 1e-9 metres).
    """
    vertices, faces = _mesh_arrays(vertices, faces)
    origin = _vector(origin, "origin")
    normal, horizontal_axis, vertical_axis = _frame(normal, horizontal_axis)
    if tolerance is None:
        tolerance = max(1.0, float(np.ptp(vertices, axis=0).max())) * 1e-9
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("tolerance must be finite and positive")
    result = MeshSection(origin, normal, horizontal_axis, vertical_axis)
    relative = vertices - origin
    distance = relative @ normal
    distance[np.abs(distance) <= tolerance] = 0.0
    # Only triangles straddling or touching the plane can contribute.
    fd = distance[faces]
    selected = faces[(fd.min(axis=1) <= 0) & (fd.max(axis=1) >= 0)]
    projected = np.column_stack([relative @ horizontal_axis, relative @ vertical_axis])
    segments = []
    coplanar_edges = {}
    for face in selected:
        d = distance[face]
        on = np.flatnonzero(d == 0)
        if len(on) == 3:
            for a, b in ((0, 1), (1, 2), (2, 0)):
                edge = tuple(sorted((int(face[a]), int(face[b]))))
                coplanar_edges[edge] = coplanar_edges.get(edge, 0) + 1
            continue
        if len(on) == 2:
            segments.append(projected[face[on]])
            continue
        cut = [projected[face[k]] for k in on]
        for a, b in ((0, 1), (1, 2), (2, 0)):
            if d[a] * d[b] < 0:
                t = d[a] / (d[a] - d[b])
                cut.append(projected[face[a]] + t * (projected[face[b]] - projected[face[a]]))
        if len(cut) == 2 and np.linalg.norm(cut[1] - cut[0]) > tolerance:
            segments.append(np.asarray(cut))
    for edge, count in coplanar_edges.items():
        if count == 1:
            segments.append(projected[list(edge)])
        elif count > 2:
            result.warnings.append("Non-manifold coplanar mesh edges; area suppressed.")
    lines, closed, warnings = _join_segments(segments, tolerance)
    result.polylines, result.closed = lines, closed
    result.warnings.extend(warnings)
    if lines:
        extent = np.ptp(np.vstack(lines), axis=0)
        result.width, result.height = map(float, extent)
    result.area = _section_area(lines, closed, result.warnings)
    return result


def _heading(vertices, heading_degrees):
    if heading_degrees is not None:
        if not np.isfinite(heading_degrees):
            raise ValueError("heading_degrees must be finite")
        angle = np.radians(float(heading_degrees))
        horizontal = np.array([np.sin(angle), np.cos(angle), 0.0])
        return horizontal, float(heading_degrees % 360), []
    centered = vertices[:, :2] - vertices[:, :2].mean(axis=0)
    _, singular, vectors = np.linalg.svd(centered, full_matrices=False)
    horizontal = np.r_[vectors[0], 0.0]
    if horizontal[0] < -1e-12 or (abs(horizontal[0]) <= 1e-12 and horizontal[1] < 0):
        horizontal = -horizontal
    warnings = ["Automatic principal XY heading; choose an explicit heading for repeatable cartographic comparison."]
    if singular[0] < 1e-12 or singular[1] >= 0.95 * singular[0]:
        warnings.append("XY shape has no strong principal heading; profile direction is ambiguous.")
    angle = float(np.degrees(np.arctan2(horizontal[0], horizontal[1])) % 360)
    return horizontal, angle, warnings


def profile_mesh(vertices, faces, heading_degrees: float | None = None,
                 origin=None) -> MeshProfile:
    """Project actual triangles into a vertical elevation, retaining holes.

    Heading is the horizontal drawing-axis azimuth clockwise from north (+Y):
    90 degrees projects onto X/Z (viewing across Y). The silhouette is the union
    of projected scanned triangles.
    It cannot resolve hidden levels or establish a cross-sectional area.
    """
    vertices, faces = _mesh_arrays(vertices, faces)
    if origin is None:
        origin = vertices.mean(axis=0)
    origin = _vector(origin, "origin")
    horizontal, heading, warnings = _heading(vertices, heading_degrees)
    vertical = np.array([0.0, 0.0, 1.0])
    result = MeshProfile(origin, horizontal, vertical, heading, warnings=warnings)
    relative = vertices - origin
    points = np.column_stack([relative @ horizontal, relative[:, 2]])
    triangles = points[faces]
    e1, e2 = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    twice_area = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
    extent = max(1.0, float(np.ptp(points, axis=0).max()))
    keep = twice_area > 1e-14 * extent * extent
    if not keep.any():
        result.warnings.append("No nondegenerate surface projection at this heading.")
        return result
    # A sub-micrometre grid at ordinary scan scales avoids roundoff slivers
    # where projected triangles overlap. This does not fill scan-sized gaps.
    precision = max(1e-9, extent * 1e-9)
    result.projection_tolerance_m = precision
    # Bound temporary GEOS objects: all-at-once union of a phone mesh can
    # consume gigabytes even though the final silhouette is quite small.
    selected = triangles[keep]
    pieces = []
    for start in range(0, len(selected), 4096):
        pieces.append(union_all([Polygon(t) for t in selected[start:start + 4096]], grid_size=precision))
    projection = union_all(pieces, grid_size=precision)
    polygons = [projection] if projection.geom_type == "Polygon" else list(projection.geoms)
    for polygon in sorted(polygons, key=lambda p: (-p.area, *p.bounds)):
        if polygon.geom_type != "Polygon":
            continue
        result.polylines.append(np.asarray(polygon.exterior.coords))
        result.closed.append(True)
        for ring in polygon.interiors:
            result.polylines.append(np.asarray(ring.coords))
            result.closed.append(True)
    if result.polylines:
        dimensions = np.ptp(np.vstack(result.polylines), axis=0)
        result.width, result.height = map(float, dimensions)
    return result


def sections_along_axis(vertices, faces, count: int = 3,
                        heading_degrees: float | None = None) -> list[MeshSection]:
    """Evenly spaced vertical cuts inside the principal/selected XY extent.

    This is a convenient view selection, not an extracted survey centerline.
    ``count`` cuts exclude both end planes to avoid ambiguous end caps.
    """
    vertices, faces = _mesh_arrays(vertices, faces)
    if not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    along, _, warnings = _heading(vertices, heading_degrees)
    origin = vertices.mean(axis=0)
    distance = (vertices - origin) @ along
    positions = np.linspace(distance.min(), distance.max(), count + 2)[1:-1]
    sections = []
    for position in positions:
        section = slice_mesh(vertices, faces, origin + position * along, along)
        section.warnings.extend(warnings)
        sections.append(section)
    return sections
