"""Terra API end to end, without HTTP: demo, flags, promote, caves, trips, surveys, sharing."""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "apps" / "lead_review"
sys.path.insert(0, str(APP))

import server  # noqa: E402
from terra_api import TerraApi  # noqa: E402

from cavemap.leads.store import LeadStore  # noqa: E402
from cavemap.terra.store import TerraStore  # noqa: E402


@pytest.fixture()
def api(tmp_path):
    store = LeadStore(tmp_path)
    return TerraApi(server.Api(store), TerraStore(tmp_path))


def call(api, method, path, payload=None, query=None):
    response = api.route(method, path.strip("/").split("/"), query or {}, payload or {})
    assert response is not None, f"unrouted {method} {path}"
    return response.body


def test_demo_gets_offline_context_and_bulk_filters(api):
    demo = call(api, "GET", "/api/demo")
    pid = demo["project"]["id"]
    flagged = [c for c in demo["candidates"] if c.get("road_m") is not None and c["road_m"] <= 50]
    assert demo["candidates"] and all(c.get("water_mapped") is not None for c in demo["candidates"])
    assert flagged, "demo area has roads next to several depressions"
    result = call(api, "POST", f"/api/projects/{pid}/bulk-reject", {"filter": "road"})
    assert result["bulk"]["rejected"] == len(flagged)
    assert result["summary"]["rejected"] == len(flagged)
    ctx = call(api, "GET", f"/api/projects/{pid}/context")
    assert ctx["roads"]


def test_field_result_promote_and_cave_page(api):
    demo = call(api, "GET", "/api/demo")
    cand = demo["candidates"][0]
    call(api, "POST", f"/api/candidates/{cand['id']}/field", {"result": "cave", "notes": "Blowing air"})
    with pytest.raises(ValueError):
        call(api, "POST", f"/api/candidates/{cand['id']}/field", {"result": "unicorn"})
    promoted = call(api, "POST", f"/api/candidates/{cand['id']}/promote", {})
    assert promoted["created"] and promoted["site"]["kind"] == "cave"
    again = call(api, "POST", f"/api/candidates/{cand['id']}/promote", {})
    assert not again["created"] and again["site"]["id"] == promoted["site"]["id"]
    site = call(api, "GET", f"/api/sites/{promoted['site']['id']}")
    assert site["lead"]["id"] == cand["id"]
    assert "Blowing air" in site["description"]


SVX = "*data normal from to tape compass clino\n1 2 10 0 0\n2 3 10 90 -20\n3 1 14.2 225 15\n"


def test_survey_upload_fills_stats_and_geo(api):
    site = call(api, "POST", "/api/sites", {"name": "Loop Cave", "lon": -98.3, "lat": 30.2})
    sid = site["id"]
    data = base64.b64encode(SVX.encode()).decode()
    page = call(api, "POST", f"/api/sites/{sid}/surveys", {"filename": "loop.svx", "data_base64": data})
    assert page["length_m"] == pytest.approx(34.2)
    assert page["survey_state"] == "partial"
    geo = page["surveys"][0]["result"]["geo"]
    assert len(geo["lines"]) == 3
    with pytest.raises(ValueError):
        call(api, "POST", f"/api/sites/{sid}/surveys", {"filename": "x.svx", "text": "nonsense"})


def test_trip_alerts_dashboard_and_logbook(api):
    site = call(api, "POST", "/api/sites", {"name": "Deep Pit", "depth_m": 60})
    trip = call(api, "POST", "/api/trips", {"title": "Rig the 20", "site_id": site["id"],
                                            "planned_start": "2026-01-01T08:00",
                                            "callout_at": "2026-01-01T14:00"})
    call(api, "POST", f"/api/trips/{trip['id']}/state", {"state": "underground", "at": "2026-01-01T08:10"})
    dash = call(api, "GET", "/api/dashboard")
    assert [a["id"] for a in dash["alerts"]] == [trip["id"]]
    call(api, "POST", f"/api/trips/{trip['id']}/state", {"state": "out", "at": "2026-01-01T13:40"})
    call(api, "POST", f"/api/trips/{trip['id']}", {"surveyed_m": 40, "report": "Rigged."})
    book = call(api, "GET", "/api/logbook")
    assert book["trips"] == 1 and book["hours_underground"] == pytest.approx(5.5)


def test_share_pack_fuzzes_sensitive_and_round_trips(api, tmp_path):
    call(api, "POST", "/api/sites", {"name": "Show Cave", "lon": -98.3, "lat": 30.2, "access": "public"})
    call(api, "POST", "/api/sites", {"name": "Secret Hole", "lon": -98.31, "lat": 30.21,
                                     "access": "sensitive", "hazards": ["vertical"]})
    pack = json.loads(call(api, "GET", "/api/share/caves.geojson", query={"precision": ["0"]}))
    by_name = {f["properties"]["name"]: f for f in pack["features"]}
    assert by_name["Show Cave"]["geometry"]["coordinates"] == [-98.3, 30.2]
    secret = by_name["Secret Hole"]
    assert secret["properties"]["location_precision_m"] == 1000
    assert secret["geometry"]["coordinates"] != [-98.31, 30.21]
    gpx = call(api, "GET", "/api/share/caves.gpx", query={"precision": ["100"]})
    assert "<wpt" in gpx and "Secret Hole" in gpx

    other = TerraApi(server.Api(LeadStore(tmp_path / "friend")), TerraStore(tmp_path / "friend"))
    result = call(other, "POST", "/api/share/import", {"text": json.dumps(pack)})
    assert result == {"added": 2, "skipped": 0}
    again = call(other, "POST", "/api/share/import", {"text": json.dumps(pack)})
    assert again["added"] == 0
    names = [s["name"] for s in call(other, "GET", "/api/sites")["sites"]]
    assert sorted(names) == ["Secret Hole", "Show Cave"]


def test_kmz_import_into_project(api):
    import io
    import zipfile

    from test_leads_gaia import KML

    demo = call(api, "GET", "/api/demo")
    pid = demo["project"]["id"]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("doc.kml", KML)
    result = call(api, "POST", f"/api/projects/{pid}/import",
                  {"filename": "9MTC.kmz", "data_base64": base64.b64encode(buffer.getvalue()).decode()})
    assert result["imported"]["count"] == 2
    check = call(api, "GET", f"/api/projects/{pid}/known-check")
    assert check["known_caves"] == 1


def test_scan_upload_validates_and_records_job(api, tmp_path):
    import io

    site = call(api, "POST", "/api/sites", {"name": "Scan Cave"})
    api.run_scans = False
    with pytest.raises(ValueError):
        api.save_scan_upload(site["id"], "notes.txt", io.BytesIO(b"x"), 1)
    job = api.save_scan_upload(site["id"], "passage.glb", io.BytesIO(b"glTF" + b"0" * 60), 64)
    assert job["status"] == "queued" and job["bytes"] == 64
    page = call(api, "GET", f"/api/sites/{site['id']}")
    assert [j["id"] for j in page["scans"]] == [job["id"]]
    with pytest.raises(KeyError):
        call(api, "GET", f"/api/scans/{job['id']}/draft.svg")
    assert api.route("GET", f"api/scans/{job['id']}/../../etc".split("/"), {}, {}) is None
    with pytest.raises(KeyError):
        call(api, "GET", f"/api/scans/{job['id']}/sections.json")
    call(api, "POST", f"/api/scans/{job['id']}/delete", {})
    assert call(api, "GET", f"/api/sites/{site['id']}")["scans"] == []


def test_survey_centerline_exports(api):
    import xml.etree.ElementTree as ET

    site = call(api, "POST", "/api/sites", {"name": "Export Cave", "lon": -98.3, "lat": 30.2, "elevation_m": 400})
    page = call(api, "POST", f"/api/sites/{site['id']}/surveys", {"filename": "loop.svx", "text": SVX})
    sid = page["surveys"][0]["id"]
    kml = call(api, "GET", f"/api/surveys/{sid}/centerline.kml")
    root = ET.fromstring(kml)
    lines = [e for e in root.iter() if e.tag.endswith("LineString")]
    assert len(lines) == 3
    assert "absolute" in kml and ",400.00" in kml
    gpx = call(api, "GET", f"/api/surveys/{sid}/centerline.gpx")
    assert gpx.count("<trkseg>") == 3
    bare = call(api, "POST", "/api/sites", {"name": "No location"})
    page2 = call(api, "POST", f"/api/sites/{bare['id']}/surveys", {"filename": "loop.svx", "text": SVX})
    with pytest.raises(ValueError):
        call(api, "GET", f"/api/surveys/{page2['surveys'][0]['id']}/centerline.kml")


def test_survey_thumbnail(api):
    site = call(api, "POST", "/api/sites", {"name": "Thumb Cave"})
    with pytest.raises(KeyError):
        call(api, "GET", f"/api/sites/{site['id']}/thumb.svg")
    call(api, "POST", f"/api/sites/{site['id']}/surveys", {"filename": "loop.svx", "text": SVX})
    svg = call(api, "GET", f"/api/sites/{site['id']}/thumb.svg")
    assert svg.startswith("<svg") and svg.count("<line") == 3


def test_manual_lead_counts_as_detector_miss(api):
    demo = call(api, "GET", "/api/demo")
    pid = demo["project"]["id"]
    before = len(demo["candidates"])
    result = call(api, "POST", f"/api/projects/{pid}/manual", {"lon": -98.30, "lat": 30.21})
    assert len(result["candidates"]) == before + 1
    mine = [c for c in result["candidates"] if c["origin"] == "manual"]
    assert mine and mine[0]["status"] == "accepted" and mine[0]["water_mapped"] is not None
    assert call(api, "GET", f"/api/projects/{pid}/stats")["manual_leads"] == 1
    # A detector re-run keeps hand-placed leads.
    api.store.replace_candidates(pid, [])
    assert any(c["origin"] == "manual" for c in api.store.list_candidates(pid))
