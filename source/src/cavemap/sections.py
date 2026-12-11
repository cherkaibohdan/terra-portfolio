"""Observed point-cloud sections; incomplete boundaries never get numeric areas.

Point samples contain no surface connectivity. A supported area is consequently
only a gap-limited, single-boundary estimate, not proof that a passage is closed
or traversable. Use a connected mesh for exact surface intersections.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.spatial import cKDTree


@dataclass
class Section:
    station: int
    center: np.ndarray       # (3,)
    tangent: np.ndarray      # (3,) unit
    right: np.ndarray        # (3,) unit, horizontal, perpendicular to tangent
    up: np.ndarray           # (3,) unit
    local2d: np.ndarray      # (K,2) observed (right, up) coordinates in meters
    width: float             # observed percentile extent, potentially incomplete
    height: float
    left_wall: float         # signed right-coordinate
    right_wall: float
    floor: float             # signed up-coordinate
    ceiling: float
    area: float | None       # m²; None when boundary support is insufficient
    area_status: str = "unavailable"
    warnings: list[str] = field(default_factory=list)
    max_boundary_gap_m: float | None = None
    boundary2d: np.ndarray | None = None  # supported loop, first vertex repeated


def _points(value, name, minimum):
    try:
        value = np.asarray(value)
        if np.iscomplexobj(value) or not np.issubdtype(value.dtype, np.number):
            raise ValueError
        value = value.astype(float, copy=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite numeric (N, 3) array") from exc
    if value.ndim != 2 or value.shape[1] != 3 or len(value) < minimum:
        raise ValueError(f"{name} must have shape (N, 3) with at least {minimum} points")
    if not np.isfinite(value).all():
        raise ValueError(f"{name} must contain only finite coordinates")
    return value


def _frames(cl: np.ndarray):
    if np.any(np.linalg.norm(np.diff(cl, axis=0), axis=1) <= 1e-12):
        raise ValueError("centerline has consecutive duplicate stations")
    t = np.gradient(cl, axis=0)
    norms = np.linalg.norm(t, axis=1)
    if np.any(norms <= 1e-12):
        raise ValueError("centerline has an undefined tangent at a reversing station")
    t /= norms[:, None]
    up0 = np.array([0.0, 0.0, 1.0])
    right = np.cross(t, up0)
    bad = np.linalg.norm(right, axis=1) < 1e-6
    right[bad] = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right, axis=1)[:, None]
    up = np.cross(right, t)
    up /= np.linalg.norm(up, axis=1)[:, None]
    return t, right, up


def _supported_area(local: np.ndarray, cell: float):
    """Estimate one densely sampled radial boundary without filling scan gaps.

    The resolution parameter is an *upper bound* on an interpolated edge, not
    permission to close arbitrary gaps. Angular coverage and spacing continuity
    must also pass. Non-star-shaped sections, multiple walls on a ray, and
    irregular/sparse sampling are deliberately left unresolved.
    """
    points = np.unique(local, axis=0)
    if len(points) < 72:
        return None, None, None, "Sparse section: fewer than 72 distinct boundary samples; area unavailable."
    radii = np.linalg.norm(points, axis=1)
    if np.any(radii <= 1e-12):
        return None, None, None, "Points at the section origin make the radial boundary ambiguous; area unavailable."
    angles = np.arctan2(points[:, 1], points[:, 0])
    order = np.argsort(angles, kind="stable")
    points, angles = points[order], angles[order]
    closed = np.vstack([points, points[0]])
    gaps = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    max_gap = float(gaps.max())
    angular_gaps = np.diff(np.r_[angles, angles[0] + 2 * np.pi])
    if angular_gaps.max() > np.radians(5.0) + 1e-12:
        return None, None, max_gap, "Open or sparse angular coverage; area unavailable."
    if max_gap > cell + 1e-12:
        return None, None, max_gap, "Boundary gap or multiple radial surfaces exceed the sampling resolution; area unavailable."
    # A gap markedly larger than ordinary adjacent sample spacing is missing
    # support, even when it is smaller than the user's nominal resolution.
    if max_gap > 3.0 * float(np.median(gaps)) + 1e-12:
        return None, None, max_gap, "Uneven boundary support or missing surface samples; area unavailable."
    # An angular sweep must be single-valued at the requested spatial resolution.
    # This catches nested shells and branches even if point density is very high.
    radius = radii[order]
    radial_steps = np.abs(np.diff(np.r_[radius, radius[0]]))
    angular_scale = np.maximum(radius, np.roll(radius, -1)) * angular_gaps
    if np.any(radial_steps > 2.0 * angular_scale + 1e-8):
        return None, None, max_gap, "Multiple radial surfaces or abrupt radial changes; area unavailable."
    area = 0.5 * abs(float(np.sum(closed[:-1, 0] * closed[1:, 1]
                                      - closed[1:, 0] * closed[:-1, 1])))
    if not np.isfinite(area) or area <= 0:
        return None, None, max_gap, "Degenerate section boundary; area unavailable."
    return area, closed, max_gap, None


def cross_sections(
    pts: np.ndarray,
    centerline: np.ndarray,
    slab: float = 0.3,
    max_radius: float = 30.0,
    cell: float = 0.1,
) -> list[Section]:
    """Slice each station, retaining measured samples and support limitations.

    ``slab`` is full thickness. ``cell`` limits supported boundary interpolation;
    no raster closing, convex hull, or extrapolation fills unseen surface. Width
    and height are the 1st-to-99th-percentile extents of observed samples, not
    certified clearances. Stations with fewer than ten samples are omitted.
    """
    pts = _points(pts, "pts", 1)
    centerline = _points(centerline, "centerline", 2)
    for name, value in (("slab", slab), ("max_radius", max_radius), ("cell", cell)):
        if (isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating))
                or not np.isfinite(value) or value <= 0):
            raise ValueError(f"{name} must be finite and positive")
    tree = cKDTree(pts)
    t, right, up = _frames(centerline)
    out = []
    for i, c in enumerate(centerline):
        idx = tree.query_ball_point(c, max_radius)
        if len(idx) < 10:
            continue
        p = pts[idx] - c
        along = p @ t[i]
        m = np.abs(along) <= slab / 2
        if m.sum() < 10:
            continue
        q = p[m]
        local = np.column_stack([q @ right[i], q @ up[i]])
        # Do not silently discard distant points using a radial-gap heuristic:
        # those may be a neighbouring passage, or the actual wall beyond noise.
        r_lo, r_hi = np.percentile(local[:, 0], [1, 99])
        u_lo, u_hi = np.percentile(local[:, 1], [1, 99])
        area, boundary, max_gap, reason = _supported_area(local, cell)
        warnings = ["Dimensions are observed percentile extents and may be incomplete; not clearance measurements."]
        if np.max(np.linalg.norm(q, axis=1)) >= max_radius - cell:
            area, boundary = None, None
            reason = "Section samples approach the search-radius limit; area unavailable."
        if reason:
            warnings.append(reason)
        else:
            warnings.append("Area is a sampled radial-boundary estimate; surface continuity below the sampling gap is unverified.")
        out.append(
            Section(
                station=i, center=c, tangent=t[i], right=right[i], up=up[i], local2d=local,
                width=float(r_hi - r_lo), height=float(u_hi - u_lo),
                left_wall=float(r_lo), right_wall=float(r_hi),
                floor=float(u_lo), ceiling=float(u_hi), area=area,
                area_status="estimated" if area is not None else "unavailable",
                warnings=warnings, max_boundary_gap_m=max_gap, boundary2d=boundary,
            )
        )
    return out


def plan_walls(sections: list[Section]) -> tuple[np.ndarray, np.ndarray]:
    """Observed station wall positions; adjacent entries need not be connected."""
    left, right = [], []
    for s in sections:
        left.append((s.center + s.left_wall * s.right)[:2])
        right.append((s.center + s.right_wall * s.right)[:2])
    return np.asarray(left).reshape(-1, 2), np.asarray(right).reshape(-1, 2)
