"""Gaia GPS KML/KMZ import that keeps what the explorer encoded in their pins.

Ryan's convention (handoff section 7): purple pins are confirmed caves, red
pins are possible caves, and a fraction in the name ("3/5") is his own rating.
GPX exports flatten Gaia's styling, so KML/KMZ is the format that keeps colour.
Colour is read from wherever the file carries it -- IconStyle colour (KML's
aabbggrr), a style id or icon file name containing a colour word, or an
ExtendedData field -- and classified by hue, so it works whichever way the
exporting app wrote it.
"""

from __future__ import annotations

import colorsys
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from .geo import close_ring

COLOR_WORDS = {
    "purple": "#8e44ad", "violet": "#8e44ad", "magenta": "#c0399b", "pink": "#e84393",
    "red": "#e03131", "orange": "#f08c00", "yellow": "#f2c94c", "green": "#2f9e44",
    "blue": "#1971c2", "cyan": "#15aabf", "teal": "#0b7285", "brown": "#8d6e63",
    "black": "#222222", "white": "#ffffff", "gray": "#868e96", "grey": "#868e96",
}
_FRACTION = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node, name: str):
    for child in node:
        if _local(child.tag) == name:
            return child
    return None


def _text(node, name: str) -> str:
    child = _child(node, name)
    return (child.text or "").strip() if child is not None and child.text else ""


def kml_color_to_hex(value: str) -> Optional[str]:
    """KML colours are aabbggrr; return #rrggbb."""
    value = value.strip().lstrip("#")
    if len(value) == 8:
        return f"#{value[6:8]}{value[4:6]}{value[2:4]}".lower()
    if len(value) == 6:
        return f"#{value[4:6]}{value[2:4]}{value[0:2]}".lower()
    return None


def color_from_words(text: str) -> Optional[str]:
    lowered = text.lower()
    for word, hex_value in COLOR_WORDS.items():
        if re.search(rf"(^|[^a-z]){word}([^a-z]|$)", lowered):
            return hex_value
    hex_match = re.search(r"#?([0-9a-f]{6})(?![0-9a-f])", lowered)
    if hex_match and ("color" in lowered or "colour" in lowered or lowered.startswith("#")):
        return f"#{hex_match.group(1)}"
    return None


def classify_color(hex_value: Optional[str]) -> str:
    """Purple/violet/magenta -> confirmed cave; red -> possible cave; else other."""
    if not hex_value:
        return "other"
    value = hex_value.lstrip("#")
    try:
        r, g, b = (int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return "other"
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    degrees = hue * 360.0
    if sat < 0.25 or light < 0.12 or light > 0.92:
        return "other"
    if 255.0 <= degrees <= 330.0:
        return "confirmed_cave"
    if degrees >= 345.0 or degrees <= 15.0:
        return "possible_cave"
    return "other"


def parse_rating(name: str) -> Tuple[Optional[str], Optional[float]]:
    """Find a rating like '3/5' or '7/10' in a pin name."""
    match = _FRACTION.search(name or "")
    if not match:
        return None, None
    top, bottom = float(match.group(1)), float(match.group(2))
    if bottom <= 0 or top < 0 or top > bottom:
        return None, None
    return match.group(0).replace(" ", ""), round(top / bottom, 3)


def rating_to_priority(value: Optional[float]) -> Optional[int]:
    if value is None:
        return None
    if value >= 0.8:
        return 1
    if value >= 0.6:
        return 2
    if value >= 0.4:
        return 3
    if value >= 0.2:
        return 4
    return 5


def kmz_to_kml(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".kml")]
        if not names:
            raise ValueError("KMZ contains no .kml document")
        names.sort(key=lambda n: (n.lower() != "doc.kml", len(n)))
        return archive.read(names[0]).decode("utf-8", "replace")


def _styles(root) -> Dict[str, str]:
    """Map style ids (and StyleMap ids) to a hex colour."""
    colors: Dict[str, str] = {}
    for style in root.iter():
        if _local(style.tag) != "Style":
            continue
        style_id = style.attrib.get("id", "")
        color = None
        icon_style = _child(style, "IconStyle")
        if icon_style is not None:
            raw = _text(icon_style, "color")
            if raw:
                color = kml_color_to_hex(raw)
            icon = _child(icon_style, "Icon")
            if color is None and icon is not None:
                color = color_from_words(_text(icon, "href"))
        if color is None and style_id:
            color = color_from_words(style_id)
        if style_id and color:
            colors[style_id] = color
    for style_map in root.iter():
        if _local(style_map.tag) != "StyleMap":
            continue
        map_id = style_map.attrib.get("id", "")
        for pair in style_map:
            if _local(pair.tag) == "Pair" and _text(pair, "key") == "normal":
                url = _text(pair, "styleUrl").lstrip("#")
                if url in colors and map_id:
                    colors[map_id] = colors[url]
        if map_id and map_id not in colors:
            word = color_from_words(map_id)
            if word:
                colors[map_id] = word
    return colors


def _placemark_color(placemark, styles: Dict[str, str]) -> Optional[str]:
    inline = _child(placemark, "Style")
    if inline is not None:
        icon_style = _child(inline, "IconStyle")
        if icon_style is not None and _text(icon_style, "color"):
            return kml_color_to_hex(_text(icon_style, "color"))
    url = _text(placemark, "styleUrl").lstrip("#")
    if url:
        if url in styles:
            return styles[url]
        word = color_from_words(url)
        if word:
            return word
    extended = _child(placemark, "ExtendedData")
    if extended is not None:
        for data in extended.iter():
            key = (data.attrib.get("name") or "").lower()
            if key in ("color", "colour", "marker-color", "marker_color", "icon-color", "icon"):
                value = _text(data, "value") or (data.text or "").strip()
                if value.startswith("#") and len(value) == 7:
                    return value.lower()
                word = color_from_words(value)
                if word:
                    return word
    return None


def kml_to_records(text: str) -> Dict[str, List]:
    """Return {'points': [...], 'polygons': [[(lon, lat), ...], ...], 'tracks': n}."""
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError as exc:
        raise ValueError(f"not a readable KML file: {exc}") from exc
    styles = _styles(root)
    points: List[Dict] = []
    polygons: List[List[Tuple[float, float]]] = []
    tracks = 0
    for placemark in root.iter():
        if _local(placemark.tag) != "Placemark":
            continue
        name = _text(placemark, "name")
        description = re.sub(r"<[^>]+>", " ", _text(placemark, "description"))
        description = re.sub(r"\s+", " ", description).strip()
        for geometry in placemark.iter():
            kind = _local(geometry.tag)
            if kind == "Point":
                coords = _text(geometry, "coordinates")
                if not coords:
                    continue
                try:
                    parts = [float(v) for v in coords.split(",")[:2]]
                except ValueError:
                    continue
                color = _placemark_color(placemark, styles)
                rating, rating_value = parse_rating(name)
                known = classify_color(color)
                points.append(
                    {
                        "lon": parts[0],
                        "lat": parts[1],
                        "name": name,
                        "notes": description,
                        "color": color,
                        "known_kind": known,
                        "rating": rating,
                        "rating_value": rating_value,
                    }
                )
            elif kind == "Polygon":
                outer = None
                for ring in geometry.iter():
                    if _local(ring.tag) == "outerBoundaryIs":
                        outer = ring
                        break
                target = outer if outer is not None else geometry
                for coords_node in target.iter():
                    if _local(coords_node.tag) == "coordinates" and coords_node.text:
                        ring_pts = []
                        for chunk in coords_node.text.split():
                            try:
                                lon, lat = (float(v) for v in chunk.split(",")[:2])
                            except ValueError:
                                continue
                            ring_pts.append((lon, lat))
                        if len(ring_pts) >= 3:
                            polygons.append(close_ring(ring_pts))
                        break
            elif kind in ("LineString", "Track", "MultiTrack"):
                tracks += 1
    return {"points": points, "polygons": polygons, "tracks": tracks}


def import_points(records: Dict[str, List], include_other: bool = False) -> List[Dict]:
    """Turn KML points into lead-review records, dropping unrelated waypoints."""
    out = []
    for point in records["points"]:
        known = point["known_kind"]
        if known == "other" and not include_other:
            continue
        record = dict(point)
        if known == "confirmed_cave":
            record["status"] = "accepted"
            record["priority"] = 1
        elif known == "possible_cave":
            record["status"] = "accepted"
            record["priority"] = rating_to_priority(point.get("rating_value")) or 3
        else:
            record["status"] = "unreviewed"
        out.append(record)
    return out
