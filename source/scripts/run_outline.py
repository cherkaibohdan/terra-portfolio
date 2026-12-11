"""Room/plan outline mode. usage: .venv/bin/python scripts/run_outline.py <cloud_or_mesh> <out_dir> [--cell 0.1] [--name x]"""
import sys, json, argparse, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np, matplotlib
matplotlib.use("Agg"); import matplotlib.pyplot as plt
from cavemap.io import load_points, voxel_downsample
from cavemap.outline import plan_outlines, outlines_svg
ap = argparse.ArgumentParser(); ap.add_argument("cloud"); ap.add_argument("out")
ap.add_argument("--cell", type=float, default=0.1); ap.add_argument("--name", default="scan")
a = ap.parse_args(); out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
t0 = time.time(); p = load_points(a.cloud, max_points=6_000_000); off = p.min(0); p = p - off
p = voxel_downsample(p, a.cell / 2)
po = plan_outlines(p, cell=a.cell)
outlines_svg(out / "plan_outlines.svg", po, title=a.name)
po.stats["seconds"] = round(time.time() - t0, 1); po.stats["walls_polys"] = len(po.walls); po.stats["points"] = int(len(p))
(out / "outline_stats.json").write_text(json.dumps(po.stats, indent=2)); print(json.dumps(po.stats))
fig, ax = plt.subplots(figsize=(9, 9))
sub = p[np.random.default_rng(0).choice(len(p), min(80000, len(p)), replace=False)]
ax.scatter(sub[:, 0], sub[:, 1], s=0.1, c="#9cc", zorder=1)
for P in po.extent: ax.plot(*P.T, color="#777", ls="--", lw=1)
for P in po.low_zones: ax.fill(*P.T, color="#d6336c", alpha=0.18)
for P in po.open_zones: ax.fill(*P.T, color="#f5b700", alpha=0.18)
for P in po.walls: ax.plot(*P.T, color="k", lw=1.8)
ax.set_aspect("equal"); ax.set_title(f"{a.name}: walls (black), max extent (dashed), crawl <1 m (pink), no roof seen (amber)")
fig.tight_layout(); fig.savefig(out / "plan_outlines.png", dpi=90)
