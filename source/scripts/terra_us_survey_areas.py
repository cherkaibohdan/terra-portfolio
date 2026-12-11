"""Convert archived Indiana survey cells and Pennsylvania cave records to Terra search areas.

Inputs are ArcGIS JSON responses in WGS84. This command writes a review batch only.
"""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import sys
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/public_explore"))
from observations import distance_m, parse_site

INDIANA = "https://portal.igs.indiana.edu/arcgis/rest/services/Karst_Cave_Density/FeatureServer/0"
PENNSYLVANIA = "https://www.gis.dcnr.state.pa.us/agsprod/rest/services/topo/Pubs_Pilot/MapServer/13"
PA_METADATA = "https://www.pasda.psu.edu/uci/FullMetadataDisplay.aspx?file=DCNR_PAKarst.xml"
IN_ACCESS = "https://www.in.gov/dnr/forestry/properties/recreational-caving-in-state-forests/"
IN_CITATION = "KARST_CAVE_DENSITY_IN: Number of Mapped Cave Entrances per Square Kilometer in Southern Indiana (Indiana Geological Survey, Polygon Shapefile)"


def features(path):
    response = json.loads(path.read_bytes())
    if response.get("exceededTransferLimit") or response["spatialReference"]["wkid"] != 4326:
        raise ValueError(f"Incomplete or unprojected input: {path}")
    return response["features"]


def bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def inside(point, rings):
    x, y = point
    crossings = 0
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y) and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1):
                crossings += 1
    return crossings % 2 == 1


def citation(title, url, key, locator):
    return dict(title=title, url=url, kind="government", source_id=key, locator=locator, excerpt="")


def build(indiana, pennsylvania, counties):
    regions = []
    for county in counties:
        rings = county["geometry"]["rings"]
        regions.append((county["attributes"], bounds([p for ring in rings for p in ring]), rings))
    batch = []

    def area(state, key, label, points, summary, method, sources):
        left, bottom, right, top = bounds(points)
        lat, lon = round((bottom + top) / 2, 7), round((left + right) / 2, 7)
        if not ((37 < lat < 42 and -89 < lon < -84) if state == "18" else
                (39 < lat < 43 and -81 < lon < -74)):
            raise ValueError("Geometry outside survey coverage")
        center = {"lat": lat, "lon": lon}
        farthest = max(distance_m(center, {"lat": y, "lon": x}) for x, y in points)
        radius = max(250, 50 * math.ceil(farthest / 50))
        # County describes the circle center. A circle can cross a county line.
        name = next((a["NAME"] for a, (w, s, e, n), rings in regions
                     if a["STATE"] == state and w <= lon <= e and s <= lat <= n and inside((lon, lat), rings)), None)
        short_state = "IN" if state == "18" else "PA"
        batch.append(parse_site(dict(**center, name=f"{name or short_state} · {label} {short_state}-{key}",
            kind="Cave", access="Unknown", radius_m=radius, summary=summary,
            uncertainty_method=method, sources=sources, sensitive=False)))

    seen = set()
    for row in indiana:
        attr = row["attributes"]
        density = attr["CAVEDENS"]
        if not isinstance(density, (int, float)) or not math.isfinite(density) or density < 0:
            raise ValueError("Invalid entrance density")
        if density == 0:
            continue
        guid = attr["GlobalID"]
        if guid in seen:
            raise ValueError("Repeated Indiana survey cell")
        seen.add(guid)
        record = INDIANA + "/query?" + urlencode(dict(where=f"GlobalID='{guid}'", outFields="GlobalID,CAVEDENS,OBJECTID", outSR=4326, f="pjson"))
        n = attr["OBJECTID"]
        unit = "entrance" if density == 1 else "entrances"
        area("18", n, "cave survey cell", [p for ring in row["geometry"]["rings"] for p in ring],
             f"The Indiana Geological Survey reports {density:g} mapped cave {unit} per square kilometre here. Ownership and entry permission are unknown. Indiana DNR has a trip registration system for eligible state forest caves.",
             "The circle covers the published survey polygon. Terra centers it on the polygon bounds and rounds the distance to the farthest vertex up to 50 m. It represents the full survey area.",
             [citation("Indiana Geological Survey · cave density record", record, "igs-"+guid.strip("{}"), IN_CITATION),
              citation("Indiana Geological Survey · source and use terms", INDIANA.rsplit("/", 1)[0]+"/info/iteminfo", "igs-karst-cave-density", IN_CITATION),
              citation("Indiana DNR · state forest cave registration", IN_ACCESS, "indnr-state-forest-caving", "State forest policy; check the land manager for the site.")])

    groups = defaultdict(list)
    seen = set()
    for row in pennsylvania:
        attr, geo = row["attributes"], row["geometry"]
        if attr["KARST_TYPE"].casefold() != "cave":
            continue
        if attr["OBJECTID"] in seen:
            raise ValueError("Repeated Pennsylvania source record")
        seen.add(attr["OBJECTID"])
        groups[math.floor(geo["x"] * 40), math.floor(geo["y"] * 40)].append(attr["OBJECTID"])
    for (col, line), ids in sorted(groups.items()):
        ids.sort()
        key = f"{abs(col)}W-{line}N"
        points = [(x / 40, y / 40) for x in (col, col+1) for y in (line, line+1)]
        url = PENNSYLVANIA + "/query?" + urlencode(dict(objectIds=",".join(map(str,ids)),outFields="OBJECTID,KARST_TYPE",returnGeometry="false",f="pjson"))
        unit = "record" if len(ids) == 1 else "records"
        area("42", key, "historical cave area", points,
             f"This area contains {len(ids)} historical cave {unit} from the Pennsylvania Geological Survey. Present conditions, ownership and permission to enter are unknown.",
             "Terra grouped published cave records into 0.025-degree cells and drew a circle around each occupied cell. The source describes varying, unquantified positional accuracy. The radius describes the grid, not a measured search distance.",
             [citation("Pennsylvania Geological Survey · cave inventory records", url, "pags-grid-"+key, "Original inventory record IDs: "+", ".join(map(str,ids))),
              citation("Pennsylvania DCNR · inventory methods and attribution", PA_METADATA, "pags-karst-metadata", "Original data: Pennsylvania Department of Conservation and Natural Resources, Bureau of Topographic and Geologic Survey. Grouping and circles by Terra.")])
    if len({r["name"].casefold() for r in batch}) != len(batch):
        raise ValueError("Duplicate map names")
    return batch


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("indiana", "pennsylvania", "counties", "output"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    batch = build(features(args.indiana), features(args.pennsylvania), features(args.counties))
    args.output.write_text(json.dumps(batch, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"{len(batch)} areas written for review")
