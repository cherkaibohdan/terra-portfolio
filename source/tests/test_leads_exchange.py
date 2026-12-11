"""GPX and GeoJSON exchange with Gaia GPS."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from cavemap.leads import exchange

GPX_NS = {"gpx": "http://www.topografix.com/GPX/1/1"}

ROWS = [
    {
        "id": 11,
        "local_id": 7,
        "lon": -98.301234,
        "lat": 30.204567,
        "depth_m": 3.42,
        "area_m2": 812.0,
        "width_m": 32.1,
        "score": 68.4,
        "status": "accepted",
        "priority": 1,
        "notes": "Bedrock rim, goes down & sideways. Ask owner first.",
        "image_path": "cand11-1.jpg",
        "floor_elev_m": 389.2,
    },
    {
        "id": 12,
        "local_id": 9,
        "lon": -98.29,
        "lat": 30.21,
        "depth_m": 1.1,
        "area_m2": 90.0,
        "width_m": 10.7,
        "score": 55.0,
        "status": "accepted",
        "priority": 4,
        "notes": "",
        "image_path": None,
        "floor_elev_m": 0,
    },
]


def test_gpx_export_carries_coordinates_priority_and_notes():
    text = exchange.candidates_to_gpx(ROWS, "Ryan ranch")
    root = ET.fromstring(text)
    waypoints = root.findall("gpx:wpt", GPX_NS)
    assert len(waypoints) == 2

    first = waypoints[0]
    assert abs(float(first.attrib["lat"]) - 30.204567) < 1e-7
    assert abs(float(first.attrib["lon"]) + 98.301234) < 1e-7
    name = first.find("gpx:name", GPX_NS).text
    assert name.startswith("P1 ")
    assert "Lead 007" in name
    description = first.find("gpx:desc", GPX_NS).text
    assert "Bedrock rim" in description
    assert "not a confirmed cave" in description
    assert "3.42 m" in description
    assert "not a cave probability" in description
    assert first.find("gpx:sym", GPX_NS).text
    assert first.find("gpx:ele", GPX_NS).text.startswith("389")


def test_gpx_round_trip_keeps_priority_and_position():
    text = exchange.candidates_to_gpx(ROWS, "Ryan ranch")
    points = exchange.gpx_to_points(text)
    assert len(points) == 2
    assert points[0]["priority"] == 1
    assert points[1]["priority"] == 4
    assert abs(points[0]["lat"] - 30.204567) < 1e-7
    assert points[0]["status"] == "accepted"
    assert abs(points[0]["score"] - 68.4) < 0.05


def test_gaia_style_waypoint_file_imports_as_points():
    gaia = """<?xml version="1.0"?>
    <gpx version="1.1" creator="Gaia GPS" xmlns="http://www.topografix.com/GPX/1/1">
      <wpt lat="30.2100" lon="-98.3000"><name>Sink 1</name><desc>looked promising</desc></wpt>
      <wpt lat="30.2110" lon="-98.3010"><name>Sink 2</name></wpt>
    </gpx>"""
    kind, points = exchange.detect_and_import(gaia)
    assert kind == "points"
    assert [p["name"] for p in points] == ["Sink 1", "Sink 2"]
    assert points[0]["notes"] == "looked promising"


def test_geojson_polygon_imports_as_a_boundary():
    geojson = """{"type":"FeatureCollection","features":[{"type":"Feature","properties":{},
      "geometry":{"type":"Polygon","coordinates":[[[-98.31,30.19],[-98.28,30.19],
      [-98.28,30.22],[-98.31,30.22],[-98.31,30.19]]]}}]}"""
    kind, boundary = exchange.detect_and_import(geojson)
    assert kind == "polygon"
    assert len(boundary) == 4  # the closing vertex is dropped
    assert boundary[0] == (-98.31, 30.19)


def test_gpx_track_imports_as_a_boundary():
    track = """<?xml version="1.0"?>
    <gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>
      <trkpt lat="30.19" lon="-98.31"/><trkpt lat="30.19" lon="-98.28"/>
      <trkpt lat="30.22" lon="-98.28"/><trkpt lat="30.22" lon="-98.31"/>
    </trkseg></trk></gpx>"""
    boundary = exchange.gpx_to_polygon(track)
    assert len(boundary) == 4


def test_geojson_export_labels_the_score_as_a_ranking():
    payload = exchange.candidates_to_geojson(ROWS, "Ryan ranch")
    assert "not a cave probability" in payload
    assert '"priority": 1' in payload
    points = exchange.geojson_to_points(payload)
    assert len(points) == 2
    assert points[0]["priority"] == 1
