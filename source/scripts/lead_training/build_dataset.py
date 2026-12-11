"""Build a labelled dip dataset for one state from the app's own detector.

Samples ~2 km squares across a state's mapped karst, runs the Lead Review detector on each through a
private local server (same pipeline and defaults as the app, including road/water context), and
labels every detected dip by whether it overlaps a polygon in the state sinkhole inventory.

* Virginia: Virginia Energy DGMR inventory, digitised from topographic maps and aerial photos.
* Kentucky: KGS LiDAR-derived sinkholes (2015-, visually checked, >85% confirmed in field checks).
  Mapped county by county, so ``--coverage`` limits squares to the mapped counties. ``--also`` labels
  the same dips against the older KGS topographic-map inventory for comparison.

Inventories are incomplete, so "unmatched" means "not in the inventory", not "confirmed junk".

    python scripts/lead_training/build_dataset.py --state va \
        --sinkholes <va_sinkholes.geojson> --out data/private/training/va-pilot
    python scripts/lead_training/build_dataset.py --state ky --sinkholes <ky_lidar.geojson> \
        --coverage <mapped_counties.geojson> --also topo=<ky_topo.geojson> --out data/private/training/ky-pilot

Re-runs skip squares already in squares.jsonl and reuse the cached elevation grids.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

from shapely.geometry import Point, Polygon, box, shape
from shapely.ops import transform, unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[2]
W, H = 0.023, 0.018  # ~2.0 x 2.0 km at Virginia latitudes
MATCH_TOL_M = 10.0
PORT = 8798


def region_of(lat: float, lon: float = 0.0) -> str:
    """Virginia: three geographic blocks along the Valley and Ridge, used for held-out testing."""
    if lat < 37.4:
        return "southwest"
    if lat < 38.2:
        return "central"
    return "north"


def ky_region_of(lat: float, lon: float) -> str:
    """Kentucky: Western Pennyroyal (Bowling Green), Mammoth Cave-Elizabethtown belt, Bluegrass."""
    if lon < -86.25:
        return "west"
    if lon < -85.25:
        return "mammoth"
    return "bluegrass"


STATES = {"va": (region_of, ("southwest", "central", "north")),
          "ky": (ky_region_of, ("west", "mammoth", "bluegrass"))}


def sample_squares(centroids, per_region: int, seed: int, state: str = "va", coverage=None):
    """Dense, sparse and empty-but-nearby cells in each region, chosen at random.

    ``coverage`` (a prepared geometry) keeps only cells whose centre lies in the mapped area, so an
    empty square means "mapped, no sinkholes", not "never mapped".
    """
    region_fn, regions = STATES[state]
    cells = Counter((round(x / W), round(y / H)) for x, y in centroids)
    inside = (lambda c: coverage.contains(Point(c[0] * W, c[1] * H))) if coverage is not None else (lambda c: True)
    rng = random.Random(seed)
    picks = []
    for region in regions:
        mine = {c: n for c, n in cells.items() if region_fn(c[1] * H, c[0] * W) == region and inside(c)}
        dense = [c for c, n in mine.items() if n >= 10]
        sparse = [c for c, n in mine.items() if n < 10]
        empty = sorted(c for c in {(i + di, j + dj) for i, j in mine for di in (-2, 2) for dj in (-2, 2)} - set(cells)
                       if inside(c))
        n_dense, n_sparse = round(per_region * 0.6), round(per_region * 0.25)
        n_empty = per_region - n_dense - n_sparse
        for kind, pool, k in (("dense", dense, n_dense), ("sparse", sparse, n_sparse), ("empty", empty, n_empty)):
            for c in rng.sample(sorted(pool), min(k, len(pool))):
                picks.append({"id": f"{region}-{kind}-{c[0]}_{c[1]}", "region": region, "kind": kind,
                              "cx": round(c[0] * W, 5), "cy": round(c[1] * H, 5), "mapped_in_cell": mine.get(c, 0)})
    return picks


def call(path: str, body: dict, timeout: float = 600.0) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode(), method="POST")
    try:
        return json.load(urllib.request.urlopen(req, timeout=timeout))
    except urllib.error.HTTPError as exc:
        return json.load(exc)


def label_square(sq: dict, cands: list, refs, tree, also=None) -> list:
    """Label each dip 1 if its outline is within MATCH_TOL_M of an inventory polygon.

    ``also`` maps a name to another (refs, tree) inventory; each adds a ``label_<name>`` column.
    """
    cx, cy = sq["cx"], sq["cy"]
    kx = 111320.0 * math.cos(math.radians(cy))
    to_m = lambda g: transform(lambda x, y, z=None: ((x - cx) * kx, (y - cy) * 110540.0), g)
    area = box(cx - W / 2, cy - H / 2, cx + W / 2, cy + H / 2).buffer(0.002)
    near = [to_m(refs[i]).buffer(MATCH_TOL_M) for i in tree.query(area)]
    near_also = {name: [to_m(r[i]).buffer(MATCH_TOL_M) for i in t.query(area)] for name, (r, t) in (also or {}).items()}
    pts = [to_m(Point(c["lon"], c["lat"])) for c in cands]
    rows = []
    for c, pt in zip(cands, pts):
        try:
            poly = to_m(Polygon(c["outline"])).buffer(0) if len(c.get("outline") or []) >= 3 else None
        except (ValueError, TypeError):
            poly = None
        if poly is None or poly.is_empty:
            poly = pt.buffer(max(c.get("width_m") or 3.0, 3.0) / 2)
        dists = sorted(pt.distance(o) for o in pts if o is not pt)
        rows.append({
            "square": sq["id"], "region": sq["region"], "square_kind": sq["kind"],
            "lon": c["lon"], "lat": c["lat"],
            "label": int(any(poly.intersects(r) for r in near)),
            "score": c["score"], **{f"part_{k}": v for k, v in (c.get("score_parts") or {}).items()},
            "depth_m": c["depth_m"], "mean_depth_m": c["mean_depth_m"], "area_m2": c["area_m2"],
            "width_m": c["width_m"], "compactness": c["compactness"], "depth_ratio": c["depth_ratio"],
            "flat_floor_m2": c.get("flat_floor_m2") or 0.0, "likely_water": int(bool(c.get("likely_water"))),
            "rim_elev_m": c["rim_elev_m"], "floor_elev_m": c["floor_elev_m"],
            "road_m": c.get("road_m"), "road_kind": c.get("road_kind"),
            "water_mapped": None if c.get("water_mapped") is None else int(bool(c["water_mapped"])),
            "nn_dist_m": dists[0] if dists else None,
            "dips_within_250m": sum(1 for d in dists if d <= 250.0),
            "outline_vertices": len(c.get("outline") or []),
            **{f"label_{name}": int(any(poly.intersects(r) for r in polys)) for name, polys in near_also.items()},
        })
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state", choices=sorted(STATES), default="va")
    ap.add_argument("--sinkholes", required=True, type=Path)
    ap.add_argument("--coverage", type=Path, help="GeoJSON polygons of the area the inventory covers")
    ap.add_argument("--also", action="append", default=[], metavar="NAME=GEOJSON",
                    help="another inventory to label against (adds a label_NAME column)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--per-region", type=int, default=20)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    feats = [f for f in json.load(args.sinkholes.open())["features"] if f.get("geometry")]
    refs = [shape(f["geometry"]) for f in feats]
    tree = STRtree(refs)
    centroids = [(g.centroid.x, g.centroid.y) for g in refs]
    coverage = None
    if args.coverage:
        coverage = prep(unary_union([shape(f["geometry"]) for f in json.load(args.coverage.open())["features"]]))
    also = {}
    for item in args.also:
        name, path = item.split("=", 1)
        other = [shape(f["geometry"]) for f in json.load(open(path))["features"] if f.get("geometry")]
        also[name] = (other, STRtree(other))
    squares = sample_squares(centroids, args.per_region, args.seed, args.state, coverage)
    (args.out / "plan.json").write_text(json.dumps(squares, indent=1))

    done_path, rows_path = args.out / "squares.jsonl", args.out / "dips.jsonl"
    done = {json.loads(l)["id"] for l in done_path.open()} if done_path.exists() else set()
    server = subprocess.Popen([sys.executable, str(ROOT / "apps/lead_review/server.py"), "--port", str(PORT),
                               "--data-root", str(args.out / "server")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    try:
        for n, sq in enumerate(squares, 1):
            if sq["id"] in done:
                continue
            cx, cy = sq["cx"], sq["cy"]
            ring = [[cx - W / 2, cy - H / 2], [cx + W / 2, cy - H / 2], [cx + W / 2, cy + H / 2], [cx - W / 2, cy + H / 2]]
            t0 = time.time()
            p = call("/api/projects", {"name": sq["id"], "boundary": ring})
            pid = p.get("id") or p["project"]["id"]
            for attempt in range(4):
                d = call(f"/api/projects/{pid}/detect", {})
                if "error" not in d:
                    break
                time.sleep(15 * (attempt + 1))
            if "error" in d:
                print(f"[{n}/{len(squares)}] {sq['id']} FAILED: {d['error']}", flush=True)
                continue
            cands = d.get("candidates") or []
            rows = label_square(sq, cands, refs, tree, also)
            with rows_path.open("a") as fh:
                for r in rows:
                    fh.write(json.dumps(r) + "\n")
            sq_out = {**sq, "dips": len(rows), "matched": sum(r["label"] for r in rows),
                      "cell_m": d.get("dem_cell_m"), "seconds": round(time.time() - t0, 1),
                      "notices": (d.get("detection") or {}).get("notices", [])}
            with done_path.open("a") as fh:
                fh.write(json.dumps(sq_out) + "\n")
            print(f"[{n}/{len(squares)}] {sq['id']}: {sq_out['dips']} dips, {sq_out['matched']} on mapped sinkholes "
                  f"({sq_out['seconds']} s)", flush=True)
    finally:
        server.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
