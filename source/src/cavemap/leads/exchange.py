"""GPX and GeoJSON exchange, so leads move between Terra and Gaia GPS.

Export writes GPX 1.1 waypoints. Gaia GPS shows `name` and `desc` on a waypoint
and honours `sym`, so the human priority goes in the name prefix (visible in a
long pin list) and the full detail, including notes, goes in `desc`. The same
values are also written as a `terra:` extension block, which Gaia ignores but
which lets us read our own export back without losing anything.

Import accepts a GPX file of waypoints (what Ryan will send from Gaia) or a
GeoJSON file of points or a polygon boundary.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from .geo import Point, close_ring

GPX_NS = "http://www.topografix.com/GPX/1/1"
TERRA_NS = "https://terra.example/lead-review/1"

# Gaia renders these built-in symbol names.
PRIORITY_SYMBOLS = {
    1: "Summit",
    2: "Flag, Red",
    3: "Flag, Blue",
    4: "Circle, Blue",
    5: "Circle, Blue",
}


def _fmt(value, digits: int = 1, suffix: str = "") -> str:
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except (TypeError, ValueError):
        return str(value)


def candidate_label(row: Dict, project_name: str = "") -> str:
    priority = row.get("priority")
    prefix = f"P{int(priority)}" if priority else "P-"
    return f"{prefix} Lead {int(row.get('local_id') or row.get('id') or 0):03d}"


def candidate_description(row: Dict, project_name: str = "") -> str:
    lines = [
        f"Terra lead review candidate - unverified terrain depression, not a confirmed cave.",
        f"Property: {project_name}" if project_name else None,
        f"Human priority: {int(row['priority']) if row.get('priority') else 'unset'}"
        f"  |  status: {row.get('status', 'unreviewed')}",
        f"Algorithm score: {_fmt(row.get('score'), 1)} / 100 (ranking only, not a cave probability)",
        f"Depression depth: {_fmt(row.get('depth_m'), 2, ' m')}"
        f"  |  area: {_fmt(row.get('area_m2'), 0, ' m2')}"
        f"  |  width: {_fmt(row.get('width_m'), 1, ' m')}",
    ]
    notes = (row.get("notes") or "").strip()
    if notes:
        lines.append(f"Notes: {notes}")
    if row.get("image_path"):
        lines.append(f"Photo on file: {row['image_path']}")
    return "\n".join(line for line in lines if line)


def candidates_to_gpx(
    rows: Sequence[Dict],
    project_name: str = "",
    creator: str = "Terra LiDAR Lead Review (prototype)",
    *,
    description: str = ("Candidate terrain depressions for field checking. Leads for human "
                        "review, not verified cave entrances."),
) -> str:
    """GPX 1.1 waypoint file for Gaia GPS."""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out: List[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<gpx version="1.1" creator="{escape(creator)}" xmlns="{GPX_NS}"'
        f' xmlns:terra="{TERRA_NS}">',
        "  <metadata>",
        f"    <name>{escape(project_name or 'Terra leads')}</name>",
        f"    <desc>{escape(description)}</desc>",
        f"    <time>{stamp}</time>",
        "  </metadata>",
    ]
    for row in rows:
        priority = row.get("priority")
        symbol = PRIORITY_SYMBOLS.get(int(priority), "Circle, Blue") if priority else "Circle, Blue"
        out.append(f'  <wpt lat="{float(row["lat"]):.7f}" lon="{float(row["lon"]):.7f}">')
        if row.get("floor_elev_m"):
            out.append(f"    <ele>{float(row['floor_elev_m']):.2f}</ele>")
        out.append(f"    <name>{escape(candidate_label(row, project_name))}</name>")
        out.append(f"    <desc>{escape(candidate_description(row, project_name))}</desc>")
        out.append(f"    <sym>{escape(symbol)}</sym>")
        out.append("    <type>Terra lead</type>")
        out.append("    <extensions>")
        out.append(f"      <terra:candidate_id>{int(row.get('id') or 0)}</terra:candidate_id>")
        out.append(f"      <terra:local_id>{int(row.get('local_id') or 0)}</terra:local_id>")
        out.append(f"      <terra:priority>{int(priority) if priority else ''}</terra:priority>")
        out.append(f"      <terra:status>{escape(str(row.get('status', '')))}</terra:status>")
        out.append(f"      <terra:algorithm_score>{_fmt(row.get('score'), 1)}</terra:algorithm_score>")
        out.append(f"      <terra:depth_m>{_fmt(row.get('depth_m'), 2)}</terra:depth_m>")
        out.append(f"      <terra:area_m2>{_fmt(row.get('area_m2'), 1)}</terra:area_m2>")
        out.append(f"      <terra:notes>{escape((row.get('notes') or '').strip())}</terra:notes>")
        out.append("    </extensions>")
        out.append("  </wpt>")
    out.append("</gpx>")
    return "\n".join(out) + "\n"


def gpx_to_points(text: str) -> List[Dict]:
    """Read waypoints out of a GPX file (Gaia exports, or our own)."""
    root = ET.fromstring(text)
    points: List[Dict] = []
    for wpt in root.iter():
        if not wpt.tag.endswith("wpt"):
            continue
        try:
            lat = float(wpt.attrib["lat"])
            lon = float(wpt.attrib["lon"])
        except (KeyError, ValueError):
            continue
        record: Dict[str, object] = {"lon": lon, "lat": lat}
        for child in wpt:
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "name" and child.text:
                record["name"] = child.text.strip()
                from .gaia import parse_rating

                rating, value = parse_rating(record["name"])
                if rating:
                    record["rating"], record["rating_value"] = rating, value
            elif tag == "desc" and child.text:
                record["notes"] = child.text.strip()
            elif tag == "extensions":
                for extension in child.iter():
                    ext_tag = extension.tag.rsplit("}", 1)[-1]
                    value = (extension.text or "").strip()
                    if not value:
                        continue
                    if ext_tag == "priority" and value.isdigit():
                        record["priority"] = int(value)
                    elif ext_tag == "status":
                        record["status"] = value
                    elif ext_tag == "algorithm_score":
                        try:
                            record["score"] = float(value)
                        except ValueError:
                            pass
                    elif ext_tag == "depth_m":
                        try:
                            record["depth_m"] = float(value)
                        except ValueError:
                            pass
        points.append(record)
    return points


def candidates_to_geojson(rows: Sequence[Dict], project_name: str = "") -> str:
    features = []
    for row in rows:
        properties = {
            key: row.get(key)
            for key in (
                "id",
                "local_id",
                "status",
                "priority",
                "score",
                "depth_m",
                "mean_depth_m",
                "area_m2",
                "width_m",
                "notes",
                "image_path",
                "origin",
                "reviewed_at",
            )
        }
        properties["label"] = candidate_label(row, project_name)
        properties["disclaimer"] = (
            "Unverified terrain depression. Algorithm score is a ranking, not a cave probability."
        )
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
                "properties": properties,
            }
        )
    return json.dumps(
        {"type": "FeatureCollection", "name": project_name or "Terra leads", "features": features},
        indent=2,
    )


def _iter_geometries(node):
    if not isinstance(node, dict):
        return
    kind = node.get("type")
    if kind == "FeatureCollection":
        for feature in node.get("features", []):
            yield from _iter_geometries(feature)
    elif kind == "Feature":
        geometry = node.get("geometry")
        if geometry:
            yield geometry, node.get("properties") or {}
    elif kind:
        yield node, {}


def geojson_to_polygon(text: str) -> List[Point]:
    """First polygon ring found in a GeoJSON file, as a boundary."""
    data = json.loads(text)
    for geometry, _ in _iter_geometries(data):
        kind = geometry.get("type")
        if kind == "Polygon" and geometry.get("coordinates"):
            return close_ring([(float(x), float(y)) for x, y, *_ in geometry["coordinates"][0]])
        if kind == "MultiPolygon" and geometry.get("coordinates"):
            return close_ring(
                [(float(x), float(y)) for x, y, *_ in geometry["coordinates"][0][0]]
            )
    raise ValueError("no polygon found in GeoJSON")


def geojson_to_points(text: str) -> List[Dict]:
    data = json.loads(text)
    points: List[Dict] = []
    for geometry, properties in _iter_geometries(data):
        if geometry.get("type") != "Point":
            continue
        x, y, *_ = geometry["coordinates"]
        record: Dict[str, object] = {"lon": float(x), "lat": float(y)}
        if properties.get("name"):
            record["name"] = str(properties["name"])
        if properties.get("notes"):
            record["notes"] = str(properties["notes"])
        priority = properties.get("priority")
        if isinstance(priority, (int, float)) and 1 <= int(priority) <= 5:
            record["priority"] = int(priority)
        points.append(record)
    return points


def gpx_to_polygon(text: str) -> List[Point]:
    """Boundary from a GPX track or route, for a fence line walked with a GPS."""
    root = ET.fromstring(text)
    for container in ("trkseg", "rte"):
        pts: List[Point] = []
        for element in root.iter():
            if element.tag.endswith(container):
                for child in element.iter():
                    if child.tag.endswith("trkpt") or child.tag.endswith("rtept"):
                        try:
                            pts.append((float(child.attrib["lon"]), float(child.attrib["lat"])))
                        except (KeyError, ValueError):
                            continue
                if len(pts) >= 3:
                    return close_ring(pts)
    raise ValueError("no track or route with three or more points found in GPX")


def detect_and_import(text: str) -> Tuple[str, object]:
    """Classify an uploaded file and parse it. Returns (kind, payload).

    kind is one of 'polygon' or 'points'.
    """
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            return "polygon", geojson_to_polygon(text)
        except ValueError:
            return "points", geojson_to_points(text)
    if "<kml" in stripped[:4000]:
        from .gaia import import_points, kml_to_records

        records = kml_to_records(text)
        points = import_points(records)
        if points:
            return "points", points
        if records["polygons"]:
            return "polygon", records["polygons"][0]
        raise ValueError(
            "KML has no purple/red cave pins and no boundary polygon; "
            f"{len(records['points'])} other pins and {records['tracks']} tracks were skipped"
        )
    if "<gpx" in stripped[:2000]:
        points = gpx_to_points(text)
        if points:
            return "points", points
        return "polygon", gpx_to_polygon(text)
    raise ValueError("unrecognised file: expected KML/KMZ, GPX or GeoJSON")
