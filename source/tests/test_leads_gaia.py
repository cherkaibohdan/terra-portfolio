"""Gaia KML/KMZ import keeps pin colour and ratings; detector water flag; known-cave check."""

from __future__ import annotations

import io
import zipfile

import numpy as np

from cavemap.leads.dem import DemGrid
from cavemap.leads.depressions import DetectionParams, detect_depressions
from cavemap.leads.exchange import detect_and_import
from cavemap.leads.gaia import classify_color, kml_to_records, kmz_to_kml, parse_rating
from cavemap.leads.geo import BBox
from cavemap.leads.known import known_cave_check

KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document>
<Style id="purple-pin"><IconStyle><color>ffad448e</color></IconStyle></Style>
<Style id="s2"><IconStyle><Icon><href>https://example/pin-red.png</href></Icon></IconStyle></Style>
<StyleMap id="m2"><Pair><key>normal</key><styleUrl>#s2</styleUrl></Pair></StyleMap>
<Folder><name>9MTC</name>
<Placemark><name>Bat Hole</name><styleUrl>#purple-pin</styleUrl>
  <Point><coordinates>-98.30,30.20,0</coordinates></Point></Placemark>
<Placemark><name>Sink by tank 3/5</name><styleUrl>#m2</styleUrl>
  <description>&lt;b&gt;check after rain&lt;/b&gt;</description>
  <Point><coordinates>-98.31,30.21,0</coordinates></Point></Placemark>
<Placemark><name>Truck parking</name><Style><IconStyle><color>ff44aa22</color></IconStyle></Style>
  <Point><coordinates>-98.32,30.22,0</coordinates></Point></Placemark>
<Placemark><name>Road in</name><LineString><coordinates>-98.3,30.2 -98.31,30.21</coordinates></LineString></Placemark>
<Placemark><name>Ranch</name><Polygon><outerBoundaryIs><LinearRing><coordinates>
 -98.4,30.1 -98.2,30.1 -98.2,30.3 -98.4,30.3 -98.4,30.1</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>
</Folder></Document></kml>"""


def test_kml_colours_ratings_and_filtering():
    records = kml_to_records(KML)
    by_name = {p["name"]: p for p in records["points"]}
    assert by_name["Bat Hole"]["known_kind"] == "confirmed_cave"
    assert by_name["Sink by tank 3/5"]["known_kind"] == "possible_cave"
    assert by_name["Sink by tank 3/5"]["rating_value"] == 0.6
    assert by_name["Sink by tank 3/5"]["notes"] == "check after rain"
    assert by_name["Truck parking"]["known_kind"] == "other"
    assert records["tracks"] == 1 and len(records["polygons"]) == 1

    kind, points = detect_and_import(KML)
    assert kind == "points"
    assert {p["name"] for p in points} == {"Bat Hole", "Sink by tank 3/5"}
    possible = next(p for p in points if p["name"].startswith("Sink"))
    assert possible["priority"] == 2 and possible["status"] == "accepted"


def test_kmz_unzips_doc_kml():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("files/icon.png", b"x")
        archive.writestr("doc.kml", KML)
    assert "<kml" in kmz_to_kml(buffer.getvalue())


def test_colour_and_rating_helpers():
    assert classify_color("#8e44ad") == "confirmed_cave"
    assert classify_color("#e03131") == "possible_cave"
    assert classify_color("#2f9e44") == "other"
    assert classify_color(None) == "other"
    assert parse_rating("lead 7 / 10 north") == ("7/10", 0.7)
    assert parse_rating("Cave 12") == (None, None)
    assert parse_rating("bad 6/5") == (None, None)


def _grid_with_pond_and_pit():
    rows = cols = 160
    cell = 2.0
    yy, xx = np.mgrid[0:rows, 0:cols].astype(float)
    elev = 300.0 + 0.02 * xx
    pit = np.hypot(yy - 50, xx - 50)
    elev[pit <= 8] -= 3.0 * (1 - pit[pit <= 8] / 8)
    pond = np.hypot(yy - 110, xx - 110)
    bowl = pond <= 10
    elev[bowl] -= 2.5 * (1 - pond[bowl] / 10)
    flat = pond <= 6  # hydro-flattened water surface
    elev[flat] = elev[bowl].min() + 0.0
    elev[flat] = float(elev[flat].max())
    return DemGrid(elev=elev.astype(np.float32),
                   bbox=BBox(-98.3, 30.2, -98.3 + cols * cell / 96_000, 30.2 + rows * cell / 110_574),
                   cell_m=cell)


def test_hydro_flattened_floor_is_flagged_as_water():
    grid = _grid_with_pond_and_pit()
    found = detect_depressions(grid, None, DetectionParams(min_depth_m=0.5))
    assert len(found) == 2
    water = [c for c in found if c.likely_water]
    dry = [c for c in found if not c.likely_water]
    assert len(water) == 1 and len(dry) == 1
    assert water[0].flat_floor_m2 > 50
    row, col = grid.rowcol_of(dry[0].lon, dry[0].lat)
    assert abs(row - 50) <= 2 and abs(col - 50) <= 2


def test_known_cave_check_reports_recall_and_rank():
    candidates = [
        {"id": 1, "local_id": 1, "origin": "detector", "lon": -98.3, "lat": 30.2, "score": 80},
        {"id": 2, "local_id": 2, "origin": "detector", "lon": -98.31, "lat": 30.21, "score": 60},
        {"id": 3, "local_id": 3, "origin": "import", "known_kind": "confirmed_cave",
         "lon": -98.31002, "lat": 30.21001, "source_name": "Bat Hole"},
        {"id": 4, "local_id": 4, "origin": "import", "known_kind": "confirmed_cave",
         "lon": -98.35, "lat": 30.25, "source_name": "Far Cave"},
    ]
    result = known_cave_check(candidates, radius_m=40)
    assert result["known_caves"] == 2 and result["found"] == 1 and result["recall"] == 0.5
    hit = next(r for r in result["rows"] if r["name"] == "Bat Hole")
    assert hit["rank"] == 2 and hit["distance_m"] < 5
