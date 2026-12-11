"""Tag each dip with bedrock: on exposed carbonate rock (limestone/dolomite) or not.

Uses the USGS karst map (Weary and Doctor 2014, Open-File Report 2014-1156), Carbonates48 layer,
keeping polygons mapped as consolidated carbonate at or near the surface. The map is compiled
from state geologic maps at small scale, so contacts can be off by hundreds of metres; the
distance to the nearest carbonate polygon is kept as a softer second feature.

    ogr2ogr -f GeoJSON -t_srs EPSG:4326 -spat -84 36.4 -75 39.7 -spat_srs EPSG:4326 \
        va_carbonates.geojson Shapefiles/Continguous48/Carbonates48.shp
    python scripts/lead_training/add_geology.py --carbonates va_carbonates.geojson \
        --data data/private/training/va-pilot
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from shapely.geometry import Point, shape
from shapely.strtree import STRtree

CAP_M = 5000.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--carbonates", required=True, type=Path)
    ap.add_argument("--data", required=True, type=Path)
    args = ap.parse_args(argv)

    polys = [shape(f["geometry"]) for f in json.load(args.carbonates.open())["features"]
             if f.get("geometry") and f["properties"].get("Exposure") == "E"
             and f["properties"].get("Induration") == "Consolidated"]
    tree = STRtree(polys)
    rows = [json.loads(l) for l in (args.data / "dips.jsonl").open()]
    on = 0
    with (args.data / "dips_geology.jsonl").open("w") as fh:
        for r in rows:
            pt = Point(r["lon"], r["lat"])
            inside = any(polys[i].contains(pt) for i in tree.query(pt))
            if inside:
                dist = 0.0
            else:
                i = tree.nearest(pt)
                deg = polys[i].distance(pt)
                dist = min(deg * 111320.0 * math.cos(math.radians(r["lat"])), CAP_M)  # rough, fine at this cap
            r["carbonate"], r["carbonate_dist_m"] = int(inside), round(dist, 1)
            on += inside
            fh.write(json.dumps(r) + "\n")
    print(f"{len(rows)} dips, {on} on exposed carbonate bedrock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
