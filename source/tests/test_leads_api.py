"""End-to-end test of the review workflow through the server's API layer.

3DEP is not called: a synthetic elevation grid is substituted, so the test runs
offline and deterministically. The network path itself is exercised by
scripts/build_lead_review_demo.py and scripts/lead_review_workflow_check.py.
"""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from cavemap.leads.dem import DemGrid
from cavemap.leads.geo import BBox
from cavemap.leads.store import LeadStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_server_module():
    path = REPO_ROOT / "apps" / "lead_review" / "server.py"
    spec = importlib.util.spec_from_file_location("lead_review_server", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["lead_review_server"] = module
    spec.loader.exec_module(module)
    return module


server = _load_server_module()

BOUNDARY = [
    [-98.3140, 30.1962],
    [-98.2868, 30.1958],
    [-98.2862, 30.2140],
    [-98.3138, 30.2150],
]


def _synthetic_grid(bbox: BBox, **_kwargs) -> DemGrid:
    """A sloping surface with eighteen pits, spread across the property."""
    rows = cols = 260
    cell_m = 6.0
    yy, xx = np.mgrid[0:rows, 0:cols].astype(np.float64)
    elev = 400.0 + 0.01 * xx + 0.008 * yy
    placements = [(30 + 45 * (i % 5), 30 + 40 * (i // 5)) for i in range(18)]
    for index, (row, col) in enumerate(placements):
        radius = 4.0 + (index % 4)
        depth = 1.2 + 0.4 * (index % 5)
        distance = np.hypot(yy - row, xx - col)
        inside = distance <= radius
        elev[inside] -= depth * (1.0 - distance[inside] / radius)
    return DemGrid(elev=elev.astype(np.float32), bbox=bbox, cell_m=cell_m, source="synthetic test grid")


def _patch_fetch(monkeypatch, fetch):
    """Detection fetches through fetch_dem_tiled; stub both so tests stay offline."""
    monkeypatch.setattr(server, "fetch_dem", fetch)
    monkeypatch.setattr(
        server, "fetch_dem_tiled",
        lambda bbox, cell_m=3.0, tile_pixels=600, **kw: (fetch(bbox, cell_m=cell_m), []),
    )


@pytest.fixture()
def api(tmp_path, monkeypatch):
    _patch_fetch(monkeypatch, _synthetic_grid)
    return server.Api(LeadStore(tmp_path / "lead-review"))


def test_full_customer_workflow(api, tmp_path):
    """Boundary, detect, review ten, reject, prioritise, note, image, persist, export."""
    created = api.create_project({"name": "Ryan test parcel", "boundary": BOUNDARY})
    project_id = created["project"]["id"]
    assert created["project"]["area_m2"] > 1e6

    detected = api.detect(project_id, {"cell_m": 3.0, "min_depth_m": 0.6})
    candidates = detected["candidates"]
    assert detected["detection"]["candidates"] >= 12
    assert len(candidates) == detected["summary"]["total"]
    assert all(candidate["status"] == "unreviewed" for candidate in candidates)
    assert api.project(project_id)["project"]["has_dem"] is True

    # Review the first ten: four rejected, six prioritised.
    for index, candidate in enumerate(candidates[:10]):
        if index % 3 == 0:
            api.review(candidate["id"], {"status": "rejected"})
        else:
            api.review(candidate["id"], {"priority": 1 + (index % 5)})
    api.review(candidates[1]["id"], {"notes": "Bedrock rim, air moving. Check with landowner."})
    blob = base64.b64encode(b"\xff\xd8\xff\xe0 fake jpeg \xff\xd9").decode()
    api.upload_image(candidates[1]["id"], {"filename": "lead.jpg", "data_base64": blob})

    summary = api.project(project_id)["summary"]
    assert summary["rejected"] == 4
    assert summary["accepted"] == 6
    assert summary["with_notes"] == 1
    assert summary["with_images"] == 1

    # Restart: a fresh store and Api over the same directory must see it all.
    reopened = server.Api(LeadStore(tmp_path / "lead-review"))
    after = reopened.project(project_id)
    assert after["summary"] == summary
    noted = next(row for row in after["candidates"] if row["id"] == candidates[1]["id"])
    assert noted["notes"].startswith("Bedrock rim")
    assert noted["priority"] in range(1, 6)
    assert (reopened.store.uploads / noted["image_path"]).exists()

    # Ranked accepted leads, then GPX for Gaia.
    accepted = [row for row in after["candidates"] if row["status"] == "accepted"]
    assert len(accepted) == 6
    gpx = reopened.export_gpx(project_id, "accepted")
    assert gpx.count("<wpt ") == 6
    assert "Bedrock rim" in gpx
    assert "not a confirmed cave" in gpx
    priorities = [row["priority"] for row in reopened.store.list_candidates(project_id, "accepted", "priority")]
    assert priorities == sorted(priorities)

    geojson = reopened.export_geojson(project_id, "accepted")
    assert geojson.count('"Point"') == 6


def test_detect_falls_back_to_the_cached_dem_when_3dep_is_down(api, monkeypatch):
    created = api.create_project({"name": "Fallback parcel", "boundary": BOUNDARY})
    project_id = created["project"]["id"]
    first = api.detect(project_id, {})
    assert first["detection"]["candidates"] > 0

    def _down(*_args, **_kwargs):
        raise server.DemUnavailable("connection refused")

    _patch_fetch(monkeypatch, _down)
    again = api.detect(project_id, {})
    assert again["detection"]["candidates"] == first["detection"]["candidates"]
    assert any("unavailable" in notice for notice in again["detection"]["notices"])


def test_detect_reports_an_error_when_3dep_is_down_and_nothing_is_cached(api, monkeypatch):
    created = api.create_project({"name": "No cache parcel", "boundary": BOUNDARY})

    def _down(*_args, **_kwargs):
        raise server.DemUnavailable("connection refused")

    _patch_fetch(monkeypatch, _down)
    with pytest.raises(server.DemUnavailable):
        api.detect(created["project"]["id"], {})


def test_rerun_keeps_reviews_and_hillshade_is_served(api):
    created = api.create_project({"name": "Rerun parcel", "boundary": BOUNDARY})
    project_id = created["project"]["id"]
    detected = api.detect(project_id, {})
    target = detected["candidates"][0]
    api.review(target["id"], {"priority": 2, "notes": "revisit"})

    again = api.detect(project_id, {"use_cached_dem": True})
    carried = next(
        row for row in again["candidates"]
        if abs(row["lon"] - target["lon"]) < 1e-6 and abs(row["lat"] - target["lat"]) < 1e-6
    )
    assert carried["priority"] == 2 and carried["notes"] == "revisit"

    png = api.hillshade(project_id)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_boundary_needs_three_points(api):
    with pytest.raises(ValueError):
        api.create_project({"name": "bad", "boundary": [[-98.3, 30.2], [-98.29, 30.2]]})


def test_demo_project_loads_from_bundled_sample_data(api):
    if not server.DEMO_DEM.exists():
        pytest.skip("demo dataset not built")
    demo = api.ensure_demo()
    assert demo["project"]["is_demo"] is True
    assert "DEMO" in demo["project"]["name"]
    assert demo["summary"]["total"] >= 10
    # Asking again reuses the same demo project rather than piling up copies.
    assert api.ensure_demo()["project"]["id"] == demo["project"]["id"]


def test_opening_a_project_learns_from_reviews_without_extra_input(api):
    import json

    project_id = api.create_project({"name": "Ranch", "boundary": BOUNDARY})["project"]["id"]
    candidates = api.detect(project_id, {"cell_m": 3.0, "min_depth_m": 0.6})["candidates"]
    for index, candidate in enumerate(candidates[:6]):
        api.review(candidate["id"], {"status": "rejected" if index % 2 else "accepted"})
    api.store.record_field_result(candidates[0]["id"], "water")

    opened = api.project(project_id)
    ranking = opened["ranking"]
    assert ranking["decisions"] == 6 and ranking["tuned"] is False  # below the threshold: shipped model as is
    detector = [c for c in opened["candidates"] if c["origin"] == "detector"]
    assert sorted(c["model_rank"] for c in detector) == list(range(len(detector)))

    logs = list((api.store.root / "training").glob("decisions-*.jsonl"))
    assert len(logs) == 1
    records = [json.loads(line) for line in logs[0].read_text().splitlines()]
    assert len(records) == 6 and records[0]["source"] in {"field", "review"}
    assert not any(k in r for r in records for k in ("lon", "lat", "notes", "name"))
    assert any(r["field_result"] == "water" and r["label"] == 0 for r in records)

    # Each lead can say why the model scored it as it did.
    why = api.why(detector[0]["id"])
    assert set(why) == {"for", "against"}
    assert all({"text", "effect", "group"} <= set(r) for r in why["for"] + why["against"])
