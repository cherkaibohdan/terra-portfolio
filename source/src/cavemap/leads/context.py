"""Map context that explains most false leads: roads and mapped water.

Looking at aerial imagery of real detector output shows the usual culprits: a
road or railway embankment dams a drainage (bare-earth LiDAR has no culverts,
so the hollow behind it looks closed), and stock tanks and ponds. Both are
mapped by USGS The National Map, free and keyless, so each candidate gets a
distance to the nearest road and a mapped-water flag. These are hints shown to
the reviewer and filters they can apply, never automatic deletions.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .geo import BBox

TRANSPORT_URL = "https://carto.nationalmap.gov/arcgis/rest/services/transportation/MapServer"
HYDRO_URL = "https://hydro.nationalmap.gov/arcgis/rest/services/nhd/MapServer"
IMAGERY_URL = "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/export"

# Layer ids verified against .../MapServer?f=json on 2026-10-02.
ROAD_LAYERS = {
    29: "highway",
    30: "secondary",
    31: "connector",
    32: "local",
    33: "ramp",
    35: "4wd",
    38: "railroad",
}
WATERBODY_LAYER = 12  # NHD Waterbody - Large Scale (lakes, ponds, stock tanks)

ROAD_FLAG_M = 50.0
WATER_FLAG_M = 10.0


MAX_SPLIT_DEPTH = 3   # a failing or truncated query splits into quarters up to 64 pieces
RETRIES = 3
LAYER_BUDGET_S = 60.0  # total time one layer may take, retries and splits included


class _OutOfTime(RuntimeError):
    pass


def _query_all(url: str, bbox: BBox, timeout: float, depth: int = 0, sleep=None,
               deadline: float = None, clock=None) -> List[Dict]:
    """Every feature in ``bbox``: retries busy-server errors and splits the box when the service
    fails or truncates its answer (ArcGIS caps features per request and only flags it). The whole
    effort stops at ``deadline`` so a hung service cannot stall detection."""
    import time

    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    if deadline is None:
        deadline = clock() + LAYER_BUDGET_S
    last: Exception = RuntimeError("no attempt made")
    for attempt in range(RETRIES):
        left = deadline - clock()
        if left <= 1.0:
            raise _OutOfTime(f"gave up after {LAYER_BUDGET_S:.0f} s ({last})")
        try:
            features, truncated = _query(url, bbox, min(timeout, left), with_flag=True)
            if not truncated:
                return features
            last = RuntimeError("answer truncated by the service")
            break
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last = exc
            if attempt < RETRIES - 1:
                sleep(min(2.0 * (attempt + 1), max(0.0, deadline - clock())))
        except RuntimeError as exc:  # the service answered with an error message
            last = exc
            break
    if depth >= MAX_SPLIT_DEPTH:
        raise last
    mx, my = (bbox.west + bbox.east) / 2, (bbox.south + bbox.north) / 2
    out: List[Dict] = []
    seen = set()
    for w, s_, e, n in ((bbox.west, bbox.south, mx, my), (mx, bbox.south, bbox.east, my),
                        (bbox.west, my, mx, bbox.north), (mx, my, bbox.east, bbox.north)):
        for feature in _query_all(url, BBox(w, s_, e, n), timeout, depth + 1, sleep, deadline, clock):
            key = (feature.get("attributes") or {}).get("OBJECTID")
            if key is None or key not in seen:
                seen.add(key)
                out.append(feature)
    return out


def _query(url: str, bbox: BBox, timeout: float, with_flag: bool = False):
    geometry = json.dumps(
        {"xmin": bbox.west, "ymin": bbox.south, "xmax": bbox.east, "ymax": bbox.north,
         "spatialReference": {"wkid": 4326}}
    )
    params = urllib.parse.urlencode(
        {
            "geometry": geometry,
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "outSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "returnGeometry": "true",
            "outFields": "OBJECTID",
            "f": "json",
        }
    )
    request = urllib.request.Request(
        f"{url}/query?{params}", headers={"User-Agent": "terra-lead-review/0.2"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if "error" in payload:
        raise RuntimeError(str(payload["error"]))
    features = payload.get("features", [])
    return (features, bool(payload.get("exceededTransferLimit"))) if with_flag else features


def fetch_context(bbox: BBox, timeout: float = 45.0) -> Dict:
    """Roads and waterbodies intersecting `bbox`. Partial failures are recorded."""
    roads: List[Dict] = []
    water: List[List[List[float]]] = []
    errors: List[str] = []
    for layer, kind in ROAD_LAYERS.items():
        try:
            for feature in _query_all(f"{TRANSPORT_URL}/{layer}", bbox, timeout):
                for path in (feature.get("geometry") or {}).get("paths", []):
                    if len(path) >= 2:
                        roads.append({"kind": kind, "path": [[round(x, 7), round(y, 7)] for x, y in path]})
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
            errors.append(f"roads/{kind}: {exc}")
    water_source = "USGS NHD waterbody"
    try:
        for feature in _query_all(f"{HYDRO_URL}/{WATERBODY_LAYER}", bbox, timeout):
            for ring in (feature.get("geometry") or {}).get("rings", []):
                if len(ring) >= 3:
                    water.append([[round(x, 7), round(y, 7)] for x, y in ring])
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
        # USGS hydrography is often down; OpenStreetMap maps most ponds and stock tanks too.
        try:
            water = osm_water(bbox, timeout)
            water_source = "OpenStreetMap water (USGS NHD unavailable)"
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, ValueError) as osm_exc:
            errors.append(f"water: {exc}; OpenStreetMap backup: {osm_exc}")
            water_source = "none"
    return {
        "bbox": list(bbox.as_tuple()),
        "roads": roads,
        "water": water,
        "errors": errors,
        "water_source": water_source,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": f"USGS The National Map (transportation); {water_source}",
    }


OSM_BUDGET_S = 45.0  # total for the backup, all mirrors included
# Public Overpass instances, tried in order (the main one is often busy).
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


def osm_water(bbox: BBox, timeout: float = 45.0) -> List[List[List[float]]]:
    """Water polygons (ponds, lakes, reservoirs, basins) from OpenStreetMap's Overpass API."""
    box_ = f"{bbox.south},{bbox.west},{bbox.north},{bbox.east}"
    query = (f"[out:json][timeout:25];("
             f'way["natural"="water"]({box_});relation["natural"="water"]({box_});'
             f'way["landuse"="reservoir"]({box_});way["landuse"="basin"]({box_});'
             f'way["water"]({box_});'
             ");out geom;")
    import time

    deadline = time.monotonic() + OSM_BUDGET_S
    last: Exception = RuntimeError("no Overpass instance tried")
    for url in OVERPASS_URLS:
        left = deadline - time.monotonic()
        if left < 3.0:
            raise RuntimeError(f"OpenStreetMap water gave up after {OSM_BUDGET_S:.0f} s ({last})")
        request = urllib.request.Request(
            url, data=urllib.parse.urlencode({"data": query}).encode(),
            headers={"User-Agent": "terra-lead-review/0.3"})
        try:
            with urllib.request.urlopen(request, timeout=min(timeout, left)) as response:
                return osm_rings(json.loads(response.read().decode("utf-8")))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last = exc
    raise last


def osm_rings(payload: Dict) -> List[List[List[float]]]:
    """Closed outer rings from an Overpass ``out geom`` answer, as [[lon, lat], ...]."""
    rings: List[List[List[float]]] = []

    def add(geometry):
        pts = [[round(g["lon"], 7), round(g["lat"], 7)] for g in geometry or []]
        if len(pts) >= 4 and pts[0] == pts[-1]:
            rings.append(pts)

    for el in payload.get("elements", []):
        if el.get("type") == "way":
            add(el.get("geometry"))
        elif el.get("type") == "relation":
            for member in el.get("members", []):
                if member.get("role") in ("outer", "") and member.get("type") == "way":
                    add(member.get("geometry"))
    return rings


def save_context(context: Dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(context), encoding="utf-8")


def load_context(path: Path) -> Optional[Dict]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _to_xy(lon: float, lat: float, lat0: float) -> Tuple[float, float]:
    return lon * 111_320.0 * math.cos(math.radians(lat0)), lat * 111_320.0


def _segment_distance(p, a, b) -> float:
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    if length2 <= 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _point_in_ring(x: float, y: float, ring: Sequence[Tuple[float, float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def candidate_context(lon: float, lat: float, context: Optional[Dict]) -> Dict:
    """Nearest road distance (m) and kind, and whether mapped water is at the pin."""
    if not context:
        return {"road_m": None, "road_kind": None, "water_mapped": None}
    lat0 = lat
    p = _to_xy(lon, lat, lat0)
    best = None
    best_kind = None
    for road in context.get("roads", []):
        pts = [_to_xy(x, y, lat0) for x, y in road["path"]]
        for a, b in zip(pts, pts[1:]):
            # Cheap reject: segments far outside the flag radius.
            if min(a[0], b[0]) - p[0] > 500 or p[0] - max(a[0], b[0]) > 500:
                continue
            if min(a[1], b[1]) - p[1] > 500 or p[1] - max(a[1], b[1]) > 500:
                continue
            distance = _segment_distance(p, a, b)
            if best is None or distance < best:
                best, best_kind = distance, road["kind"]
    water = False
    for ring in context.get("water", []):
        pts = [_to_xy(x, y, lat0) for x, y in ring]
        if _point_in_ring(p[0], p[1], pts):
            water = True
            break
        if any(_segment_distance(p, a, b) <= WATER_FLAG_M for a, b in zip(pts, pts[1:])):
            water = True
            break
    return {
        "road_m": None if best is None else round(best, 1),
        "road_kind": best_kind,
        "water_mapped": water,
    }


def imagery_png(lon: float, lat: float, span_m: float = 220.0, size: int = 320, timeout: float = 30.0) -> bytes:
    """Aerial photo chip centred on a point, from the USGS imagery basemap."""
    half_lat = span_m / 2.0 / 111_320.0
    half_lon = span_m / 2.0 / (111_320.0 * max(0.05, math.cos(math.radians(lat))))
    params = urllib.parse.urlencode(
        {
            "bbox": f"{lon - half_lon},{lat - half_lat},{lon + half_lon},{lat + half_lat}",
            "bboxSR": "4326",
            "imageSR": "4326",
            "size": f"{size},{size}",
            "format": "jpg",
            "f": "image",
        }
    )
    request = urllib.request.Request(
        f"{IMAGERY_URL}?{params}", headers={"User-Agent": "terra-lead-review/0.2"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        blob = response.read()
    if not blob.startswith(b"\xff\xd8") and not blob.startswith(b"\x89PNG"):
        raise RuntimeError("imagery service returned no image")
    return blob
