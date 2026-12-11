"""Does finer elevation (1 m vs 3 m) find more mapped sinkholes, especially small ones?

Re-runs the app's own detection on a sample of already-built squares at each cell size, through
private local servers, and scores each run against the sinkhole inventory:

* recall: share of inventory sinkholes inside the square (away from its edge) that some detected
  dip's outline touches (10 m tolerance), by sinkhole size;
* dips flagged and the share that match (noise);
* precision of the shipped model's top 10 per square.

    python scripts/lead_training/compare_resolution.py --squares <ky-pilot/squares.jsonl> \\
        --sinkholes <ky_lidar.geojson> --per-region 8 --out data/private/training/resolution
"""

from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from shapely.geometry import Polygon, box, shape
from shapely.ops import transform
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_dataset as B  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SIZE_BINS = ((0, 100), (100, 300), (300, 1000), (1000, 1e12))


def run_square(port: int, sq: dict, cell_m: float) -> dict:
    B.PORT = port
    cx, cy = sq["cx"], sq["cy"]
    ring = [[cx - B.W / 2, cy - B.H / 2], [cx + B.W / 2, cy - B.H / 2], [cx + B.W / 2, cy + B.H / 2],
            [cx - B.W / 2, cy + B.H / 2]]
    p = B.call("/api/projects", {"name": sq["id"], "boundary": ring})
    pid = p.get("id") or p["project"]["id"]
    t0 = time.time()
    for attempt in range(4):
        d = B.call(f"/api/projects/{pid}/detect", {"cell_m": cell_m})
        if "error" not in d:
            break
        time.sleep(15 * (attempt + 1))
    d["seconds"] = round(time.time() - t0, 1)
    return d


def score(sq: dict, cands: list, refs, tree) -> dict:
    cx, cy = sq["cx"], sq["cy"]
    kx = 111320.0 * math.cos(math.radians(cy))
    to_m = lambda g: transform(lambda x, y, z=None: ((x - cx) * kx, (y - cy) * 110540.0), g)
    inner = box(cx - B.W / 2 + 0.001, cy - B.H / 2 + 0.001, cx + B.W / 2 - 0.001, cy + B.H / 2 - 0.001)
    sinks = [refs[i] for i in tree.query(inner) if inner.contains(refs[i].centroid)]
    outlines = []
    for c in cands:
        try:
            poly = to_m(Polygon(c["outline"])).buffer(0) if len(c.get("outline") or []) >= 3 else None
        except (ValueError, TypeError):
            poly = None
        outlines.append(poly if poly is not None and not poly.is_empty else
                        to_m(shape({"type": "Point", "coordinates": [c["lon"], c["lat"]]})).buffer(3))
    otree = STRtree(outlines) if outlines else None
    found = defaultdict(lambda: [0, 0])
    for s in sinks:
        sm = to_m(s)
        area = sm.area
        b = next(k for k, (lo, hi) in enumerate(SIZE_BINS) if lo <= area < hi)
        found[b][1] += 1
        if otree is not None and any(outlines[i].distance(sm) <= B.MATCH_TOL_M for i in otree.query(sm.buffer(B.MATCH_TOL_M))):
            found[b][0] += 1
    labels = B.label_square(sq, cands, refs, tree)
    ranked = sorted(zip(cands, labels), key=lambda t: -(t[0].get("sinkhole_score") or 0))
    top = [l["label"] for _, l in ranked[:10]]
    return {"sinks": len(sinks), "found_by_size": {str(k): v for k, v in found.items()},
            "dips": len(cands), "dips_matched": sum(l["label"] for l in labels),
            "top10_precision": (sum(top) / len(top)) if len(top) >= 10 else None}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--squares", required=True, type=Path)
    ap.add_argument("--sinkholes", required=True, type=Path)
    ap.add_argument("--state", default="ky")
    ap.add_argument("--per-region", type=int, default=8)
    ap.add_argument("--cells", type=float, nargs="+", default=[3.0, 1.0])
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    squares = [json.loads(l) for l in args.squares.open()]
    rng = random.Random(args.seed)
    by_region = defaultdict(list)
    for sq in squares:
        if sq.get("kind") != "empty":
            by_region[sq["region"]].append(sq)
    sample = [sq for reg in sorted(by_region) for sq in rng.sample(by_region[reg], min(args.per_region, len(by_region[reg])))]
    refs = [shape(f["geometry"]) for f in json.load(args.sinkholes.open())["features"] if f.get("geometry")]
    tree = STRtree(refs)

    results_path = args.out / "results.jsonl"
    done = {(r["square"], r["cell_m"]) for r in map(json.loads, results_path.open())} if results_path.exists() else set()
    servers = {}
    try:
        for n, cell in enumerate(args.cells):
            port = 8790 + n
            servers[cell] = subprocess.Popen(
                [sys.executable, str(ROOT / "apps/lead_review/server.py"), "--port", str(port),
                 "--data-root", str(args.out / f"server-{cell:g}m")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(4)
        for i, sq in enumerate(sample, 1):
            for n, cell in enumerate(args.cells):
                if (sq["id"], cell) in done:
                    continue
                d = run_square(8790 + n, sq, cell)
                if "error" in d:
                    print(f"[{i}/{len(sample)}] {sq['id']} {cell:g} m FAILED: {d['error']}", flush=True)
                    continue
                r = {"square": sq["id"], "region": sq["region"], "cell_m": cell, "seconds": d["seconds"],
                     **score(sq, d.get("candidates") or [], refs, tree)}
                with results_path.open("a") as fh:
                    fh.write(json.dumps(r) + "\n")
                found = sum(v[0] for v in r["found_by_size"].values())
                print(f"[{i}/{len(sample)}] {sq['id']} {cell:g} m: {r['dips']} dips, found {found}/{r['sinks']} "
                      f"mapped sinkholes, top10 {r['top10_precision']}, {r['seconds']} s", flush=True)
    finally:
        for s in servers.values():
            s.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
