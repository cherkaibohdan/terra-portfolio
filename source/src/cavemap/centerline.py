"""Centerline extraction from a cave point cloud.

Baseline approach (robust, no training data):
  1. Voxelize the cloud into an occupancy grid at `voxel` meters.
  2. Fill the passage interior: the walls form a closed-ish shell; we flood-fill the
     exterior and take the complement, so the passage volume becomes solid.
  3. 3D thin the solid volume to a one-voxel-wide skeleton (Lee et al. 1994 via skimage).
  4. Turn skeleton voxels into a graph (26-connectivity), prune short spurs, and pull out
     the main path(s). Each path becomes a polyline centerline.
  5. Smooth and resample to a fixed station spacing.

Limitations to fix later: open-ended passages leak during flood fill (handled by padding
and treating boundary-connected air as exterior), very large caves need tiling, and
multi-level overlapping passages come out as a branching graph that needs naming.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

import networkx as nx
import numpy as np
from scipy import ndimage
from scipy.interpolate import splprep, splev
from skimage.morphology import skeletonize


@dataclass
class Centerline:
    paths: list[np.ndarray]     # list of (K,3) polylines in world meters, longest first
    graph: nx.Graph             # skeleton graph, node attr 'xyz'
    voxel: float
    diagnostics: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _positive_number(value, name, *, zero=False):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating))
            or not np.isfinite(value) or (value < 0 if zero else value <= 0)):
        raise ValueError(f"{name} must be finite and {'nonnegative' if zero else 'positive'}")
    return float(value)


def _positive_integer(value, name, *, zero=False):
    if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer))
            or (value < 0 if zero else value <= 0)):
        raise ValueError(f"{name} must be a {'nonnegative' if zero else 'positive'} integer")
    return int(value)


def _points(value, name='points'):
    try:
        array = np.asarray(value)
        if np.iscomplexobj(array) or not np.issubdtype(array.dtype, np.number):
            raise ValueError
        array = np.asarray(array, dtype=float)
    except (TypeError, ValueError) as error:
        raise ValueError(f'{name} must be a nonempty finite (N, 3) array') from error
    if array.ndim != 2 or array.shape[1:] != (3,) or not len(array) or not np.isfinite(array).all():
        raise ValueError(f'{name} must be a nonempty finite (N, 3) array')
    if len(array) > 20_000_000:
        raise ValueError(f'{name} exceeds twenty million points; downsample first')
    return array


def _voxelize(pts: np.ndarray, voxel: float, pad: int = 3, *, max_grid_cells=20_000_000):
    pts = _points(pts)
    voxel = _positive_number(voxel, 'voxel')
    pad = _positive_integer(pad, 'pad', zero=True)
    max_grid_cells = _positive_integer(max_grid_cells, 'max_grid_cells')
    # Check dimensions as floats, before integer conversion or any dense allocation.
    with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
        origin = pts.min(axis=0) - pad * voxel
        scaled = (pts - origin) / voxel
        dimensions = np.floor(scaled.max(axis=0)) + 1 + pad
    if (not np.isfinite(origin).all() or not np.isfinite(dimensions).all()
            or np.any(dimensions < 1) or np.any(dimensions > max_grid_cells)):
        raise ValueError('voxel grid exceeds cell budget or numerical range; increase voxel or crop the cloud')
    shape = tuple(int(n) for n in dimensions)
    if math.prod(shape) > max_grid_cells:
        raise ValueError(f'voxel grid exceeds {max_grid_cells} cells; increase voxel or crop the cloud')
    ijk = np.floor(scaled).astype(np.int64)
    grid = np.zeros(shape, dtype=bool)
    grid[ijk[:, 0], ijk[:, 1], ijk[:, 2]] = True
    return grid, origin


def _segment_in_volume(a, b, volume, origin, voxel):
    """Conservatively keep corrections inside the reconstructed passage volume.

    This prevents a nearby disconnected scan surface from pulling an endpoint
    through empty voxels. It does not certify the reconstructed volume itself.
    """
    start, end = (np.asarray(a) - origin) / voxel, (np.asarray(b) - origin) / voxel
    endpoints = np.floor([start, end])
    if not np.isfinite(endpoints).all() or np.any(endpoints < 0) or np.any(endpoints >= np.asarray(volume.shape)):
        return False
    # Sample one midpoint in every crossed voxel interval, rather than fixed
    # steps that can miss a narrow diagonal crossing of an unsupported cell.
    delta = end - start
    times = [np.array([0., 1.])]
    for axis in range(3):
        low, high = sorted((start[axis], end[axis]))
        count = int(np.floor(high) - np.ceil(low) + 1)
        if count > 100_000:
            return False  # bounded, conservative refusal of an extreme correction
        if delta[axis] != 0 and count > 0:
            boundaries = np.arange(np.ceil(low), np.floor(high) + 1)
            times.append((boundaries - start[axis]) / delta[axis])
    cuts = np.unique(np.concatenate(times))
    cuts = cuts[(cuts >= 0) & (cuts <= 1)]
    # A diagonal through a voxel corner crosses several grid planes at the
    # same time. Arithmetic on world coordinates can separate those times by
    # a few ULPs and invent an infinitesimal visit to an adjacent empty cell.
    # Merge only numerically indistinguishable crossing times; real narrow
    # crossings (including sub-step ones) remain sampled.
    tolerance = (16 * np.finfo(float).eps * max(1., float(np.abs(start).max()),
                                                float(np.abs(end).max()))
                 / max(1., float(np.abs(delta).max())))
    cuts = cuts[np.r_[True, np.diff(cuts) > tolerance]]
    cuts[-1] = 1.
    samples = np.r_[0., (cuts[1:] + cuts[:-1]) / 2, 1.]
    indices = np.floor(start + samples[:, None] * delta).astype(np.int64)
    return bool(volume[tuple(indices.T)].all())


def _close_wall_components(wall: np.ndarray, iterations: int) -> np.ndarray:
    """Close observed components independently, refusing new component joins.

    Global closing can bridge two unrelated nearby passages. The component
    labels use 26-neighbour surface connectivity so diagonal sampled walls do
    not fragment needlessly. This does not prove topology *within* an observed
    component: closures and the resulting volume remain inferred geometry.
    Work is bounded before component bounding-box allocations.
    """
    structure = ndimage.generate_binary_structure(3, 3)
    labels, count = ndimage.label(wall, structure)
    if count <= 1:
        return ndimage.binary_closing(wall, iterations=iterations)
    if count > 10_000:
        raise ValueError('wall closing exceeds component budget; crop or downsample the cloud')
    boxes = ndimage.find_objects(labels)
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    work = 0
    closed = wall.copy()
    for label in np.argsort(sizes[1:])[::-1] + 1:
        if sizes[label] < 4:
            continue  # isolated samples cannot enclose a three-dimensional hole
        box = boxes[label - 1]
        box = tuple(slice(max(0, axis.start - iterations - 1),
                          min(limit, axis.stop + iterations + 1))
                    for axis, limit in zip(box, wall.shape))
        work += math.prod(axis.stop - axis.start for axis in box)
        if work > 4 * wall.size:
            raise ValueError('wall closing exceeds work budget; crop or downsample the cloud')
        local = labels[box] == label
        closed[box] |= ndimage.binary_closing(local, iterations=iterations)
    # Interleaving bounding boxes can still touch after independent closing.
    # Reject every added closing cell in a component that now combines distinct
    # observed components; keep every observed sample.
    combined, _ = ndimage.label(closed, structure)
    pairs = np.unique(np.column_stack([combined[wall], labels[wall]]), axis=0)
    joined, occurrences = np.unique(pairs[:, 0], return_counts=True)
    reject = joined[occurrences > 1]
    if len(reject):
        closed[np.isin(combined, reject) & ~wall] = False
    return closed


def _fill_interior(wall: np.ndarray, close_iter: int = 1) -> np.ndarray:
    """Solid passage volume = everything not reachable from outside through non-wall voxels."""
    if close_iter > 0:
        wall = _close_wall_components(wall, close_iter)
    air = ~wall
    labels, n = ndimage.label(air)
    # any air label touching the grid boundary is exterior
    border = np.unique(
        np.concatenate(
            [
                labels[0].ravel(), labels[-1].ravel(),
                labels[:, 0].ravel(), labels[:, -1].ravel(),
                labels[:, :, 0].ravel(), labels[:, :, -1].ravel(),
            ]
        )
    )
    exterior = np.isin(labels, border[border != 0])
    solid = ~exterior
    # remove tiny disconnected blobs (noise), keep components above 0.5% of the largest
    lab, n = ndimage.label(solid)
    if n > 1:
        sizes = ndimage.sum(solid, lab, range(1, n + 1))
        keep = np.where(sizes >= 0.005 * sizes.max())[0] + 1
        solid = np.isin(lab, keep)
    return solid


def _skeleton_graph(skel: np.ndarray, origin: np.ndarray, voxel: float) -> nx.Graph:
    """Represent voxel routes without redundant cycles inside one voxel cell.

    Full 26-neighbor adjacency creates a triangle at a right-angle bend and
    extra cycles around ordinary junctions. An edge can be removed only when
    its endpoints remain connected inside a single 2x2x2 cell. All occupied
    unit cubes in that cell meet at a common corner, so this alternate local
    route cannot surround a resolved voxel hole. No node moves or new edges
    are allowed. True loops extending outside the local cell remain represented.

    The reduction is conservative, not a full voxel homology reconstruction:
    dense or surface-like skeletons can retain extra cycles. It says nothing
    about whether the reconstructed volume has the cave's actual topology.
    """
    coords = np.argwhere(skel)
    cells = [tuple(map(int, c)) for c in coords]
    index = {c: i for i, c in enumerate(cells)}
    g = nx.Graph()
    for i, c in enumerate(coords):
        g.add_node(i, xyz=origin + (c + 0.5) * voxel)
    # Only the lexicographically positive half of the 26 offsets is needed.
    offsets = [tuple(v - 1 for v in o) for o in np.ndindex(3, 3, 3)
               if o > (1, 1, 1)]
    for i, c in enumerate(cells):
        for o in offsets:
            j = index.get(tuple(c[k] + o[k] for k in range(3)))
            if j is not None:
                g.add_edge(i, j, weight=math.sqrt(sum(v * v for v in o)) * voxel)
    _reduce_local_adjacency(g, cells, index)
    return g


def _reduce_local_adjacency(g: nx.Graph, cells: list[tuple[int, int, int]],
                            index: dict[tuple[int, int, int], int]) -> None:
    """Delete locally redundant edges in deterministic longest-first order.

    Work is bounded by 13 edges per voxel, at most four candidate cells per
    edge, eight local nodes and 64 adjacency checks per cell. There is no
    whole-graph path search, dense pair matrix, or unbounded witness storage.
    """
    from itertools import product

    before_edges = g.number_of_edges()
    removed = 0
    removed_length = 0.0
    examined_cells = 0
    triangle_witnesses = 0
    edges = sorted(g.edges, key=lambda edge: (-g.edges[edge]['weight'], edge))
    for a, b in edges:
        # A leaf edge has no alternate route anywhere.
        if g.degree(a) <= 1 or g.degree(b) <= 1:
            continue
        # Any three mutually 26-adjacent voxels fit inside one 2x2x2 cell.
        # Most redundant edges have this witness, avoiding cube searches.
        if g[a].keys() & g[b].keys():
            removed_length += g.edges[a, b]['weight']
            g.remove_edge(a, b)
            removed += 1
            triangle_witnesses += 1
            continue
        p, q = cells[a], cells[b]
        choices = [(min(p[k], q[k]),) if p[k] != q[k] else (p[k] - 1, p[k])
                   for k in range(3)]
        redundant = False
        for base in product(*choices):
            examined_cells += 1
            allowed = {index[c] for c in product(*[(x, x + 1) for x in base]) if c in index}
            if len(allowed) < 3:
                continue
            visited = {a}
            queue = [a]
            # Enumerating at most eight local candidates avoids dependence on
            # the full graph degree or a graph-library traversal allocation.
            for node in queue:
                for neighbor in allowed:
                    if (neighbor in visited or (node == a and neighbor == b)
                            or (node == b and neighbor == a)):
                        continue
                    if g.has_edge(node, neighbor):
                        visited.add(neighbor)
                        queue.append(neighbor)
                if b in visited:
                    redundant = True
                    break
            if redundant:
                break
        if redundant:
            removed_length += g.edges[a, b]['weight']
            g.remove_edge(a, b)
            removed += 1
    g.graph['voxel_adjacency'] = {
        'method': 'local_cell_redundancy', 'nodes_moved': 0, 'edges_added': 0,
        'edges_before': before_edges, 'edges_after': g.number_of_edges(),
        'redundant_edges_removed': removed, 'redundant_edge_length_m': float(removed_length),
        'local_cells_examined': examined_cells, 'triangle_witnesses': triangle_witnesses,
        'scope': 'graph representation only; reconstructed cave topology remains unvalidated',
    }


def _prune_spurs(g: nx.Graph, min_len: float) -> nx.Graph:
    """Iteratively remove leaf branches shorter than min_len meters."""
    g = g.copy()
    changed = True
    while changed:
        changed = False
        leaves = [n for n in g.nodes if g.degree(n) == 1]
        for leaf in leaves:
            if leaf not in g:
                continue
            path = [leaf]
            cur = leaf
            length = 0.0
            while True:
                nbrs = [n for n in g.neighbors(cur) if n not in path]
                if len(nbrs) != 1:
                    break
                nxt = nbrs[0]
                length += g.edges[cur, nxt]["weight"]
                if g.degree(nxt) != 2:
                    break
                path.append(nxt)
                cur = nxt
            if length < min_len and len(path) < g.number_of_nodes():
                g.remove_nodes_from(path)
                changed = True
    return g


def _longest_path(g: nx.Graph) -> list[int]:
    """Approximate diameter path: double sweep from an arbitrary leaf."""
    if g.number_of_nodes() == 0:
        return []
    start = next(iter(g.nodes))
    d = nx.single_source_dijkstra_path_length(g, start)
    a = max(d, key=d.get)
    d2, paths = nx.single_source_dijkstra(g, a)
    b = max(d2, key=d2.get)
    return paths[b]


def _smooth_resample(xyz: np.ndarray, spacing: float, smooth: float) -> np.ndarray:
    xyz = _points(xyz, 'path')
    spacing = _positive_number(spacing, 'spacing')
    smooth = _positive_number(smooth, 'smooth', zero=True)
    # Deduplicate even short paths, so coincident vertices cannot enter a spline.
    keep = np.r_[True, np.linalg.norm(np.diff(xyz, axis=0), axis=1) > 1e-9]
    xyz = xyz[keep]
    if len(xyz) < 2:
        return xyz.copy()
    seg = np.linalg.norm(np.diff(xyz, axis=0), axis=1)
    total = seg.sum()
    count = total / spacing
    if not np.isfinite(count) or count > 100_000:
        raise ValueError('resampled path exceeds 100000 stations; increase station spacing')
    u = np.concatenate([[0], np.cumsum(seg)]) / total
    k = min(3, len(xyz) - 1)
    tck, _ = splprep(xyz.T, u=u, s=smooth * len(xyz), k=k)
    n = max(2, int(np.ceil(count)) + 1)
    out = np.array(splev(np.linspace(0, 1, n), tck)).T
    # Spline smoothing must not alter the observed path endpoints.
    out[0], out[-1] = xyz[0], xyz[-1]
    return out


def _extend_ends(path: np.ndarray, pts: np.ndarray, step: float, slab: float = 0.5,
                 min_pts: int = 15, max_extend: float = 30.0, *,
                 volume=None, origin=None, voxel=None, diagnostics=None) -> np.ndarray:
    """Skeletonization shrinks a path away from passage ends. Walk each end forward along its
    tangent, re-centering on the local point slab, until the slab is empty.
    When supplied, volume evidence bounds every proposed extension segment."""
    from scipy.spatial import cKDTree

    tree = cKDTree(pts)
    radius = 15.0

    def extend(p, direction):
        added = []
        cur = p.copy()
        dist = 0.0
        while dist < max_extend:
            nxt = cur + direction * step
            idx = tree.query_ball_point(nxt, radius)
            if len(idx) < min_pts:
                break
            q = pts[idx] - nxt
            along = q @ direction
            m = np.abs(along) <= slab
            if m.sum() < min_pts:
                break
            # re-center laterally on the slab's centroid, keep moving along direction
            lateral = q[m] - np.outer(q[m] @ direction, direction)
            nxt = nxt + lateral.mean(axis=0) * 0.5
            if volume is not None and not _segment_in_volume(cur, nxt, volume, origin, voxel):
                if diagnostics is not None:
                    diagnostics['endpoint_extensions_limited_by_volume'] += 1
                break
            added.append(nxt)
            cur = nxt
            dist += step
        return added

    t0 = path[0] - path[1]
    t0 /= np.linalg.norm(t0) + 1e-12
    t1 = path[-1] - path[-2]
    t1 /= np.linalg.norm(t1) + 1e-12
    head = extend(path[0], t0)[::-1]
    tail = extend(path[-1], t1)
    parts = [np.array(head).reshape(-1, 3), path, np.array(tail).reshape(-1, 3)]
    return np.vstack([q for q in parts if len(q)])


def recenter(path: np.ndarray, pts: np.ndarray, slab: float = 0.5, radius: float = 20.0,
             iters: int = 3, damping: float = 0.7, return_widths: bool = False, *,
             volume=None, origin=None, voxel=None):
    """Pull each path point toward the centroid of the passage cross-section around it.
    Skeletons zigzag in wide passages; this removes the lateral bias and the excess length."""
    from scipy.spatial import cKDTree

    tree = cKDTree(pts)
    out = path.copy()
    widths = np.full(len(path), np.nan)
    for _ in range(iters):
        t = np.gradient(out, axis=0)
        t /= np.linalg.norm(t, axis=1)[:, None] + 1e-12
        new = out.copy()
        for i, c in enumerate(out):
            idx = tree.query_ball_point(c, radius)
            if len(idx) < 20:
                continue
            q = pts[idx] - c
            m = np.abs(q @ t[i]) <= slab
            if m.sum() < 20:
                continue
            lateral = q[m] - np.outer(q[m] @ t[i], t[i])
            # keep the contiguous blob around the current center (drop neighbouring passages)
            rad = np.linalg.norm(lateral, axis=1)
            order = np.argsort(rad)
            gaps = np.diff(rad[order])
            cut = np.where(gaps > 1.5)[0]
            if len(cut):
                lateral = lateral[order[: cut[0] + 1]]
            # centroid of the wall ring approximates the section center; use the midpoint of
            # the extents instead, which is less biased when one wall is denser than the other
            mid = (lateral.max(axis=0) + lateral.min(axis=0)) / 2
            # A componentwise XYZ box centre need not lie in the section plane,
            # even though every input point does. On a sloping passage that
            # would move the station along its tangent instead of recentering
            # it sideways. Project the proposed correction back into the plane.
            mid -= np.dot(mid, t[i]) * t[i]
            proposed = c + damping * mid
            if volume is None or _segment_in_volume(c, proposed, volume, origin, voxel):
                new[i] = proposed
            # horizontal extent of the section = passage width estimate
            horiz = lateral - np.outer(lateral[:, 2], [0, 0, 1.0])
            widths[i] = np.linalg.norm(horiz, axis=1).max() * 2
        out = new
    return (out, widths) if return_widths else out


def _gaussian_smooth_path(xyz: np.ndarray, sigma_m: np.ndarray | float, step: float = 1.0) -> np.ndarray:
    """Resample a polyline at `step` metres and smooth each coordinate with a Gaussian along arc length.
    sigma_m may vary per input vertex (e.g. half the local passage width); it is interpolated."""
    xyz = _points(xyz, 'path')
    step = _positive_number(step, 'step')
    seg = np.linalg.norm(np.diff(xyz, axis=0), axis=1)
    arc = np.concatenate([[0], np.cumsum(seg)])
    if arc[-1] < 2 * step:
        return xyz
    count = arc[-1] / step
    if not np.isfinite(count) or count > 100_000:
        raise ValueError('smoothed path exceeds 100000 samples; increase step')
    # arange excludes the final vertex, previously shortening every nonintegral path.
    u = np.r_[np.arange(0, arc[-1], step), arc[-1]]
    dense = np.column_stack([np.interp(u, arc, xyz[:, i]) for i in range(3)])
    sig = np.interp(u, arc, np.broadcast_to(sigma_m, len(xyz))) if np.ndim(sigma_m) else np.full(len(u), float(sigma_m))
    sig = np.clip(np.nan_to_num(sig, nan=np.nanmedian(sig) if np.isfinite(sig).any() else step), step / 2, 50)
    out = np.empty_like(dense)
    for i in range(len(u)):
        # Eight sigma drops only floating-point-tail weights while bounding
        # work by local smoothing width instead of the complete cave length.
        begin, end = np.searchsorted(u, [u[i] - 8 * sig[i], u[i] + 8 * sig[i]])
        w = np.exp(-0.5 * ((u[begin:end] - u[i]) / sig[i]) ** 2)
        w /= w.sum()
        out[i] = w @ dense[begin:end]
    # keep the true endpoints (Gaussian pulls ends inward)
    out[0], out[-1] = dense[0], dense[-1]
    return out


def _arc_targets(reference: np.ndarray, candidate: np.ndarray) -> np.ndarray:
    """Pair curve points by fractional arc length for bounded vertex correction."""
    def arc(path):
        return np.r_[0., np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    source, target = arc(reference), arc(candidate)
    if source[-1] <= 1e-9 or target[-1] <= 1e-9:
        return reference.copy()
    # A collapsed intermediate candidate vertex is harmless to interpolation.
    keep = np.r_[True, np.diff(target) > 1e-9]
    return np.column_stack([np.interp(source / source[-1], target[keep] / target[-1],
                                     candidate[keep, axis]) for axis in range(3)])


def _constrain_moves(reference, candidate, volume, origin, voxel, diagnostics):
    """Smooth vertices only when both adjacent legs remain in supported volume.

    Checking the vertex displacement alone is insufficient: two individually
    supported points can still be joined across an unobserved inside corner.
    Sequential replacement preserves the previous supported polyline. A bounded
    line search reduces a refused move; it never projects across missing cells.
    """
    out = np.asarray(reference, dtype=float).copy()
    targets = _arc_targets(out, candidate)
    targets[0], targets[-1] = out[0], out[-1]
    for i in range(1, len(out) - 1):
        delta = targets[i] - out[i]
        if np.linalg.norm(delta) <= 1e-9:
            continue
        accepted = False
        for fraction in (1., .5, .25, .125, .0625):
            proposed = out[i] + fraction * delta
            if (_segment_in_volume(out[i], proposed, volume, origin, voxel)
                    and _segment_in_volume(out[i - 1], proposed, volume, origin, voxel)
                    and _segment_in_volume(proposed, out[i + 1], volume, origin, voxel)):
                out[i] = proposed
                accepted = True
                if fraction < 1.:
                    diagnostics['smoothing_moves_limited_by_volume'] += 1
                break
        if not accepted:
            diagnostics['smoothing_moves_limited_by_volume'] += 1
    return out


def _supported_resample(path, spacing, volume, origin, voxel):
    """Place nominal stations, retaining extra bend vertices when needed.

    Each nominal arc-length interval is simplified independently. A shortcut is
    accepted only when its maximum deviation is at most one voxel and every
    crossed cell is supported. This retains narrow turns that fixed-spacing
    station chords would cut through, instead of falling back to the complete
    jagged skeleton. The nominal spacing is an upper bound, not a completeness
    or navigation certificate.
    """
    path = _points(path, 'path')
    spacing = _positive_number(spacing, 'spacing')
    seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
    keep = np.r_[True, seg > 1e-9]
    path = path[keep]
    if len(path) < 2:
        return path.copy()
    arc = np.r_[0., np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
    if arc[-1] / spacing > 100_000:
        raise ValueError('resampled path exceeds 100000 stations; increase station spacing')
    stations = np.r_[np.arange(0., arc[-1], spacing), arc[-1]]
    tolerance = min(voxel, spacing / 4.)
    result = [path[0]]
    work = 0
    for left, right in zip(stations[:-1], stations[1:]):
        start = np.array([np.interp(left, arc, path[:, axis]) for axis in range(3)])
        end = np.array([np.interp(right, arc, path[:, axis]) for axis in range(3)])
        section = np.vstack([start, path[(arc > left) & (arc < right)], end])
        stack = [(0, len(section) - 1)]
        accepted = []
        while stack:
            a, b = stack.pop()
            delta = section[b] - section[a]
            length2 = float(delta @ delta)
            if b == a + 1:
                if not _segment_in_volume(section[a], section[b], volume, origin, voxel):
                    raise RuntimeError('skeleton route crosses unsupported volume; review voxel topology')
                accepted.append(b)
                continue
            interior = section[a + 1:b]
            work += len(interior)
            if work > 2_000_000:
                # A pathological sawtooth can force quadratic RDP splits. Its
                # original bend vertices are already the bounded safe fallback.
                if not all(_segment_in_volume(x, y, volume, origin, voxel)
                           for x, y in zip(section[a:b], section[a + 1:b + 1])):
                    raise RuntimeError('skeleton route crosses unsupported volume; review voxel topology')
                accepted.extend(range(a + 1, b + 1))
                continue
            parameters = (np.clip((interior - section[a]) @ delta / length2, 0., 1.)
                          if length2 > 1e-18 else np.zeros(len(interior)))
            distances = np.linalg.norm(interior - section[a] - parameters[:, None] * delta, axis=1)
            split = a + 1 + int(np.argmax(distances))
            if (float(distances.max()) <= tolerance
                    and _segment_in_volume(section[a], section[b], volume, origin, voxel)):
                accepted.append(b)
            else:
                stack.append((split, b))
                stack.append((a, split))
        result.extend(section[i] for i in accepted)
    result = np.asarray(result)
    keep = np.r_[True, np.linalg.norm(np.diff(result, axis=0), axis=1) > 1e-9]
    return result[keep]


def extract_centerline(
    pts: np.ndarray,
    voxel: float = 0.5,
    station_spacing: float = 5.0,
    min_branch_m: float | None = None,
    n_paths: int = 1,
    smooth: float | None = None,
    recenter_radius: float = 20.0,
    *,
    max_grid_cells: int = 20_000_000,
    max_skeleton_nodes: int = 250_000,
) -> Centerline:
    """Extract centerline polyline(s) from a wall point cloud.

    voxel: grid resolution in meters. 0.3-0.5 works for walking passages; use smaller for
      crawls but memory grows as 1/voxel^3.
    station_spacing: output station interval in meters.
    min_branch_m: prune skeleton spurs shorter than this (default 4*voxel... scaled by passage size).
    n_paths: how many main paths to return (1 = trunk only).
    Dense volume and skeleton graph allocations have explicit cell/node budgets.
    Extension and smoothing cannot cross unsupported volume voxels. Additional
    stations preserve supported narrow bends when nominal station spacing would
    cut a corner. Reconstructed volume still requires surveyor review and does
    not establish navigable topology.
    """
    pts = _points(pts)
    voxel = _positive_number(voxel, 'voxel')
    station_spacing = _positive_number(station_spacing, 'station_spacing')
    recenter_radius = _positive_number(recenter_radius, 'recenter_radius')
    n_paths = _positive_integer(n_paths, 'n_paths')
    max_skeleton_nodes = _positive_integer(max_skeleton_nodes, 'max_skeleton_nodes')
    if min_branch_m is not None:
        min_branch_m = _positive_number(min_branch_m, 'min_branch_m', zero=True)
    if smooth is not None:
        smooth = _positive_number(smooth, 'smooth', zero=True)
    grid, origin = _voxelize(pts, voxel, max_grid_cells=max_grid_cells)
    solid = _fill_interior(grid)
    if solid.sum() == 0:
        raise RuntimeError("interior fill produced nothing; try a larger voxel or check the cloud is a closed passage")
    skel = skeletonize(solid)
    if np.count_nonzero(skel) > max_skeleton_nodes:
        raise ValueError(f'skeleton exceeds {max_skeleton_nodes} nodes; increase voxel or crop the cloud')
    g = _skeleton_graph(skel, origin, voxel)
    if min_branch_m is None:
        # spurs shorter than roughly a passage width are noise
        min_branch_m = max(4 * voxel, 0.5 * np.cbrt(solid.sum()) * voxel * 0.3)
    g = _prune_spurs(g, min_branch_m)

    paths = []
    diagnostics = {'endpoint_extensions_limited_by_volume': 0,
                   'voxel_adjacency': dict(g.graph.get('voxel_adjacency', {})),
                   'skeleton_components': nx.number_connected_components(g),
                   'skeleton_nodes': g.number_of_nodes(),
                   'grid_cells': int(grid.size), 'requested_paths': n_paths,
                   'smoothed_segments_outside_volume': 0,
                   'smoothing_moves_limited_by_volume': 0,
                   'maximum_station_leg_m': 0.,
                   'observed_surface_contact_segments': 0,
                   'navigation_validated': False}
    work = g.copy()
    for _ in range(n_paths):
        if work.number_of_nodes() == 0:
            break
        comp = max(nx.connected_components(work), key=len)
        sub = work.subgraph(comp).copy()
        nodes = _longest_path(sub)
        if len(nodes) < 2:
            break
        xyz = np.array([sub.nodes[n]["xyz"] for n in nodes])
        xyz = _extend_ends(xyz, pts, step=voxel, volume=solid, origin=origin, voxel=voxel,
                           diagnostics=diagnostics)
        if not all(_segment_in_volume(a, b, solid, origin, voxel) for a, b in zip(xyz[:-1], xyz[1:])):
            raise RuntimeError('skeleton route crosses unsupported volume; review voxel topology')
        # coarse smooth to kill voxel zigzag, recenter on the passage (measuring width), then final smooth
        candidate = _smooth_resample(xyz, max(voxel, station_spacing / 2), 0.05)
        xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
        # Recenter at the coarse station scale. Retaining voxel-dense samples
        # here makes tangent estimates react to minute adjacent displacements,
        # and can turn a smooth section correction into a backwards zigzag.
        xyz = _supported_resample(xyz, max(voxel, station_spacing / 2), solid, origin, voxel)
        candidate, widths = recenter(xyz, pts, slab=max(0.5, voxel), radius=recenter_radius, return_widths=True,
                                     volume=solid, origin=origin, voxel=voxel)
        xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
        if smooth is None:
            # Principled rule: average the line over one local passage width (sigma = width/2).
            candidate = _gaussian_smooth_path(xyz, sigma_m=widths / 2.0, step=1.0)
        else:
            candidate = _smooth_resample(xyz, station_spacing, smooth)
        xyz = _constrain_moves(xyz, candidate, solid, origin, voxel, diagnostics)
        paths.append(_supported_resample(xyz, station_spacing, solid, origin, voxel))
        diagnostics['smoothed_segments_outside_volume'] += sum(
            not _segment_in_volume(a, b, solid, origin, voxel)
            for a, b in zip(paths[-1], paths[-1][1:]))
        diagnostics['maximum_station_leg_m'] = max(diagnostics['maximum_station_leg_m'],
            float(np.linalg.norm(np.diff(paths[-1], axis=0), axis=1).max()))
        # Solid includes observed surface voxels, so support alone cannot prove
        # that a line stays in free air. Record this separate, stricter check;
        # point-cloud voxels can contain walls, floor rubble, or scan artifacts.
        air_support = solid & ~grid
        diagnostics['observed_surface_contact_segments'] += sum(
            not _segment_in_volume(a, b, air_support, origin, voxel)
            for a, b in zip(paths[-1], paths[-1][1:]))
        work.remove_nodes_from(nodes)
    if not paths:
        raise RuntimeError('no usable centerline path; check passage closure and voxel size')
    diagnostics['returned_paths'] = len(paths)
    diagnostics['unrepresented_skeleton_nodes'] = work.number_of_nodes()
    diagnostics['unrepresented_skeleton_edges'] = work.number_of_edges()
    warnings = ['Centerline coverage and passage connectivity require independent survey review; navigation is unvalidated.',
                'Wall gap closing preserves separate observed components but can still create shortcuts within a connected shell; inferred volume requires review.']
    if diagnostics['endpoint_extensions_limited_by_volume']:
        warnings.append('Endpoint extension stopped at reconstructed-volume boundaries; passage ends may be omitted.')
    if diagnostics['unrepresented_skeleton_edges']:
        warnings.append('Some skeleton branches or components are absent from the returned paths.')
    if diagnostics['smoothed_segments_outside_volume']:
        warnings.append('Smoothing crosses unsupported volume cells; these path segments require correction.')
    if diagnostics['smoothing_moves_limited_by_volume']:
        warnings.append('Smoothing retained supported bends where a proposed shortcut lacked volume evidence; station spacing may be shorter than requested.')
    if diagnostics['observed_surface_contact_segments']:
        warnings.append('Some centerline legs touch observed surface voxels; volume support does not establish free-air clearance.')
    return Centerline(paths=paths, graph=g, voxel=voxel, diagnostics=diagnostics, warnings=warnings)
