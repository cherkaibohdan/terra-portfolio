"""Candidate cave-map symbols from scan geometry (plan view).

Every symbol here is a CANDIDATE for the surveyor to accept or delete. Geometry can suggest where
cartographers usually draw these symbols; it cannot see water, air flow, rock type, or history.

  breakdown     : blocks on the floor. Bumps where the raw floor rises > bump_m above a smoothed floor;
                  drawn as individual rock outlines.
  floor_step    : abrupt floor drop (floor change). Floor contours where the floor is steeper than step_deg;
                  drawn as a line with ticks on the downhill side.
  ceiling_step  : abrupt ceiling change. Same test on the ceiling surface.
  slope         : moderate floor slope; arrows pointing downhill.
  sediment      : smooth, gentle floor (fine fill); stipple dots.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from matplotlib.path import Path as MPath
from scipy import ndimage
from skimage import measure

from .outline import PlanOutlines, _grid, _per_cell


@dataclass
class Symbols:
    breakdown: list[np.ndarray] = field(default_factory=list)          # rock outlines (K,2)
    rubble: list[np.ndarray] = field(default_factory=list)             # small rock glyphs filling rough floor
    floor_steps: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)   # (line, downhill unit vectors)
    ceiling_steps: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)
    slopes: list[tuple[np.ndarray, np.ndarray]] = field(default_factory=list)        # (point, downhill dir)
    sediment: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))            # stipple dot positions
    stats: dict = field(default_factory=dict)


def _interior_mask(po: PlanOutlines, shape):
    polys = po.walls or po.extent
    xs = po.origin[0] + (np.arange(shape[0]) + 0.5) * po.cell
    ys = po.origin[1] + (np.arange(shape[1]) + 0.5) * po.cell
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    P = np.column_stack([X.ravel(), Y.ravel()])
    m = np.zeros(len(P), bool)
    for poly in polys:
        m |= MPath(poly).contains_points(P)
    return m.reshape(shape)


def _fill_nan(a):
    v = np.isfinite(a)
    if not v.any():
        return np.zeros_like(a)
    idx = ndimage.distance_transform_edt(~v, return_distances=False, return_indices=True)
    return a[tuple(idx)]


def _steep_lines(surface, mask, cell, origin, step_deg, spacing_m, min_len_m, upward=False):
    """Contours of a surface where it is steeper than step_deg; returns (polyline, downhill unit vectors)."""
    gy, gx = np.gradient(surface, cell)  # note: axis0 = x index, axis1 = y index
    gx, gy = gy, gx
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    steep = mask & (slope > step_deg)
    steep = ndimage.binary_opening(steep, iterations=1)
    if steep.sum() < 4:
        return []
    lo, hi = np.nanpercentile(surface[mask], [1, 99])
    out = []
    s2 = np.where(mask, surface, np.nan)
    s2 = _fill_nan(s2)
    for lv in np.arange(np.floor(lo / spacing_m) * spacing_m, hi, spacing_m):
        for c in measure.find_contours(s2, lv):
            ij = np.round(c).astype(int)
            ij[:, 0] = np.clip(ij[:, 0], 0, steep.shape[0] - 1)
            ij[:, 1] = np.clip(ij[:, 1], 0, steep.shape[1] - 1)
            on = steep[ij[:, 0], ij[:, 1]]
            # split into runs that lie on steep ground
            lab, n = ndimage.label(on)
            for k in range(1, n + 1):
                sel = lab == k
                seg = c[sel]
                if len(seg) < 3:
                    continue
                xy = (seg + 0.5) * cell + origin
                L = np.linalg.norm(np.diff(xy, axis=0), axis=1).sum()
                if L < min_len_m:
                    continue
                g = np.column_stack([gx[ij[sel, 0], ij[sel, 1]], gy[ij[sel, 0], ij[sel, 1]]])
                d = -g if not upward else g
                d /= np.linalg.norm(d, axis=1)[:, None] + 1e-9
                out.append((xy, d))
    return out


def detect_symbols(pts: np.ndarray, po: PlanOutlines, bump_m: float = 0.12, step_deg: float = 50.0,
                   slope_deg: tuple[float, float] = (12.0, 40.0), seed: int = 0) -> Symbols:
    cell, origin = po.cell, po.origin
    shape = po.floor.shape
    ij = _grid(pts[:, :2], cell, origin, shape)
    raw_floor = _fill_nan(_per_cell(ij, pts[:, 2], shape, 0.05))
    raw_ceil = _fill_nan(_per_cell(ij, pts[:, 2], shape, 0.95))
    inside = _interior_mask(po, shape)
    headroom = raw_ceil - raw_floor
    roofed = inside & (headroom > 0.3)
    sym = Symbols()

    # smooth floor (ignores blocks) and residual
    k = max(3, int(round(1.5 / cell)) | 1)
    smooth = ndimage.median_filter(raw_floor, size=k)
    smooth = ndimage.gaussian_filter(smooth, sigma=0.3 / cell)
    resid = raw_floor - smooth

    # breakdown: bumps 0.12 m+ above the smoothed floor, 0.04-3 m2 in plan
    bumps = inside & (resid > bump_m)
    bumps = ndimage.binary_opening(bumps, iterations=1)
    lab, n = ndimage.label(bumps)
    for r in range(1, n + 1):
        blob = lab == r
        a = blob.sum() * cell * cell
        if a < 0.04 or a > 3.0:
            continue
        sl = ndimage.find_objects(blob.astype(int))[0]
        sub = np.pad(blob[sl], 1)
        cs = measure.find_contours(sub.astype(float), 0.5)
        if not cs:
            continue
        c = max(cs, key=len)
        c = measure.approximate_polygon(c, tolerance=0.6)
        xy = (c - 1 + np.array([sl[0].start, sl[1].start]) + 0.5) * cell + origin
        if len(xy) >= 4:
            sym.breakdown.append(xy)

    # floor and ceiling steps, kept away from the wall edge (floor curving up into a wall is not a step)
    core = ndimage.binary_erosion(inside, iterations=max(1, int(round(0.2 / cell))))
    sym.floor_steps = _steep_lines(smooth, core, cell, origin, step_deg, spacing_m=0.8, min_len_m=0.8)
    csmooth = ndimage.gaussian_filter(ndimage.median_filter(raw_ceil, size=k), sigma=0.3 / cell)
    roofed_core = core & (headroom > 0.3)
    sym.ceiling_steps = _steep_lines(csmooth, roofed_core, cell, origin, step_deg + 10, spacing_m=1.2,
                                     min_len_m=1.0, upward=True)

    # slope arrows on moderate slopes, one per ~1.2 m grid cell
    gy, gx = np.gradient(smooth, cell)
    gx, gy = gy, gx
    sl_deg = np.degrees(np.arctan(np.hypot(gx, gy)))
    step = max(1, int(round(1.2 / cell)))
    for i in range(step // 2, shape[0], step):
        for j in range(step // 2, shape[1], step):
            if core[i, j] and slope_deg[0] < sl_deg[i, j] < slope_deg[1] and resid[i, j] < bump_m:
                d = -np.array([gx[i, j], gy[i, j]]); d /= np.linalg.norm(d) + 1e-9
                sym.slopes.append((origin + (np.array([i, j]) + 0.5) * cell, d))

    # rubble fields: rough floor at small scale (breakdown too small or dense to separate into blocks)
    fine = raw_floor - ndimage.gaussian_filter(raw_floor, sigma=0.25 / cell)
    rough_fine = ndimage.generic_filter(fine, np.std, size=5)
    rubble = core & (rough_fine > 0.07) & (rough_fine < 0.6)
    rubble = ndimage.binary_opening(rubble, iterations=1) & ~bumps
    rng_r = np.random.default_rng(seed + 1)
    spacing = 0.28
    xs = np.arange(0, shape[0] * cell, spacing); ys = np.arange(0, shape[1] * cell, spacing)
    for x in xs:
        for y in ys:
            q = np.array([x, y]) + rng_r.uniform(-0.08, 0.08, 2)
            ii, jj = int(q[0] / cell), int(q[1] / cell)
            if 0 <= ii < shape[0] and 0 <= jj < shape[1] and rubble[ii, jj]:
                nv = rng_r.integers(5, 8); ang = np.sort(rng_r.uniform(0, 2 * np.pi, nv))
                rad = rng_r.uniform(0.06, 0.12) * rng_r.uniform(0.7, 1.2, nv)
                sym.rubble.append(origin + q + np.column_stack([np.cos(ang) * rad, np.sin(ang) * rad]))

    # sediment stipple: smooth, gentle floor
    rough = ndimage.generic_filter(resid, np.std, size=5)
    sed = core & (rough < 0.025) & (sl_deg < slope_deg[0]) & ~ndimage.binary_dilation(bumps, iterations=2)
    sed = ndimage.binary_opening(sed, iterations=2)
    rng = np.random.default_rng(seed)
    cells = np.argwhere(sed)
    if len(cells):
        pick = cells[rng.random(len(cells)) < 0.18]
        sym.sediment = origin + (pick + rng.random(pick.shape)) * cell

    area = lambda m: round(float(m.sum() * cell * cell), 1)
    sym.stats = {"breakdown_blocks": len(sym.breakdown), "rubble_area_m2": area(rubble), "floor_step_lines": len(sym.floor_steps),
                 "ceiling_step_lines": len(sym.ceiling_steps), "slope_arrows": len(sym.slopes),
                 "sediment_area_m2": area(sed), "interior_area_m2": area(inside)}
    return sym


def draw_map(ax, po: PlanOutlines, sym: Symbols, transform=lambda P: P, lw=1.0, walls=True):
    """Draw a cave-map style plan with matplotlib, in black ink. transform maps (N,2) metres -> plot coords."""
    ink = "#111"
    if len(sym.sediment):
        S = transform(sym.sediment); ax.scatter(S[:, 0], S[:, 1], s=0.6 * lw, c=ink, linewidths=0)
    for R in sym.breakdown:
        Q = transform(np.vstack([R, R[:1]])); ax.plot(Q[:, 0], Q[:, 1], color=ink, lw=0.8 * lw)
    for R in sym.rubble:
        Q = transform(np.vstack([R, R[:1]])); ax.plot(Q[:, 0], Q[:, 1], color=ink, lw=0.55 * lw)
    for line, d in sym.floor_steps:
        Q = transform(line); ax.plot(Q[:, 0], Q[:, 1], color=ink, lw=1.1 * lw)
        for t in range(0, len(line), 5):
            a = line[t]; b = a + d[t] * 0.18
            A, B = transform(np.array([a, b])); ax.plot([A[0], B[0]], [A[1], B[1]], color=ink, lw=1.0 * lw)
    for line, d in sym.ceiling_steps:
        Q = transform(line); ax.plot(Q[:, 0], Q[:, 1], color=ink, lw=0.9 * lw, ls=(0, (4, 3)))
        for t in range(0, len(line), 8):
            a = line[t]
            for s in (-0.5, 0.5):
                v = d[t] * 0.2 + np.array([-d[t][1], d[t][0]]) * 0.1 * s * 2
                A, B = transform(np.array([a, a + v])); ax.plot([A[0], B[0]], [A[1], B[1]], color=ink, lw=0.8 * lw)
    for p, d in sym.slopes:
        A, B = transform(np.array([p - d * 0.3, p + d * 0.3]))
        ax.annotate("", xy=B, xytext=A, arrowprops=dict(arrowstyle="-|>", color=ink, lw=0.9 * lw, mutation_scale=7 * lw))
    if walls:
        for P in po.walls:
            Q = transform(np.vstack([P, P[:1]])); ax.plot(Q[:, 0], Q[:, 1], color=ink, lw=2.2 * lw)
