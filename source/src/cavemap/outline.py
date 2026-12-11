"""Plan-view outlines for rooms and any passage shape (no centerline needed).

Cave cartographers draw walls roughly at waist height above the local floor, and often show the
maximum extent (drip line / overhangs) separately. We compute both from a point cloud:

  floor DEM   : per 2D cell, a low percentile of z, then hole-filled and smoothed
  headroom    : per column, the first vertical void above the floor, averaged over open columns nearby
  wall height : h = min(1.0 m, headroom / 2): waist height in walking passage, mid-gap in crawls
  interior    : columns open at the wall height (floor below, roof above, no points at h), closed,
                hole-filled (pillars kept), then grown one cell into the scanned wall cells
  wall outline: boundary of that interior. Built from positive evidence, not by carving wall cells
                out of a walkable mask, so it is stable across cell sizes (see scripts/eval_outlines.py)
  max extent  : boundary of the filled occupancy of all points (drip line)
  low ceiling : cells where ceiling-minus-floor is below a threshold (crawl zones) -> flagged

Every outline is a list of closed polygons in metres. Nothing here assumes a tube.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage
from skimage import measure


@dataclass
class PlanOutlines:
    cell: float
    origin: np.ndarray                 # (2,) xy of grid corner
    floor: np.ndarray                  # (nx, ny) floor elevation, NaN outside
    ceiling: np.ndarray                # (nx, ny)
    walls: list[np.ndarray]            # polygons (K,2) at wall-band height
    extent: list[np.ndarray]           # polygons of max extent (drip line)
    low_zones: list[np.ndarray]        # polygons where 0.3 m <= headroom < low_ceiling_m (crawls)
    open_zones: list[np.ndarray] = field(default_factory=list)  # one surface only: open to sky or roof unscanned
    stats: dict = field(default_factory=dict)
    very_low_zones: list[np.ndarray] = field(default_factory=list)  # paired surface evidence under 0.3 m


def _grid(xy, cell, origin, shape):
    ij = np.floor((xy - origin) / cell).astype(int)
    ij[:, 0] = np.clip(ij[:, 0], 0, shape[0] - 1)
    ij[:, 1] = np.clip(ij[:, 1], 0, shape[1] - 1)
    return ij


def _per_cell(ij, vals, shape, q):
    """percentile q of vals per cell (vectorised via sort)."""
    flat = ij[:, 0] * shape[1] + ij[:, 1]
    order = np.lexsort((vals, flat))
    flat, vals = flat[order], vals[order]
    out = np.full(shape[0] * shape[1], np.nan)
    starts = np.r_[0, np.flatnonzero(np.diff(flat)) + 1]
    ends = np.r_[starts[1:], len(flat)]
    k = (starts + np.round((ends - starts - 1) * q)).astype(int)
    out[flat[starts]] = vals[k]
    return out.reshape(shape)


def _polys(mask, cell, origin, min_area_m2):
    mask = np.pad(mask, 1)
    out = []
    for c in measure.find_contours(mask.astype(float), 0.5):
        P = (c - 1 + 0.5) * cell + origin
        x, y = P[:, 0], P[:, 1]
        area = 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))
        if area >= min_area_m2:
            out.append(P)
    return sorted(out, key=lambda P: -len(P))


def _disk(radius_cells: float) -> np.ndarray:
    r = max(1, int(round(radius_cells)))
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r + 0.5


def _column_evidence(flat, z, lo_c, hi_c, n, slot=0.05):
    """Per cell, for the height interval [lo_c, hi_c] (per-cell arrays): fraction of 5 cm slots holding
    at least one point, whether any point lies below the interval, whether any lies above it."""
    zl, zh = lo_c[flat], hi_c[flat]
    inb = (z >= zl) & (z <= zh)
    key = np.unique(flat[inb].astype(np.int64) * 4096 + np.floor((z[inb] - zl[inb]) / slot).astype(np.int64))
    nslots = np.maximum(np.ceil((hi_c - lo_c) / slot), 1.0)
    cover = np.bincount(key // 4096, minlength=n) / nslots
    return cover, np.bincount(flat[z < zl], minlength=n) > 0, np.bincount(flat[z > zh], minlength=n) > 0


def _first_gap(flat, z, n, gap_min):
    """Per cell: the vertical gap above the lowest surface (clearance).

    Points in a column are sorted by z; the first jump larger than gap_min separates the floor surface
    from whatever is above it (ceiling, overhang, or another level). Cells with no such jump get NaN
    clearance (a single surface: open roof, missing floor, or a wall with no void)."""
    order = np.lexsort((z, flat))
    f, zz = flat[order], z[order]
    same = f[1:] == f[:-1]
    dz = np.where(same, np.diff(zz), 0.0)
    big = np.flatnonzero(dz > gap_min)
    gap = np.full(n, np.nan)
    if len(big):
        cells = f[big]
        first = np.r_[True, cells[1:] != cells[:-1]]          # big is sorted by cell then z
        b = big[first]
        gap[f[b]] = dz[b]
    return gap


def _very_low_evidence(pts, flat, candidate_cells):
    """Find two separated sample bands after removing local planar slope.

    This is evidence of very small vertical separation, not certified clearance.
    A z range alone can be a single incline, so each eligible cell is detrended
    against XY before testing for exactly one gap over 5 cm, with at least three
    samples on either side. Sparse, ill-conditioned or unresolved cells stay
    unknown. Only eligible points/cells need the additional working arrays.
    """
    found = np.zeros(len(candidate_cells), bool)
    selected = np.flatnonzero(candidate_cells[flat])
    if len(selected) < 6:
        return found
    cells, group, counts = np.unique(flat[selected], return_inverse=True, return_counts=True)
    k = len(cells)
    xy = pts[selected, :2]
    z = pts[selected, 2]
    mean = lambda values: np.bincount(group, weights=values, minlength=k) / counts
    xc, yc = xy[:, 0] - mean(xy[:, 0])[group], xy[:, 1] - mean(xy[:, 1])[group]
    zc = z - mean(z)[group]
    xx, yy, cross = mean(xc * xc), mean(yc * yc), mean(xc * yc)
    xz, yz = mean(xc * zc), mean(yc * zc)
    determinant = xx * yy - cross * cross
    constrained = (counts >= 6) & (determinant > np.maximum(1e-20, 1e-8 * (xx + yy)**2))
    sx = np.divide(xz * yy - yz * cross, determinant, out=np.zeros(k), where=constrained)
    sy = np.divide(yz * xx - xz * cross, determinant, out=np.zeros(k), where=constrained)
    residual = zc - sx[group] * xc - sy[group] * yc
    order = np.lexsort((residual, group))
    labels, residual = group[order], residual[order]
    gaps = np.diff(residual)
    cuts = np.flatnonzero((labels[1:] == labels[:-1]) & (gaps > 0.05))
    if not len(cuts):
        return found
    owners = labels[cuts]
    jumps = np.bincount(owners, minlength=k)
    starts = np.r_[0, np.cumsum(counts)[:-1]]
    lower_count = cuts - starts[owners] + 1
    upper_count = counts[owners] - lower_count
    good = constrained[owners] & (jumps[owners] == 1) & (lower_count >= 3) & (upper_count >= 3)
    good &= gaps[cuts] < 0.3
    found[cells[owners[good]]] = True
    return found


def plan_outlines(pts: np.ndarray, cell: float = 0.1, band: tuple[float, float] = (0.4, 1.6),
                  low_ceiling_m: float = 1.0, close_m: float = 0.3, min_area_m2: float = 0.5,
                  adaptive: bool = True, solid_cover: float = 0.25, slice_frac: float = 0.2) -> PlanOutlines:
    """Plan outlines. Walls are the boundary of the passage interior at wall height, where the interior
    is built from positive evidence per column (a floor below the wall height, a void at it, a roof above
    it), never by carving wall cells out of a walkable mask. Floor with no roof joins the interior only
    where enclosed (e.g. under an entrance skylight). Tall, small-footprint scans (pits, shafts) return
    no walls and stats['vertical'] = 'vertical, needs profile view'.

    band: wall band in metres above the local floor for passages with >= 2 m headroom. With adaptive=True
    the band scales with the local headroom H: centre h = min(mid(band), H/2), so crawls are sliced at
    mid-height of the gap. With adaptive=False the fixed band is used everywhere."""
    xy = pts[:, :2]; z = pts[:, 2]
    origin = xy.min(0) - 2 * cell
    shape = tuple((np.ceil((xy.max(0) - origin) / cell) + 3).astype(int))
    n = shape[0] * shape[1]
    ij = _grid(xy, cell, origin, shape)
    flat = ij[:, 0] * shape[1] + ij[:, 1]
    occ = np.zeros(shape, bool)
    occ[ij[:, 0], ij[:, 1]] = True
    close_r = close_m / cell
    extent_mask = ndimage.binary_fill_holes(ndimage.binary_closing(np.pad(occ, 4 + int(close_r)), _disk(close_r)))
    extent_mask = extent_mask[4 + int(close_r):-4 - int(close_r), 4 + int(close_r):-4 - int(close_r)]

    # floor and ceiling surfaces (kept as before for the floor DEM, low-ceiling and open-roof layers)
    floor = _per_cell(ij, z, shape, 0.05)
    ceil = _per_cell(ij, z, shape, 0.95)
    valid = np.isfinite(floor)
    idx = ndimage.distance_transform_edt(~valid, return_distances=False, return_indices=True)
    floor_f = floor[tuple(idx)]
    floor_f = ndimage.median_filter(floor_f, size=max(3, int(round(1.0 / cell)) | 1))
    ceil_f = ceil[tuple(ndimage.distance_transform_edt(~np.isfinite(ceil), return_distances=False, return_indices=True))]

    # local clearance: the first vertical void above the lowest surface in each column
    gap = _first_gap(flat, z, n, gap_min=0.2)
    gap = gap.reshape(shape)
    mid, half = 0.5 * (band[0] + band[1]), 0.5 * (band[1] - band[0])
    if adaptive:
        # passage headroom around each cell: mean clearance of open columns within ~0.5 m (normalised
        # convolution, so walls and empty cells do not drag it down); no evidence -> assume walking height
        ok = np.isfinite(gap) & (gap >= 0.3)
        w = ndimage.gaussian_filter(ok.astype(float), 0.5 / cell)
        H = ndimage.gaussian_filter(np.where(ok, np.minimum(gap, 2 * mid + 1), 0.0), 0.5 / cell) / np.maximum(w, 1e-9)
        H = np.where(w > 0.05, H, 2 * mid)
        h = np.minimum(mid, 0.5 * H)
    else:
        h = np.full(shape, mid)
    lo = floor_f + h * (1 - half / mid)
    hi = floor_f + h * (1 + half / mid)

    # column evidence. Wall evidence ("solid") = points covering a real share of the whole band.
    # Interior evidence ("free") = open at a thin slice at the wall height h: a floor below the slice,
    # something overhead, and the slice itself essentially empty. Coverage is counted in distinct 5 cm
    # slots so a stray boulder or pendant point does not block a column, whatever the cell size.
    # Cells with a floor and no roof (open to sky, or roof out of scanner range) are not free by
    # themselves; they join the interior only when enclosed (hole filling below), so ground outside an
    # entrance is not drawn as passage.
    solid, _, _ = _column_evidence(flat, z, lo.ravel(), hi.ravel(), n)
    solid = solid >= solid_cover
    t = slice_frac * h
    cov, has_below, has_above = _column_evidence(flat, z, (floor_f + h - t).ravel(), (floor_f + h + t).ravel(), n)
    free = (cov < solid_cover) & has_below & has_above
    free = free.reshape(shape); solid = solid.reshape(shape)

    # interior: close small sampling gaps, fill enclosed holes (boulders, unscanned patches) but keep
    # large holes that are mostly wall evidence (pillars), drop slivers and tiny islands
    pad = 4 + int(close_r)
    inter = ndimage.binary_closing(np.pad(free, pad), _disk(close_r))[pad:-pad, pad:-pad]
    filled = ndimage.binary_fill_holes(inter)
    holes, nh = ndimage.label(filled & ~inter)
    if nh:
        hs = ndimage.sum(np.ones(shape), holes, range(1, nh + 1))
        hsol = ndimage.sum(solid, holes, range(1, nh + 1))
        pillar = (hs * cell * cell >= 1.0) & (hsol >= 0.5 * hs)
        filled &= ~np.isin(holes, np.flatnonzero(pillar) + 1)
    inter = ndimage.binary_opening(filled, _disk(0.15 / cell)) if cell < 0.15 else filled
    lab, nl = ndimage.label(inter)
    walls_mask = np.zeros(shape, bool)
    if nl:
        sizes = ndimage.sum(inter, lab, range(1, nl + 1)) * cell * cell
        keep = np.flatnonzero(sizes >= max(min_area_m2, 0.02 * sizes.max())) + 1
        walls_mask = np.isin(lab, keep)
        # the wall surface itself lies in the scanned cells just outside the free ones: draw it there
        walls_mask |= ndimage.binary_dilation(walls_mask) & occ

    head = ceil_f - floor_f
    # Small z spread can mean either a single sampled surface or two surfaces
    # with very little separation. Preserve positive evidence of the latter.
    raw_head = ceil - floor
    eligible = np.isfinite(raw_head) & (raw_head > 0.05) & (raw_head < 0.3)
    very_low = extent_mask & _very_low_evidence(pts, flat, eligible.ravel()).reshape(shape)
    single = extent_mask & (head < 0.3) & ~very_low  # no resolved paired surface evidence
    single = ndimage.binary_opening(single, iterations=2)
    low = extent_mask & (head >= 0.3) & (head < low_ceiling_m)
    low = ndimage.binary_opening(low, iterations=2)

    # vertical features (pits, shafts, stacked chambers): a plan view is misleading, flag it
    area = lambda m: float(m.sum() * cell * cell)
    ext_a = area(extent_mask)
    zr = float(np.percentile(z, 98) - np.percentile(z, 2))
    vert_ratio = zr / max(np.sqrt(ext_a), 1e-6)
    vertical = bool(vert_ratio > 1.4 and zr > 4.0)

    walls = [] if vertical else _polys(walls_mask, cell, origin, min_area_m2)
    extent = _polys(extent_mask, cell, origin, min_area_m2)
    lowz = _polys(low, cell, origin, min_area_m2)
    openz = _polys(single, cell, origin, min_area_m2)
    # Do not open/erode this hazard evidence away; only the requested polygon
    # display threshold applies. Area statistics retain all detected cells.
    verylowz = _polys(very_low, cell, origin, min_area_m2)
    wall_head = H[walls_mask] if adaptive and walls_mask.any() else np.array([2 * mid])
    stats = {"extent_area_m2": round(ext_a, 1), "wall_area_m2": 0.0 if vertical else round(area(walls_mask), 1),
             "low_ceiling_area_m2": round(area(low), 1), "open_or_unscanned_roof_m2": round(area(single), 1),
             "very_low_clearance_area_m2": round(area(very_low), 1),
             "very_low_clearance_evidence": "Two separated slope-detrended sample bands under 0.3 m; not certified minimum clearance.",
             "floor_relief_m": round(float(np.nanpercentile(floor, 98) - np.nanpercentile(floor, 2)), 2),
             "max_headroom_m": round(float(np.nanmax((ceil_f - floor_f)[extent_mask])), 2),
             "median_passage_headroom_m": round(float(np.median(wall_head)), 2),
             "vertical_to_plan_ratio": round(vert_ratio, 2)}
    if vertical:
        stats["vertical"] = "vertical, needs profile view"
        stats["plan_wall_area_m2_if_drawn"] = round(area(walls_mask), 1)
    elif vert_ratio > 1.0 and zr > 3.0:
        stats["steep"] = "steep sections, check against a profile view"
    return PlanOutlines(cell, origin, np.where(extent_mask, floor_f, np.nan), np.where(extent_mask, ceil_f, np.nan),
                        walls, extent, lowz, openz, stats, verylowz)


def _esc(t: str) -> str:
    return str(t).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;')


def outlines_svg(path, po: PlanOutlines, px_per_m: float = 20.0, title: str = "") -> None:
    """Editable SVG in layers a cartographer expects: extent and inferred walls (dashed), clearance evidence,
    floor contours at 1 m, scale bar and north arrow. Layer ids match Illustrator/Inkscape layer names."""
    allp = np.vstack(po.extent + po.walls) if (po.extent or po.walls) else np.zeros((1, 2))
    mn, mx = allp.min(0) - 3, allp.max(0) + 3
    W, H = (mx - mn) * px_per_m
    T = lambda P: np.column_stack([(P[:, 0] - mn[0]) * px_per_m, (mx[1] - P[:, 1]) * px_per_m])
    d = lambda P: "M " + " L ".join(f"{a:.1f},{b:.1f}" for a, b in T(P)) + " Z"
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" width="{W:.0f}" height="{H+40:.0f}" viewBox="0 0 {W:.0f} {H+40:.0f}">',
           '<rect width="100%" height="100%" fill="white"/>']
    out.append('<g id="extent" inkscape:groupmode="layer" inkscape:label="extent (drip line)" fill="none" stroke="#777" stroke-width="1" stroke-dasharray="5,4">')
    out += [f'<path d="{d(P)}"/>' for P in po.extent] + ['</g>']
    out.append('<g id="open-roof" inkscape:groupmode="layer" inkscape:label="no roof detected (open to sky or unscanned)" fill="#f5b700" fill-opacity="0.12" stroke="#b58700" stroke-width="0.8" stroke-dasharray="2,2">')
    out += [f'<path d="{d(P)}"/>' for P in po.open_zones] + ['</g>']
    out.append('<g id="low-ceiling" inkscape:groupmode="layer" inkscape:label="low ceiling (under 1 m)" fill="#d6336c" fill-opacity="0.12" stroke="#d6336c" stroke-width="0.8">')
    out += [f'<path d="{d(P)}"/>' for P in po.low_zones] + ['</g>']
    out.append('<g id="very-low-clearance" inkscape:groupmode="layer" inkscape:label="very low separation evidence (under 0.3 m; verify)" fill="#b2182b" fill-opacity="0.28" stroke="#8b0c1d" stroke-width="1.2">')
    out += [f'<path d="{d(P)}"/>' for P in po.very_low_zones] + ['</g>']
    # floor contours
    fl = po.floor
    if np.isfinite(fl).any():
        levels = np.arange(np.floor(np.nanmin(fl)), np.ceil(np.nanmax(fl)) + 1, 1.0)
        out.append('<g id="floor-contours" inkscape:groupmode="layer" inkscape:label="floor contours 1 m" fill="none" stroke="#2a9daa" stroke-width="0.6" opacity="0.7">')
        f2 = np.where(np.isfinite(fl), fl, np.nanmin(fl) - 10)
        for lv in levels:
            for c in measure.find_contours(f2, lv):
                P = (c + 0.5) * po.cell + po.origin
                if len(P) > 6:
                    out.append(f'<path d="{d(P)[:-2]}"/>')
        out.append('</g>')
    out.append('<g id="walls" inkscape:groupmode="layer" inkscape:label="inferred boundaries (verify against scan)" fill="none" stroke="black" stroke-width="2" stroke-dasharray="6,3">')
    out += [f'<path d="{d(P)}"/>' for P in po.walls] + ['</g>']
    # scale bar 5 m and north arrow
    sb = 5 * px_per_m
    out.append(f'<g id="furniture" inkscape:groupmode="layer" inkscape:label="scale and north" font-family="sans-serif" font-size="11">'
               f'<line x1="20" y1="{H+20:.0f}" x2="{20+sb:.0f}" y2="{H+20:.0f}" stroke="black" stroke-width="3"/>'
               f'<text x="{20+sb/2:.0f}" y="{H+35:.0f}" text-anchor="middle">5 m</text>'
               f'<path d="M {W-30:.0f},20 L {W-38:.0f},40 L {W-22:.0f},40 Z" fill="black"/><text x="{W-34:.0f}" y="55">N*</text>'
               f'<text x="20" y="16">{_esc(title)} draft from scan. Dashed boundaries are inferred. N* = scan frame north, not verified. Verify before use.</text></g>')
    out.append('</svg>')
    open(path, "w").write("\n".join(out))
