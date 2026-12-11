"""Branching test: main passage plus a side passage joined at its midpoint. Checks that both survive,
that the junction is shared, and reports coverage of each true branch."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from cavemap.synthetic import make_cave
from cavemap.io import voxel_downsample
from cavemap.network import extract_network
from cavemap.export import survex_network
from cavemap.evaluate import centerline_error

main = make_cave(length_m=120, n_points=300_000, seed=1, wiggle=0.6)
side = make_cave(length_m=60, n_points=150_000, seed=7, wiggle=0.4)
# attach side passage at main's midpoint, rotated 70 degrees
mid = main.centerline[len(main.centerline) // 2]
th = np.radians(70); R = np.array([[np.cos(th), -np.sin(th), 0], [np.sin(th), np.cos(th), 0], [0, 0, 1]])
side_pts = (side.points - side.centerline[0]) @ R.T + mid
side_cl = (side.centerline - side.centerline[0]) @ R.T + mid
pts = np.vstack([main.points, side_pts])

out = Path("data/processed/synthetic_network"); out.mkdir(parents=True, exist_ok=True)
net = extract_network(voxel_downsample(pts, 0.1), voxel=0.4, station_spacing=5.0)
survex_network(out / "network.svx", net, name="synthetic_network")
print(f"branches: {len(net.branches)}, junctions: {len(net.junctions)}, total {net.total_length():.1f} m, pruned {net.dropped_m:.1f} m")
for b in net.branches:
    L = np.linalg.norm(np.diff(b.xyz, axis=0), axis=1).sum()
    print(f"  {b.name}: {b.start_key} -> {b.end_key}, {len(b.xyz)} stations, {L:.1f} m")
# coverage of each true line by the union of branches
branches = [b.xyz for b in net.branches]
for label, ref in (("main", main.centerline), ("side", side_cl)):
    m = centerline_error(branches, ref)
    print(f"  coverage of true {label} within 1 m: {m['ref_coverage_pct_within_1m']:.0f}%")
print("wrote", out / "network.svx")
