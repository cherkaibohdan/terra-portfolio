"""Depression detection on a DEM with known, planted pits."""

from __future__ import annotations

import numpy as np

from cavemap.leads.dem import DemGrid, hillshade_array
from cavemap.leads.depressions import (
    DetectionParams,
    detect_depressions,
    depression_depth,
    fill_depressions,
    score_candidate,
)
from cavemap.leads.geo import BBox

CELL_M = 2.0


def _planted_dem():
    """A tilted plane with three conical pits of known depth and one shallow dimple."""
    rows = cols = 200
    yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float64)
    elev = 400.0 + 0.02 * xx + 0.01 * yy  # gentle slope, no natural closed sinks

    pits = [
        {"row": 60, "col": 60, "radius_m": 14.0, "depth_m": 4.0},
        {"row": 130, "col": 70, "radius_m": 8.0, "depth_m": 2.0},
        {"row": 100, "col": 150, "radius_m": 20.0, "depth_m": 6.0},
    ]
    for pit in pits:
        radius_cells = pit["radius_m"] / CELL_M
        distance = np.hypot(yy - pit["row"], xx - pit["col"])
        inside = distance <= radius_cells
        elev[inside] -= pit["depth_m"] * (1.0 - distance[inside] / radius_cells)

    # A dimple far too shallow to be worth a drive out: 0.4 m on a slope leaves
    # only ~0.25 m of closed depression once the hollow can drain downhill.
    distance = np.hypot(yy - 40, xx - 160)
    inside = distance <= 6
    elev[inside] -= 0.4 * (1.0 - distance[inside] / 6)

    grid = DemGrid(
        elev=elev.astype(np.float32),
        bbox=BBox(-98.30, 30.20, -98.30 + cols * CELL_M / 96_000.0, 30.20 + rows * CELL_M / 110_574.0),
        cell_m=CELL_M,
        source="synthetic test surface",
    )
    return grid, pits


def test_fill_leaves_a_monotone_slope_untouched():
    slope = (400 + 0.05 * np.mgrid[0:50, 0:50][1]).astype(np.float32)
    filled = fill_depressions(slope)
    assert np.allclose(filled, slope, atol=1e-6)
    assert depression_depth(slope).max() < 1e-6


def test_planted_pits_are_found_with_about_the_right_depth():
    grid, pits = _planted_dem()
    candidates = detect_depressions(grid, None, DetectionParams(min_depth_m=0.6))
    assert len(candidates) == 3, [c.to_dict() for c in candidates]

    for pit in pits:
        lon, lat = grid.lonlat_of(pit["row"], pit["col"])
        nearest = min(candidates, key=lambda c: abs(c.lon - lon) + abs(c.lat - lat))
        row, col = grid.rowcol_of(nearest.lon, nearest.lat)
        assert abs(row - pit["row"]) <= 2 and abs(col - pit["col"]) <= 2
        # The rim of a cone on a slope sits slightly below the apex depth.
        assert pit["depth_m"] * 0.6 <= nearest.depth_m <= pit["depth_m"] * 1.2
        expected_area = np.pi * pit["radius_m"] ** 2
        assert 0.3 * expected_area <= nearest.area_m2 <= 1.6 * expected_area


def test_shallow_noise_is_filtered_out():
    grid, _ = _planted_dem()
    candidates = detect_depressions(grid, None, DetectionParams(min_depth_m=0.6))
    for candidate in candidates:
        assert candidate.depth_m >= 0.6
    # Lowering the floor exposes the dimple that the default settings suppress.
    loose = detect_depressions(
        grid, None, DetectionParams(min_depth_m=0.1, depth_threshold_m=0.03, min_area_m2=4.0)
    )
    assert len(loose) == len(candidates) + 1
    assert min(candidate.depth_m for candidate in loose) < 0.4


def test_candidates_are_clipped_to_the_property_boundary():
    grid, pits = _planted_dem()
    # A boundary around the western half only: the eastern pit must drop out.
    mid_lon = 0.5 * (grid.bbox.west + grid.bbox.east)
    boundary = [
        (grid.bbox.west + 1e-5, grid.bbox.south + 1e-5),
        (mid_lon, grid.bbox.south + 1e-5),
        (mid_lon, grid.bbox.north - 1e-5),
        (grid.bbox.west + 1e-5, grid.bbox.north - 1e-5),
    ]
    inside = detect_depressions(grid, boundary, DetectionParams(min_depth_m=0.6))
    assert len(inside) == 2
    assert all(candidate.lon < mid_lon for candidate in inside)


def test_candidates_are_ranked_and_numbered_by_score():
    grid, _ = _planted_dem()
    candidates = detect_depressions(grid, None, DetectionParams(min_depth_m=0.6))
    scores = [c.score for c in candidates]
    assert scores == sorted(scores, reverse=True)
    assert [c.local_id for c in candidates] == [1, 2, 3]
    for candidate in candidates:
        assert 0 <= candidate.score <= 100
        assert abs(sum(candidate.score_parts.values()) - candidate.score) < 0.11


def test_score_rises_with_depth_and_roundness():
    deeper, _ = score_candidate(depth_m=4.0, area_m2=400, compactness=0.9, depth_ratio=0.2)
    shallower, _ = score_candidate(depth_m=1.0, area_m2=400, compactness=0.9, depth_ratio=0.2)
    assert deeper > shallower
    round_hollow, _ = score_candidate(depth_m=2.0, area_m2=400, compactness=0.95, depth_ratio=0.1)
    ditch, _ = score_candidate(depth_m=2.0, area_m2=400, compactness=0.2, depth_ratio=0.1)
    assert round_hollow > ditch
    huge, _ = score_candidate(depth_m=2.0, area_m2=200_000, compactness=0.9, depth_ratio=0.02)
    assert huge < round_hollow


def test_hillshade_is_a_grey_image_of_the_same_shape():
    grid, _ = _planted_dem()
    shaded = hillshade_array(grid.elev, grid.cell_m)
    assert shaded.shape == grid.elev.shape
    assert shaded.dtype == np.uint8
    assert shaded.min() < shaded.max()
