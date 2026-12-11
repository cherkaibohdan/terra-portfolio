"""First-pass terrain depression detection on a bare-earth DEM.

The method is deliberately transparent, with no learned model:

1.  Fill every closed depression in the DEM (grey-scale morphological
    reconstruction by erosion -- the standard hydrological sink fill). The
    filled surface is what the terrain would look like if every hollow were
    flooded to its spill point.
2.  ``depth = filled - dem``. A cell with positive depth sits below the lowest
    escape route out of its hollow, so this is a real closed-depression depth,
    not a smoothing residual.
3.  Threshold the depth, label the connected components, and measure each one:
    maximum depth, ground area, mean depth, and shape.
4.  Discard trivial and implausible features: too shallow, too small, too large,
    touching the raster edge (where the spill point is unknown), or outside the
    property boundary.
5.  Score what is left with a published weighted formula and emit one pin per
    depression at its deepest point.

The score ranks leads for a human to look at. It is not a probability that a
cave exists. Most closed depressions in a DEM are stock ponds, quarry scrapes,
road ditches, plough marks, or DEM artifacts.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Sequence

import numpy as np
from scipy import ndimage
from skimage.morphology import reconstruction

from .dem import DemGrid
from .geo import Point, points_in_polygon


@dataclass
class DetectionParams:
    """Everything the operator can turn. Stored with each run for the record."""

    min_depth_m: float = 0.6          # ignore hollows shallower than this
    depth_threshold_m: float = 0.25   # cell counts as "in a depression" above this
    min_area_m2: float = 25.0         # ~5 m across
    max_area_m2: float = 40_000.0     # 4 ha: bigger is a valley or reservoir
    max_candidates: int = 3000        # all of them on a big ranch, so the trained model ranks every dip
    smooth_cells: float = 0.0         # optional pre-smoothing, in cells
    drop_edge_touching: bool = True
    # Hydro-flattened water: 3DEP sets lakes and ponds to one constant elevation,
    # so a depression whose floor is dead flat over a large share of its area is
    # almost certainly standing water (a stock tank), not an open sink.
    flat_tolerance_m: float = 0.02
    water_flat_fraction: float = 0.25
    water_min_flat_cells: int = 6


@dataclass
class Candidate:
    """One depression offered for review."""

    local_id: int
    lon: float
    lat: float
    depth_m: float
    mean_depth_m: float
    area_m2: float
    width_m: float
    compactness: float                # 1.0 = a perfect circle
    depth_ratio: float                # depth / width, steepness of the hollow
    score: float                      # 0-100 algorithm ranking, NOT a probability
    score_parts: Dict[str, float] = field(default_factory=dict)
    rim_elev_m: float = 0.0
    floor_elev_m: float = 0.0
    flat_floor_m2: float = 0.0        # area within flat_tolerance of the floor
    likely_water: bool = False        # hydro-flattened floor: probably a pond
    outline: List[List[float]] = field(default_factory=list)  # [[lon, lat], ...] of the closed depression

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def fill_depressions(elev: np.ndarray) -> np.ndarray:
    """Return the sink-filled surface (every closed hollow raised to its spill point)."""
    finite = np.isfinite(elev)
    if not finite.any():
        return elev.copy()
    work = elev.astype(np.float64, copy=True)
    # Nodata must not act as an escape route, so raise it above the terrain.
    high = float(np.nanmax(work[finite])) + 1000.0
    work[~finite] = high
    seed = np.full_like(work, high)
    seed[0, :] = work[0, :]
    seed[-1, :] = work[-1, :]
    seed[:, 0] = work[:, 0]
    seed[:, -1] = work[:, -1]
    filled = reconstruction(seed, work, method="erosion")
    return np.asarray(filled, dtype=np.float64)


def depression_depth(elev: np.ndarray, smooth_cells: float = 0.0) -> np.ndarray:
    """Depth of each cell below the spill point of the hollow that contains it."""
    work = elev.astype(np.float64, copy=True)
    if smooth_cells and smooth_cells > 0:
        finite = np.isfinite(work)
        filled_for_smooth = np.where(finite, work, np.nanmedian(work[finite]))
        smoothed = ndimage.gaussian_filter(filled_for_smooth, smooth_cells)
        work = np.where(finite, smoothed, np.nan)
    depth = fill_depressions(work) - work
    depth[~np.isfinite(depth)] = 0.0
    return np.clip(depth, 0.0, None)


def score_candidate(
    depth_m: float,
    area_m2: float,
    compactness: float,
    depth_ratio: float,
) -> tuple[float, Dict[str, float]]:
    """Transparent 0-100 ranking score with its component parts.

    Weights reflect what a caver looks for in LiDAR terrain: a distinct drop,
    a roughly round hollow rather than a linear ditch, an entrance-scale
    footprint, and steep sides rather than a shallow dish. They are judgement,
    not fitted parameters -- no labelled outcome data exists yet.
    """
    depth_points = 40.0 * min(depth_m / 5.0, 1.0)
    shape_points = 25.0 * max(0.0, min(compactness, 1.0))
    # Entrance-scale sweet spot: 50-2000 m^2, tapering outside it.
    if area_m2 <= 0:
        size_points = 0.0
    elif area_m2 < 50.0:
        size_points = 20.0 * (area_m2 / 50.0)
    elif area_m2 <= 2000.0:
        size_points = 20.0
    else:
        size_points = 20.0 * max(0.0, 1.0 - (np.log10(area_m2 / 2000.0) / 1.5))
    steepness_points = 15.0 * min(depth_ratio / 0.25, 1.0)
    parts = {
        "depth": round(float(depth_points), 2),
        "shape": round(float(shape_points), 2),
        "size": round(float(size_points), 2),
        "steepness": round(float(steepness_points), 2),
    }
    total = round(float(sum(parts.values())), 1)
    return total, parts


def flat_floor_cells(
    elev: np.ndarray,
    labels: np.ndarray,
    window,
    label: int,
    tolerance_m: float,
) -> int:
    """Count cells of one depression lying within `tolerance_m` of its lowest cell."""
    inside = labels[window] == label
    values = elev[window][inside]
    values = values[np.isfinite(values)]
    if values.size == 0:
        return 0
    return int(np.count_nonzero(values <= values.min() + tolerance_m))


def depression_outline(grid: DemGrid, labels: np.ndarray, window, label: int, max_points: int = 64) -> List[List[float]]:
    """Simplified boundary of one depression in lon/lat, for drawing on the map."""
    from skimage.measure import approximate_polygon, find_contours

    r0 = max(window[0].start - 1, 0)
    c0 = max(window[1].start - 1, 0)
    r1 = min(window[0].stop + 1, labels.shape[0])
    c1 = min(window[1].stop + 1, labels.shape[1])
    mask = (labels[r0:r1, c0:c1] == label).astype(float)
    mask = np.pad(mask, 1)
    contours = find_contours(mask, 0.5)
    if not contours:
        return []
    ring = max(contours, key=len)
    tolerance = 0.5
    simplified = approximate_polygon(ring, tolerance)
    while len(simplified) > max_points:
        tolerance *= 1.6
        simplified = approximate_polygon(ring, tolerance)
    rows = simplified[:, 0] - 1 + r0
    cols = simplified[:, 1] - 1 + c0
    lon, lat = grid.lonlat_of(rows - 0.5, cols - 0.5)
    return [[round(float(x), 7), round(float(y), 7)] for x, y in zip(np.atleast_1d(lon), np.atleast_1d(lat))]


def detect_depressions(
    grid: DemGrid,
    boundary: Optional[Sequence[Point]] = None,
    params: Optional[DetectionParams] = None,
) -> List[Candidate]:
    """Find closed depressions in `grid`, optionally clipped to a boundary."""
    p = params or DetectionParams()
    depth = depression_depth(grid.elev, p.smooth_cells)
    cell_area = grid.cell_m * grid.cell_m

    mask = depth > p.depth_threshold_m
    if not mask.any():
        return []
    labels, count = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    if count == 0:
        return []

    objects = ndimage.find_objects(labels)
    max_depths = ndimage.maximum(depth, labels, index=np.arange(1, count + 1))
    sums = ndimage.sum(depth, labels, index=np.arange(1, count + 1))
    sizes = ndimage.sum(mask, labels, index=np.arange(1, count + 1))
    peak_positions = ndimage.maximum_position(depth, labels, index=np.arange(1, count + 1))

    height, width = grid.elev.shape
    filled = fill_depressions(grid.elev)

    rows: List[Candidate] = []
    for index in range(count):
        area_m2 = float(sizes[index]) * cell_area
        max_depth = float(max_depths[index])
        if max_depth < p.min_depth_m:
            continue
        if area_m2 < p.min_area_m2 or area_m2 > p.max_area_m2:
            continue
        window = objects[index]
        if p.drop_edge_touching and (
            window[0].start == 0
            or window[1].start == 0
            or window[0].stop >= height
            or window[1].stop >= width
        ):
            continue
        box_h = (window[0].stop - window[0].start) * grid.cell_m
        box_w = (window[1].stop - window[1].start) * grid.cell_m
        # Equivalent-circle diameter is a fairer "width" than the bounding box.
        equivalent_diameter = 2.0 * float(np.sqrt(area_m2 / np.pi))
        box_area = max(box_h * box_w, 1e-9)
        compactness = float(min(1.0, area_m2 / box_area / 0.785))  # vs. inscribed ellipse
        elongation = float(min(box_h, box_w) / max(box_h, box_w, 1e-9))
        compactness = float(min(compactness, 1.0) * (0.5 + 0.5 * elongation))
        depth_ratio = float(max_depth / max(equivalent_diameter, 1e-9))
        mean_depth = float(sums[index] / max(sizes[index], 1))
        row, col = peak_positions[index]
        lon, lat = grid.lonlat_of(row, col)
        score, parts = score_candidate(max_depth, area_m2, compactness, depth_ratio)
        flat_cells = flat_floor_cells(grid.elev, labels, window, index + 1, p.flat_tolerance_m)
        likely_water = bool(
            flat_cells >= p.water_min_flat_cells
            and flat_cells >= p.water_flat_fraction * float(sizes[index])
        )
        rows.append(
            Candidate(
                local_id=0,
                lon=round(float(lon), 7),
                lat=round(float(lat), 7),
                depth_m=round(max_depth, 2),
                mean_depth_m=round(mean_depth, 2),
                area_m2=round(area_m2, 1),
                width_m=round(equivalent_diameter, 1),
                compactness=round(compactness, 3),
                depth_ratio=round(depth_ratio, 4),
                score=score,
                score_parts=parts,
                rim_elev_m=round(float(filled[row, col]), 2),
                floor_elev_m=round(float(grid.elev[row, col]), 2),
                flat_floor_m2=round(flat_cells * cell_area, 1),
                likely_water=likely_water,
                outline=depression_outline(grid, labels, window, index + 1),
            )
        )

    if boundary:
        keep = points_in_polygon([c.lon for c in rows], [c.lat for c in rows], boundary)
        rows = [c for c, inside in zip(rows, keep) if inside]

    rows.sort(key=lambda c: (-c.score, -c.depth_m))
    rows = rows[: p.max_candidates]
    for number, candidate in enumerate(rows, start=1):
        candidate.local_id = number
    return rows
