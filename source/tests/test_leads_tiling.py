"""Large properties are fetched as aligned tiles and stitched without seams."""

from __future__ import annotations

import io
import urllib.parse

import numpy as np
import tifffile

from cavemap.leads import dem
from cavemap.leads.geo import BBox


def _fake_service(calls):
    def fake_get(url, params, timeout):
        calls.append(params)
        assert params["bboxSR"] == params["imageSR"] == "3857"
        xmin, ymin, xmax, ymax = (float(v) for v in params["bbox"].split(","))
        width, height = (int(v) for v in params["size"].split(","))
        # The real service widens a side whose aspect does not match the pixels;
        # requests must already be whole square pixels.
        assert abs((xmax - xmin) / width - (ymax - ymin) / height) < 1e-6
        lon = dem.inv_merc_x(xmin + (np.arange(width) + 0.5) * (xmax - xmin) / width)
        lat = dem.inv_merc_y(ymax - (np.arange(height) + 0.5) * (ymax - ymin) / height)
        lon_grid, lat_grid = np.meshgrid(lon, lat)
        # A smooth analytic surface: any misaligned tile shows up as a jump.
        elev = (300 + 4000 * (lon_grid + 98.3) + 9000 * (lat_grid - 30.2)).astype(np.float32)
        buffer = io.BytesIO()
        tifffile.imwrite(buffer, elev)
        return buffer.getvalue()
    return fake_get


def test_tiles_stitch_seamlessly(monkeypatch):
    calls = []
    monkeypatch.setattr(dem, "_http_get", _fake_service(calls))
    bbox = BBox(-98.30, 30.20, -98.27, 30.225)  # ~2.9 km x 2.8 km
    grid, notices = dem.fetch_dem_tiled(bbox, cell_m=3.0, tile_pixels=400, workers=2)
    rows, cols = grid.shape
    assert len(calls) == int(np.ceil(rows / 400)) * int(np.ceil(cols / 400)) > 1
    assert abs(grid.cell_m - 3.0) < 1e-9
    assert grid.mercator
    assert np.isfinite(grid.elev).all()
    # Along a row the analytic surface rises linearly; seams would break that.
    steps = np.diff(grid.elev[rows // 2].astype(np.float64))
    assert np.allclose(steps, steps.mean(), atol=1e-3)
    steps = np.diff(grid.elev[:, cols // 2].astype(np.float64))
    assert np.allclose(steps, steps.mean(), atol=1e-3)
    assert any("tiles" in n for n in notices)


def test_memory_guard_coarsens_and_says_so(monkeypatch):
    monkeypatch.setattr(dem, "_http_get", _fake_service([]))
    bbox = BBox(-98.40, 30.10, -98.20, 30.30)  # ~19 km x 22 km
    grid, notices = dem.fetch_dem_tiled(bbox, cell_m=1.0, tile_pixels=1000, max_cells=2_000_000)
    assert grid.elev.size <= 2_100_000
    assert grid.cell_m > 1.0
    assert any("too large" in n for n in notices)


def test_small_area_uses_one_request(monkeypatch):
    calls = []
    monkeypatch.setattr(dem, "_http_get", _fake_service(calls))
    grid, _ = dem.fetch_dem_tiled(BBox(-98.30, 30.20, -98.295, 30.205), cell_m=3.0)
    assert len(calls) == 1 and grid.shape[0] > 8


def test_flaky_tile_is_retried_then_split(monkeypatch):
    calls = []
    good = _fake_service(calls)
    state = {"fail": 0}

    def flaky(url, params, timeout):
        width, height = (int(v) for v in params["size"].split(","))
        if width * height >= 300 * 300 and state["fail"] < 50:
            state["fail"] += 1
            raise dem.DemUnavailable("HTTP Error 502: Bad Gateway")
        return good(url, params, timeout)

    monkeypatch.setattr(dem, "_http_get", flaky)
    monkeypatch.setattr("time.sleep", lambda s: None)
    bbox = BBox(-98.30, 30.20, -98.28, 30.215)
    grid, _ = dem.fetch_dem_tiled(bbox, cell_m=3.0, tile_pixels=400, workers=1)
    assert np.isfinite(grid.elev).all()
    steps = np.diff(grid.elev[grid.shape[0] // 2].astype(np.float64))
    assert np.allclose(steps, steps.mean(), atol=1e-3)


def test_cell_lookup_round_trips_in_mercator():
    plan = dem.mercator_plan(BBox(-98.30, 30.20, -98.27, 30.225), 3.0)
    grid = dem.DemGrid(elev=np.zeros((plan.height, plan.width), dtype=np.float32),
                       bbox=plan.lonlat_bbox(), cell_m=plan.cell_m, mercator=True)
    for row, col in ((0, 0), (plan.height - 1, plan.width - 1), (plan.height // 3, plan.width // 2)):
        lon, lat = grid.lonlat_of(row, col)
        assert grid.rowcol_of(float(lon), float(lat)) == (row, col)
    # Ground size of a cell is the same north-south and east-west.
    lon0, lat0 = grid.lonlat_of(100, 100)
    lon1, lat1 = grid.lonlat_of(101, 101)
    ns = (lat0 - lat1) * 110_574.0 * 1.0
    ew = (lon1 - lon0) * 111_320.0 * np.cos(np.radians(lat0))
    assert abs(ns - ew) / ew < 0.01


def test_legacy_dem_and_pins_are_corrected_in_place(tmp_path):
    import json as _json

    from cavemap.leads.store import LeadStore
    from cavemap.leads.depressions import Candidate

    # A DEM saved by the old code: requested box recorded, latitude actually wider.
    path = tmp_path / "old.npz"
    elev = np.zeros((765, 800), dtype=np.float32)
    np.savez_compressed(path, elev=elev, bbox=np.array([-98.315, 30.195, -98.285, 30.22]),
                        cell_m=np.array([3.607]),
                        meta=np.array([_json.dumps({"source": "USGS", "fetched_at": "x"})]))
    store = LeadStore(tmp_path / "db")
    pid = store.create_project("old", [(-98.31, 30.20), (-98.29, 30.20), (-98.29, 30.215)], dem_path=str(path))
    pin = Candidate(local_id=1, lon=-98.30, lat=30.22, depth_m=1, mean_depth_m=1, area_m2=50, width_m=8,
                    compactness=1, depth_ratio=.1, score=50)
    store.replace_candidates(pid, [pin])
    cid = store.list_candidates(pid)[0]["id"]
    store.review_candidate(cid, priority=1, notes="Ryan: definitely check")

    fixed = dem.fix_legacy_extent(path)
    assert fixed is not None
    centre, stretch = fixed
    store.stretch_detector_latitudes(pid, centre, stretch)
    grid = dem.load_dem(path)
    # The service's real extent for this request (verified against 3DEP on 2026-10-02).
    assert abs(grid.bbox.south - 30.19315625) < 1e-7 and abs(grid.bbox.north - 30.22184375) < 1e-7
    moved = store.get_candidate(cid)
    assert abs(moved["lat"] - (30.2075 + 0.0125 * 0.0286875 / 0.025)) < 1e-9
    assert moved["priority"] == 1 and moved["notes"] == "Ryan: definitely check"
    assert dem.fix_legacy_extent(path) is None  # idempotent
