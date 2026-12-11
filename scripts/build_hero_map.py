#!/usr/bin/env python3
"""Build portfolio/data/hero_land.json: a dot grid of North America's land for the
hero animation. Source: Natural Earth 1:50m land (public domain). Only the
coastline shape is used; no cave or user data.

Run:  .venv/bin/python scripts/build_hero_map.py path/to/ne_50m_land.geojson
"""
import json
import math
import sys
from pathlib import Path

from shapely.geometry import shape, box, Point
from shapely.ops import transform, unary_union
from shapely.prepared import prep

ROOT = Path(__file__).resolve().parent.parent
COLS = 230

# Albers equal-area conic centred on North America
P1, P2, LAT0, LON0 = map(math.radians, (20, 60, 40, -98))
N = (math.sin(P1) + math.sin(P2)) / 2
C = math.cos(P1) ** 2 + 2 * N * math.sin(P1)
RHO0 = math.sqrt(C - 2 * N * math.sin(LAT0)) / N


def albers(lon, lat, z=None):
    lam, phi = math.radians(lon), math.radians(lat)
    rho = math.sqrt(max(C - 2 * N * math.sin(phi), 0)) / N
    th = N * (lam - LON0)
    return rho * math.sin(th), RHO0 - rho * math.cos(th)


def main(src):
    feats = json.load(open(src))["features"]
    land = unary_union([shape(f["geometry"]).buffer(0) for f in feats])
    land = land.intersection(box(-179, 6, -30, 83.5)).segmentize(0.5)
    proj = transform(lambda x, y, z=None: albers(x, y), land)
    # window: Pacific on the left for the headline, Atlantic on the right
    x0, x1 = albers(-168, 60)[0] - 0.42, albers(-52, 47)[0] + 0.04
    y0, y1 = albers(-98, 12)[1], albers(-98, 76)[1]
    step = (x1 - x0) / COLS
    rows_n = int((y1 - y0) / step)
    p = prep(proj)
    rows = []
    for r in range(rows_n):
        y = y1 - (r + 0.5) * step
        runs, start = [], None
        for c in range(COLS):
            inside = p.contains(Point(x0 + (c + 0.5) * step, y))
            if inside and start is None:
                start = c
            if not inside and start is not None:
                runs += [start, c - start]
                start = None
        if start is not None:
            runs += [start, COLS - start]
        rows.append(runs)
    out = {"cols": COLS, "rows": rows_n, "runs": rows}
    (ROOT / "portfolio" / "data" / "hero_land.json").write_text(json.dumps(out, separators=(",", ":")))
    n = sum(sum(r[1::2]) for r in rows)
    print(f"{COLS} x {rows_n} grid, {n} land dots")
    for r in rows[::3]:
        line = [" "] * COLS
        for i in range(0, len(r), 2):
            for c in range(r[i], r[i] + r[i + 1]):
                line[c] = "#"
        print("".join(line)[::2])


if __name__ == "__main__":
    main(sys.argv[1])
