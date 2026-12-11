"""Deterministic surface heights from triangle intersections at raster centers.

No samples, nearest-neighbor extrapolation, or filled holes are used. Existing
surface roles apply to whole faces but were inferred at face centroids. Additional
unclassified heights revealing a third layer invalidate support at affected cell
centers. Unclassified faces are not silently promoted to floor/ceiling. Conflicting intersections of
an assigned role remain unknown, rather than selecting the lowest/highest level.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class SurfaceRaster:
    floor: np.ndarray
    ceiling: np.ndarray
    floor_support: np.ndarray
    ceiling_support: np.ndarray
    floor_ambiguous: np.ndarray
    ceiling_ambiguous: np.ndarray
    ambiguous: np.ndarray
    stats: dict


def _positive_int(value, name):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value <= 0:
        raise ValueError(f'{name} must be a positive integer')
    return int(value)


def _inputs(mesh, classification, origin, shape, cell, max_intersections, height_tolerance):
    try:
        origin = np.asarray(origin, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError('origin must contain two finite coordinates') from exc
    if origin.shape != (2,) or not np.isfinite(origin).all():
        raise ValueError('origin must contain two finite coordinates')
    try:
        if len(shape) != 2:
            raise ValueError('shape must contain two positive integers')
        shape = tuple(_positive_int(size, 'shape dimension') for size in shape)
    except TypeError as exc:
        raise ValueError('shape must contain two positive integers') from exc
    if shape[0] * shape[1] > 4_000_000:
        raise ValueError('surface raster exceeds four million grid cells')
    if (isinstance(cell, (bool, np.bool_)) or not isinstance(cell, (int, float, np.integer, np.floating))
            or not np.isfinite(cell) or cell <= 0):
        raise ValueError('cell must be finite and positive')
    if (isinstance(height_tolerance, (bool, np.bool_))
            or not isinstance(height_tolerance, (int, float, np.integer, np.floating))
            or not np.isfinite(height_tolerance) or height_tolerance < 0):
        raise ValueError('height_tolerance must be finite and nonnegative')
    max_intersections = _positive_int(max_intersections, 'max_intersections')
    vertices, faces = np.asarray(mesh.vertices), np.asarray(mesh.faces)
    if vertices.ndim != 2 or vertices.shape[1:] != (3,) or len(vertices) == 0:
        raise ValueError('mesh vertices must have nonempty (N, 3) shape')
    if faces.ndim != 2 or faces.shape[1:] != (3,) or len(faces) == 0:
        raise ValueError('mesh faces must have nonempty (F, 3) shape')
    if len(vertices) > 1_000_000 or len(faces) > 2_000_000:
        raise ValueError('mesh exceeds raster vertex/face budget')
    if not np.issubdtype(vertices.dtype, np.number) or np.iscomplexobj(vertices) or not np.isfinite(vertices).all():
        raise ValueError('mesh vertices must be finite real coordinates')
    vertices = np.asarray(vertices, dtype=np.float64)
    if not np.issubdtype(faces.dtype, np.integer) or np.any(faces < 0) or np.any(faces >= len(vertices)):
        raise ValueError('mesh faces must contain valid integer indices')
    floor, ceiling = np.asarray(classification.floor), np.asarray(classification.ceiling)
    if floor.dtype != np.bool_ or ceiling.dtype != np.bool_ or floor.shape != (len(faces),) or ceiling.shape != (len(faces),):
        raise ValueError('floor and ceiling roles must be boolean arrays matching faces')
    if (floor & ceiling).any():
        raise ValueError('a face cannot simultaneously have floor and ceiling roles')
    return vertices, faces, floor, ceiling, origin, shape, float(cell), max_intersections


def rasterize_surfaces(mesh, classification, origin, shape, cell,
                       max_intersections=20_000_000, *, height_tolerance=1e-6) -> SurfaceRaster:
    """Intersect classified triangles at ``origin + (index + 0.5) * cell``.

    Floor/ceiling masks select input triangles; no new semantic classification is
    made here. A center outside every selected triangle stays NaN. Unclassified
    triangles are also checked: a third distinct height suppresses both roles at
    that cell center. A single known roof remains roof evidence above an unknown
    lower surface; the lower surface is never promoted to floor. Coincident
    hits merge only within ``height_tolerance`` (input units); greater vertical
    disagreement makes that role ambiguous. A floor meeting/exceeding its roof
    invalidates both roles. Returned support masks mean a resolved intersection,
    not complete cell coverage or proven traversable surface.

    ``max_intersections`` caps triangle bounding-box/cell-center pairs BEFORE
    expansion/allocation of grid outputs. At most 262,144 pairs are processed
    in a batch. Four million cells, one million vertices and two million faces
    are hard memory limits. Oversize input raises ValueError; data is never
    silently truncated. Tiny/degenerate XY projections are omitted and counted.
    MeshData normally supplies already validated 3-D geometry.

    Boundary center hits are included; duplicate coplanar triangles/shared edges
    do not create false layers. Geometry is independent of sample density, face
    order and winding, up to floating-point roundoff. Changing a planar surface's
    internal diagonal preserves its raster. Partially covered cells with their
    center outside the surface deliberately have no height.
    """
    (vertices, faces, floor_roles, ceiling_roles, origin, shape, cell,
     max_intersections) = _inputs(mesh, classification, origin, shape, cell,
                                  max_intersections, height_tolerance)
    # A face's centroid can miss a partial overhang. Include every input face in
    # the work budget and test non-role intersections before accepting support.
    selected = np.arange(len(faces))
    begins = np.empty((len(selected), 2), np.int64)
    ends = np.empty_like(begins)
    usable = np.ones(len(selected), bool)
    tiny_count = 0
    outside_count = 0
    for start in range(0, len(selected), 100_000):
        stop = min(start + 100_000, len(selected))
        tri = vertices[faces[selected[start:stop]]]
        with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
            xy = tri[:, :, :2] - origin
            v0, v1 = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
            product0, product1 = v0[:, 0] * v1[:, 1], v0[:, 1] * v1[:, 0]
            determinant = product0 - product1
        if not np.isfinite(xy).all() or not np.isfinite(determinant).all():
            raise ValueError('projected mesh exceeds numerical coordinate range')
        threshold = np.maximum(np.finfo(float).tiny, 64 * np.finfo(float).eps * (np.abs(product0) + np.abs(product1)))
        good = np.abs(determinant) > threshold
        tiny_count += int(np.sum(~good))
        with np.errstate(over='ignore', invalid='ignore', divide='ignore'):
            lower = np.ceil(xy.min(axis=1) / cell - 0.5 - 1e-9)
            upper = np.floor(xy.max(axis=1) / cell - 0.5 + 1e-9)
        # Clamp floats before integer conversion so very distant triangles cannot
        # overflow indices. Infinity from coordinate/cell overflow stays outside.
        begin = np.clip(lower, 0, np.array(shape)).astype(np.int64)
        end = np.clip(upper, -1, np.array(shape) - 1).astype(np.int64)
        outside = (begin > end).any(axis=1)
        outside_count += int(np.sum(good & outside))
        begins[start:stop], ends[start:stop] = begin, end
        usable[start:stop] = good & ~outside
    selected, begins, ends = selected[usable], begins[usable], ends[usable]
    counts = np.prod(ends - begins + 1, axis=1, dtype=np.int64)
    total = int(counts.sum())
    if total > max_intersections:
        raise ValueError(f'surface raster needs {total} triangle/cell pairs, exceeding max_intersections={max_intersections}')
    cumulative = np.cumsum(counts)
    widths = ends[:, 1] - begins[:, 1] + 1
    n = shape[0] * shape[1]
    low_floor, high_floor = np.full(n, np.inf), np.full(n, -np.inf)
    low_ceiling, high_ceiling = np.full(n, np.inf), np.full(n, -np.inf)
    floor_hits = ceiling_hits = 0
    low_unassigned, high_unassigned = np.full(n, np.inf), np.full(n, -np.inf)
    assigned = floor_roles | ceiling_roles
    for assigned_pass in (True, False):
        for start in range(0, total, 262_144):
            sequence = np.arange(start, min(start + 262_144, total), dtype=np.int64)
            owner = np.searchsorted(cumulative, sequence, side='right')
            previous = np.where(owner > 0, cumulative[np.maximum(owner - 1, 0)], 0)
            offset = sequence - previous
            ix = begins[owner, 0] + offset // widths[owner]
            iy = begins[owner, 1] + offset % widths[owner]
            source_faces = selected[owner]
            in_pass = assigned[source_faces] == assigned_pass
            if not in_pass.any():
                continue
            ix, iy, source_faces = ix[in_pass], iy[in_pass], source_faces[in_pass]
            tri = vertices[faces[source_faces]]
            a = tri[:, 0, :2] - origin
            v0, v1 = tri[:, 1, :2] - tri[:, 0, :2], tri[:, 2, :2] - tri[:, 0, :2]
            dx, dy = (ix + 0.5) * cell - a[:, 0], (iy + 0.5) * cell - a[:, 1]
            determinant = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
            u = (dx * v1[:, 1] - dy * v1[:, 0]) / determinant
            v = (v0[:, 0] * dy - v0[:, 1] * dx) / determinant
            inside = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
            if not inside.any():
                continue
            z = tri[:, 0, 2] + u * (tri[:, 1, 2] - tri[:, 0, 2]) + v * (tri[:, 2, 2] - tri[:, 0, 2])
            if not np.isfinite(z[inside]).all():
                raise ValueError('interpolated surface exceeds numerical coordinate range')
            flat = ix * shape[1] + iy
            if not assigned_pass:
                differs_from_floor = (~np.isfinite(low_floor[flat])
                                      | (np.abs(z - low_floor[flat]) > height_tolerance))
                differs_from_ceiling = (~np.isfinite(low_ceiling[flat])
                                        | (np.abs(z - low_ceiling[flat]) > height_tolerance))
                extra = inside & differs_from_floor & differs_from_ceiling
                np.minimum.at(low_unassigned, flat[extra], z[extra])
                np.maximum.at(high_unassigned, flat[extra], z[extra])
                continue
            is_floor = inside & floor_roles[source_faces]
            is_ceiling = inside & ceiling_roles[source_faces]
            floor_hits += int(is_floor.sum())
            ceiling_hits += int(is_ceiling.sum())
            np.minimum.at(low_floor, flat[is_floor], z[is_floor])
            np.maximum.at(high_floor, flat[is_floor], z[is_floor])
            np.minimum.at(low_ceiling, flat[is_ceiling], z[is_ceiling])
            np.maximum.at(high_ceiling, flat[is_ceiling], z[is_ceiling])
    floor_support, ceiling_support = np.isfinite(low_floor), np.isfinite(low_ceiling)
    # One unclassified lower surface plus a known roof is not a third layer.
    # Retain that roof; suppress pairing only when another distinct layer exists.
    unresolved_layers = ((floor_support & ceiling_support & np.isfinite(low_unassigned))
                         | ((floor_support ^ ceiling_support)
                            & ((high_unassigned - low_unassigned) > height_tolerance)))
    floor_ambiguous = floor_support & ((high_floor - low_floor) > height_tolerance)
    ceiling_ambiguous = ceiling_support & ((high_ceiling - low_ceiling) > height_tolerance)
    crossed = (floor_support & ceiling_support & ~floor_ambiguous & ~ceiling_ambiguous
               & (low_floor >= low_ceiling - height_tolerance))
    floor_ambiguous |= crossed | (floor_support & unresolved_layers)
    ceiling_ambiguous |= crossed | (ceiling_support & unresolved_layers)
    floor_support &= ~floor_ambiguous
    ceiling_support &= ~ceiling_ambiguous
    low_floor[~floor_support] = np.nan
    low_ceiling[~ceiling_support] = np.nan
    stats = dict(method='classified-triangle-cell-center-intersections', cell_count=n,
                 selected_faces=int(np.sum(floor_roles | ceiling_roles)),
                 evaluated_faces=len(selected), unclassified_layer_cells=int(unresolved_layers.sum()),
                 tiny_projection_faces=tiny_count,
                 faces_without_bounding_cell_centers=outside_count, bounding_cell_pairs=total,
                 floor_intersections=floor_hits, ceiling_intersections=ceiling_hits,
                 floor_supported_cells=int(floor_support.sum()),
                 ceiling_supported_cells=int(ceiling_support.sum()),
                 floor_ambiguous_cells=int(floor_ambiguous.sum()),
                 ceiling_ambiguous_cells=int(ceiling_ambiguous.sum()),
                 crossed_role_cells=int(crossed.sum()), height_tolerance=float(height_tolerance),
                 no_extrapolation=True,
                 role_limitation='centroid roles; additional unclassified heights suppressed at cell centers',
                 support_definition='resolved surface at cell center, not proof of full cell coverage or traversability')
    return SurfaceRaster(low_floor.reshape(shape), low_ceiling.reshape(shape),
                         floor_support.reshape(shape), ceiling_support.reshape(shape),
                         floor_ambiguous.reshape(shape), ceiling_ambiguous.reshape(shape),
                         (floor_ambiguous | ceiling_ambiguous).reshape(shape), stats)
