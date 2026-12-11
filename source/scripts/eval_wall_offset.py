"""Diagnose systematic wall offset: do drafted walls sit outside (or inside) the hand-drawn walls?

usage: .venv/bin/python scripts/eval_wall_offset.py [--only key1,key2] [--out data/processed/map_eval_fast]

For each scan whose draft covers most of its map (recall >= 0.6 at the fitted pose), shrink or grow the draft
mask by a constant distance d in metres (-0.4 .. +0.4; negative = shrink) at the fitted rotation, re-fit the
translation, and report IoU per d. A peak at d < 0 means the draft walls sit outside the drawn walls by about |d|.
Uses the same private config, caches and fit as eval_vs_map.py. Outputs name caves: keep them private.
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src")); sys.path.insert(0, str(ROOT / "scripts"))
import numpy as np
from scipy import ndimage as ndi
from eval_vs_map import map_mask, rasterize, fit, best_shift, score, disk
from cavemap.outline import plan_outlines

OFFSETS = np.round(np.arange(-0.4, 0.41, 0.05), 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "data/private/maps/maps.json"))
    ap.add_argument("--out", default=str(ROOT / "data/processed/map_eval_fast"))
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text()); out = Path(a.out)
    keys = [k for k in cfg if not k.startswith("_") and (not a.only or k in a.only.split(","))]
    res = {}
    for key in keys:
        c = cfg[key]; ppm = c["px_per_m"]
        M = map_mask(Path(a.config).parent / c["image"], c["crop"], c["exclude"])
        for scan in c["scans"]:
            p = np.load(out / (Path(scan).stem + "_ds05.npy"))
            po = plan_outlines(p, cell=0.1)
            polys = po.walls or po.extent
            met, pose, _, _ = fit(M, polys, ppm)
            if met["recall"] < 0.6 or pose["mirror"]:
                continue
            D0 = np.pad(rasterize(polys, ppm, pose["angle_deg"], False), int(0.5 * ppm))
            row = {}
            for d in OFFSETS:
                r = int(round(abs(d) * ppm))
                D = D0 if r == 0 else (ndi.binary_dilation(D0, disk(r)) if d > 0 else ndi.binary_erosion(D0, disk(r)))
                ov, k, _ = best_shift(M, D)
                row[float(d)] = round(float(score(M, D, k)[0]["iou"]), 3)
            best = max(row, key=row.get)
            res[f"{key}/{scan}"] = dict(provenance=c["provenance"], iou_at_0=row[0.0], best_offset_m=best,
                                        best_iou=row[best], curve=row)
            print(json.dumps({"scan": f"{key}/{scan}", "provenance": c["provenance"], "iou_at_0": row[0.0],
                              "best_offset_m": best, "best_iou": row[best]}), flush=True)
    (out / "wall_offset.json").write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
