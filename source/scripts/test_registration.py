"""Registration test on synthetic data: perturb a cloud with a known similarity transform, then recover it
(a) from 4 matched stations with noise, (b) from centerline geometry only. Reports residuals."""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from cavemap.synthetic import make_cave
from cavemap.io import voxel_downsample
from cavemap.centerline import extract_centerline
from cavemap.register import umeyama, icp_polyline, Transform
from cavemap.evaluate import centerline_error

rng = np.random.default_rng(3)
cave = make_cave(length_m=150, n_points=300_000, seed=2)
truth_cl = cave.centerline

# "survey": 6 stations along the true centerline, with 5 cm survey noise
st_idx = np.linspace(0, len(truth_cl) - 1, 6).astype(int)
survey = truth_cl[st_idx] + rng.normal(0, 0.05, (6, 3))

# perturb the scan: yaw 37 deg, tilt 2 deg, scale 1.03 (phone-like), offset
yaw, tilt = np.radians(37), np.radians(2)
Rz = np.array([[np.cos(yaw), -np.sin(yaw), 0], [np.sin(yaw), np.cos(yaw), 0], [0, 0, 1]])
Rx = np.array([[1, 0, 0], [0, np.cos(tilt), -np.sin(tilt)], [0, np.sin(tilt), np.cos(tilt)]])
R = Rz @ Rx; s = 1.03; t = np.array([512.0, -230.0, 41.0])
scan = s * (cave.points @ R.T) + t
scan_stations = s * (truth_cl[st_idx] @ R.T) + t + rng.normal(0, 0.10, (6, 3))  # user clicks, 10 cm noise

# (a) station-based
T = umeyama(scan_stations, survey, with_scale=True)
print("STATION-BASED:", json.dumps(T.report()))
reg = T.apply(scan)
cl = extract_centerline(voxel_downsample(reg, 0.1), voxel=0.4, station_spacing=5.0)
m = centerline_error(cl.paths[0], truth_cl)
print("  centerline vs truth after registration:", {k: round(v, 2) for k, v in m.items()})
print("  true scale 1.03, recovered", round(T.s, 4), "| true yaw 37, recovered", round(T.report()["yaw_deg"], 2))

# (b) geometry-only: extract centerline in scan frame, ICP to a "survey centerline" (truth here)
cl_scan = extract_centerline(voxel_downsample(scan, 0.1), voxel=0.4, station_spacing=5.0)
T2 = icp_polyline(cl_scan.paths[0], truth_cl, with_scale=True)
print("GEOMETRY-ONLY ICP:", json.dumps({k: v for k, v in T2.report().items() if k != 'residuals_m'}))
m2 = centerline_error(T2.apply(cl_scan.paths[0]), truth_cl)
print("  centerline vs truth after ICP:", {k: round(v, 2) for k, v in m2.items()})
