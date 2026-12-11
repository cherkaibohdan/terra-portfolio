"""Blind aerial spot-check of dips the state sinkhole inventory did not match.

Draws three groups from the pilot dataset using out-of-region model scores (each dip scored by a
model that never saw its region):

* ``probe``     — highest-ranked unmatched dips (the question: are these real sinkholes?)
* ``pos_ctrl``  — high-ranked matched dips (known sinkholes; checks the reviewer can see them)
* ``neg_ctrl``  — lowest-ranked unmatched dips

The groups are shuffled into numbered contact sheets (aerial photo with the dip outline in red,
plus the app's terrain close-up). The key linking numbers to groups is written separately so the
reviewer grades blind, then ``--score`` joins the grades to the key.

    python scripts/lead_training/spot_check.py --data data/private/training/va-pilot          # sheets
    python scripts/lead_training/spot_check.py --data data/private/training/va-pilot --score  # results
"""

from __future__ import annotations

import argparse
import io
import json
import math
import random
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from sklearn.ensemble import HistGradientBoostingClassifier

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train_model as T  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PORT = 8797
AERIAL_SPAN_M = 220.0  # matches cavemap.leads.context.imagery_png default
TILE = 320
PER_SHEET = 6


def oof_scores(rows):
    X = np.array([T.featurize(r) for r in rows], dtype=float)[:, : -T.N_GEOLOGY]
    y = np.array([r["label"] for r in rows])
    reg = np.array([r["region"] for r in rows])
    p = np.zeros(len(rows))
    for test in sorted(set(reg)):
        tr, te = reg != test, reg == test
        model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                               min_samples_leaf=30, l2_regularization=1.0, random_state=0)
        p[te] = model.fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    return p


def get(path: str) -> bytes:
    for attempt in range(3):
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=90).read()
        except Exception:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"failed: {path}")


def tile(cand, num: int) -> Image.Image:
    aerial = Image.open(io.BytesIO(get(f"/api/candidates/{cand['id']}/aerial.jpg"))).convert("RGB").resize((TILE, TILE))
    terrain = Image.open(io.BytesIO(get(f"/api/candidates/{cand['id']}/terrain.png"))).convert("RGB").resize((TILE, TILE))
    lon0, lat0 = cand["lon"], cand["lat"]
    kx = 111320.0 * math.cos(math.radians(lat0))
    px = lambda lon, lat: (TILE / 2 + (lon - lon0) * kx / AERIAL_SPAN_M * TILE,
                           TILE / 2 - (lat - lat0) * 111320.0 / AERIAL_SPAN_M * TILE)
    draw = ImageDraw.Draw(aerial)
    outline = cand["outline"]
    if len(outline) >= 3:
        draw.line([px(x, y) for x, y in outline + outline[:1]], fill=(255, 40, 40), width=2)
    out = Image.new("RGB", (TILE * 2 + 6, TILE + 26), "white")
    out.paste(aerial, (0, 26))
    out.paste(terrain, (TILE + 6, 26))
    ImageDraw.Draw(out).text((6, 6), f"#{num}   aerial 220 m (red = dip)   |   terrain close-up", fill="black")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--probe", type=int, default=50)
    ap.add_argument("--controls", type=int, default=20)
    ap.add_argument("--score", action="store_true")
    args = ap.parse_args(argv)
    out = args.data / "spot_check"

    if args.score:
        key = json.load((out / "key.json").open())
        grades = json.load((out / "grades.json").open())
        summary = {}
        for group in ("probe", "pos_ctrl", "neg_ctrl"):
            g = [grades[str(k["num"])]["call"] for k in key if k["group"] == group]
            summary[group] = {c: g.count(c) for c in ("sinkhole", "unclear", "not")} | {"n": len(g)}
        reasons = {}
        for k in key:
            if k["group"] == "probe" and grades[str(k["num"])]["call"] == "not":
                r = grades[str(k["num"])].get("why", "")
                reasons[r] = reasons.get(r, 0) + 1
        summary["probe_not_reasons"] = reasons
        (out / "results.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps(summary, indent=1))
        return 0

    rows = [json.loads(l) for l in (args.data / "dips_geology.jsonl").open()]
    p = oof_scores(rows)
    order = np.argsort(-p)
    unmatched = [i for i in order if rows[i]["label"] == 0]
    matched = [i for i in order if rows[i]["label"] == 1]
    rng = random.Random(11)
    picks = ([(i, "probe") for i in unmatched[: args.probe]]
             + [(i, "pos_ctrl") for i in rng.sample(matched[: len(matched) // 3], args.controls)]
             + [(i, "neg_ctrl") for i in rng.sample(unmatched[-len(unmatched) // 3:], args.controls)])
    rng.shuffle(picks)

    db = sqlite3.connect(args.data / "server" / "leads.db")
    server = subprocess.Popen([sys.executable, str(ROOT / "apps/lead_review/server.py"), "--port", str(PORT),
                               "--data-root", str(args.data / "server")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    out.mkdir(exist_ok=True)
    key, tiles = [], []
    try:
        for num, (i, group) in enumerate(picks, 1):
            r = rows[i]
            cid, olj = db.execute("SELECT id, outline_json FROM candidates ORDER BY "
                                  "abs(lon-?)+abs(lat-?) LIMIT 1", (r["lon"], r["lat"])).fetchone()
            cand = {"id": cid, "lon": r["lon"], "lat": r["lat"], "outline": json.loads(olj or "[]")}
            tiles.append(tile(cand, num))
            key.append({"num": num, "group": group, "model_p": round(float(p[i]), 3), "label": r["label"],
                        "square": r["square"], "depth_m": r["depth_m"], "area_m2": r["area_m2"], "road_m": r["road_m"]})
    finally:
        server.terminate()
    for s in range(0, len(tiles), PER_SHEET):
        chunk = tiles[s: s + PER_SHEET]
        w, h = chunk[0].size
        sheet = Image.new("RGB", (w * 2 + 10, h * math.ceil(len(chunk) / 2) + 10 * (len(chunk) // 2)), "white")
        for j, t in enumerate(chunk):
            sheet.paste(t, ((j % 2) * (w + 10), (j // 2) * (h + 10)))
        sheet.save(out / f"sheet-{s // PER_SHEET + 1:02d}.jpg", quality=88)
    (out / "key.json").write_text(json.dumps(key, indent=1))
    print(f"{len(tiles)} tiles in {math.ceil(len(tiles) / PER_SHEET)} sheets under {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
