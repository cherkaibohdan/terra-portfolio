"""End-to-end test on a synthetic cave with known ground truth.

usage: .venv/bin/python scripts/run_synthetic.py [length_m] [voxel]
"""
import sys, time, json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from cavemap.synthetic import make_cave
from cavemap.io import voxel_downsample, save_points
from cavemap.centerline import extract_centerline
from cavemap.sections import cross_sections, plan_walls
from cavemap.export import stations_csv, survex, svg_plan
from cavemap.evaluate import centerline_error, dimension_error

length = float(sys.argv[1]) if len(sys.argv) > 1 else 120.0
voxel = float(sys.argv[2]) if len(sys.argv) > 2 else 0.4
out = Path("data/processed/synthetic"); out.mkdir(parents=True, exist_ok=True)

t0 = time.time()
cave = make_cave(length_m=length, n_points=400_000, seed=1)
pts = cave.points
save_points(out / "synthetic_cave.ply", pts)
print(f"generated {len(pts):,} points, true length {np.linalg.norm(np.diff(cave.centerline,axis=0),axis=1).sum():.1f} m  ({time.time()-t0:.1f}s)")

t1 = time.time()
ds = voxel_downsample(pts, 0.1)
cl = extract_centerline(ds, voxel=voxel, station_spacing=5.0)
main = cl.paths[0]
print(f"centerline: {len(cl.paths)} path(s), main path {len(main)} stations  ({time.time()-t1:.1f}s)")

t2 = time.time()
secs = cross_sections(pts, main, slab=0.3)
left, right = plan_walls(secs)
print(f"cross-sections: {len(secs)}  ({time.time()-t2:.1f}s)")

stations_csv(out / "stations.csv", main, secs)
survex(out / "synthetic.svx", main, secs, name="synthetic")
svg_plan(out / "plan.svg", main, left, right, secs)

m = centerline_error(main, cave.centerline)
centers = np.array([s.center for s in secs])
w = dimension_error(centers, np.array([s.width for s in secs]), cave.centerline, cave.widths)
h = dimension_error(centers, np.array([s.height for s in secs]), cave.centerline, cave.heights)
report = {"centerline": m, "width": w, "height": h, "total_seconds": round(time.time() - t0, 1),
          "scope": "synthetic single passage only", "navigation": "not_validated",
          "centerline_diagnostics": getattr(cl, 'diagnostics', {}),
          "warnings": getattr(cl, 'warnings', []),
          "sections_with_supported_area": sum(s.area is not None for s in secs)}
(out / "metrics.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))

# Figure: plan view truth vs estimate
fig, ax = plt.subplots(1, 2, figsize=(14, 6))
sub = pts[np.random.default_rng(0).choice(len(pts), 60_000, replace=False)]
ax[0].scatter(sub[:, 0], sub[:, 1], s=0.2, c="#bbb")
ax[0].plot(cave.centerline[:, 0], cave.centerline[:, 1], "g-", lw=2, label="true centerline")
ax[0].plot(main[:, 0], main[:, 1], "r--", lw=1.5, label="extracted")
ax[0].plot(left[:, 0], left[:, 1], "k-", lw=1); ax[0].plot(right[:, 0], right[:, 1], "k-", lw=1, label="walls")
ax[0].set_aspect("equal"); ax[0].legend(); ax[0].set_title("Plan view")
ax[1].plot(cave.widths, "g-", label="true width"); ax[1].plot(cave.heights, "g--", label="true height")
ax[1].set_title("Passage dimensions along centerline (true), estimated marked")
from scipy.spatial import cKDTree
idx = cKDTree(cave.centerline).query(centers)[1]
ax[1].plot(idx, [s.width for s in secs], "ro", ms=3, label="est width"); ax[1].plot(idx, [s.height for s in secs], "r^", ms=3, label="est height")
ax[1].legend(); ax[1].set_xlabel("centerline sample"); ax[1].set_ylabel("m")
fig.tight_layout(); fig.savefig(out / "overview.png", dpi=110)
print("wrote", out)
