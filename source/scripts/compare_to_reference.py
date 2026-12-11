"""Reproducible comparison of an extracted centerline against a reference polyline.

usage: .venv/bin/python scripts/compare_to_reference.py <out_dir> <reference.csv> [--cols 1,2,3] [--skip 1]
Reads <out_dir>/centerline_local.npy + offset.npy written by run_cloud.py, compares to the reference in the
same coordinate frame (no alignment is performed; state that when reporting), writes <out_dir>/comparison.json
with the code revision, and prints it. The reference may itself be an algorithm output; say so.
"""
import sys, json, argparse, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from cavemap.evaluate import centerline_error

ap = argparse.ArgumentParser()
ap.add_argument("out_dir"); ap.add_argument("reference")
ap.add_argument("--cols", default="1,2,3"); ap.add_argument("--skip", type=int, default=1)
ap.add_argument("--note", default="reference is an algorithm-derived centerline, not ground truth; no alignment applied, frames assumed identical")
a = ap.parse_args()
out = Path(a.out_dir)
est = np.load(out / "centerline_local.npy") + np.load(out / "offset.npy")
cols = tuple(int(c) for c in a.cols.split(","))
ref = np.loadtxt(a.reference, delimiter=",", skiprows=a.skip, usecols=cols)
m = centerline_error(est, ref)
try:
    rev = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain", "src", "scripts"], text=True).strip())
except Exception:
    rev, dirty = "unknown", None
summary = json.loads((out / "summary.json").read_text()) if (out / "summary.json").exists() else {}
report = {"code_revision": rev, "uncommitted_code_changes": dirty, "reference_file": str(a.reference),
          "reference_points": int(len(ref)), "estimate_stations": int(len(est)), "run_summary": summary,
          "metrics": {k: round(v, 3) for k, v in m.items()}, "note": a.note}
(out / "comparison.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
