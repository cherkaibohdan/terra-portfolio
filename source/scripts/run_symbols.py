"""Automatic candidate cave-map draft (walls + symbols) from a scan.
usage: .venv/bin/python scripts/run_symbols.py <scan> <out_dir> [--name x]"""
import sys, json, argparse, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import matplotlib
matplotlib.use("Agg"); import matplotlib.pyplot as plt
from cavemap.io import load_points, voxel_downsample
from cavemap.outline import plan_outlines
from cavemap.symbols import detect_symbols, draw_map
ap = argparse.ArgumentParser(); ap.add_argument("scan"); ap.add_argument("out"); ap.add_argument("--name", default="scan")
a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
t = time.time(); p = load_points(a.scan); p -= p.min(0); p = voxel_downsample(p, 0.05)
po = plan_outlines(p, cell=0.1); sym = detect_symbols(p, po)
st = {**po.stats, **sym.stats, "seconds": round(time.time() - t, 1)}
(out / "symbols_stats.json").write_text(json.dumps(st, indent=2)); print(json.dumps(st))
fig, ax = plt.subplots(figsize=(9, 9), dpi=120); draw_map(ax, po, sym); ax.set_aspect("equal"); ax.axis("off")
fig.savefig(out / "draft_map.png", bbox_inches="tight", facecolor="white")
