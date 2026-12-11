"""Run the pipeline on a real point cloud (no ground truth).

usage: .venv/bin/python scripts/run_cloud.py <cloud> <out_dir> [--voxel 0.4] [--spacing 5] [--max-points 8000000] [--name scan]
"""
import sys, time, json, argparse, re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from cavemap.io import load_points, voxel_downsample, save_points
from cavemap.centerline import extract_centerline
from cavemap.sections import cross_sections, plan_walls
from cavemap.export import stations_csv, survex, svg_plan
from cavemap.mesh_registration import fit_controls, read_controls
from cavemap.validation import pipeline_fingerprint

ap = argparse.ArgumentParser()
ap.add_argument("cloud"); ap.add_argument("out")
ap.add_argument("--voxel", type=float, default=0.4)
ap.add_argument("--spacing", type=float, default=5.0)
ap.add_argument("--downsample", type=float, default=0.1)
ap.add_argument("--max-points", type=int, default=8_000_000)
ap.add_argument("--name", default="scan")
ap.add_argument("--paths", type=int, choices=(1,), default=1, help="single trunk draft only; complete network coverage is not validated")
ap.add_argument("--unit-scale", type=float, default=1.0, help="explicit conversion of source units to nominal metres")
ap.add_argument("--scale-confirmed", action="store_true", help="operator declaration of independently checked scale")
ap.add_argument("--controls", type=Path, help="terra-controls-1 JSON in Z-up coordinates after unit scaling")
ap.add_argument("--fit-scale", action="store_true", help="fit a uniform scale using explicit controls")
ap.add_argument("--smooth", type=float, default=None, help="spline smoothing; default adapts to passage width")
a = ap.parse_args()
out = Path(a.out)
if out.exists() or out.is_symlink():
    ap.error('Output path already exists; choose a new run directory to avoid stale or mixed artifacts')
if not re.fullmatch(r'[A-Za-z0-9_-]+', a.name):
    ap.error('--name must contain only letters, digits, underscores or hyphens')
for parameter in ('voxel', 'spacing', 'downsample', 'unit_scale'):
    if not np.isfinite(getattr(a, parameter)) or getattr(a, parameter) <= 0:
        ap.error(f'--{parameter} must be finite and positive')
if a.fit_scale and a.controls is None:
    ap.error('--fit-scale requires --controls')
try:
    registration = fit_controls(read_controls(a.controls), allow_scale=a.fit_scale) if a.controls else None
    if registration and registration.report['validation']['status'] == 'failed':
        ap.error('Control validation failed; output withheld. ' + ' '.join(registration.report['validation']['reasons']))
except (ValueError, OSError) as error:
    ap.error(str(error))

t0 = time.time()
pts = load_points(a.cloud, max_points=a.max_points) * a.unit_scale
if registration is not None:
    pts = registration.transform.apply(pts)
ext = pts.max(axis=0) - pts.min(axis=0)
print(f"loaded {len(pts):,} pts; extent {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} m  ({time.time()-t0:.1f}s)")
# work in a local frame to keep numbers small; remember the offset for export
offset = pts.min(axis=0)
pts = pts - offset

t1 = time.time()
ds = voxel_downsample(pts, a.downsample)
print(f"downsampled to {len(ds):,} pts at {a.downsample} m  ({time.time()-t1:.1f}s)")

t2 = time.time()
cl = extract_centerline(ds, voxel=a.voxel, station_spacing=a.spacing, n_paths=a.paths, smooth=a.smooth)
if not cl.paths:
    ap.error('No supported centerline path extracted; no map exported')
if cl.diagnostics.get('smoothed_segments_outside_volume', 0):
    ap.error('Smoothed centerline crosses unsupported volume cells; output withheld. '
             'Inspect or crop the scan and reassess voxel size before retrying.')
main = cl.paths[0]
L = np.linalg.norm(np.diff(main, axis=0), axis=1).sum()
print(f"centerline: {len(cl.paths)} path(s); main {len(main)} stations, {L:.1f} m; skeleton graph {cl.graph.number_of_nodes()} nodes  ({time.time()-t2:.1f}s)")

t3 = time.time()
secs = cross_sections(ds, main, slab=max(0.3, 3 * a.downsample))
left, right = plan_walls(secs)
print(f"cross-sections: {len(secs)}  ({time.time()-t3:.1f}s)")

out.mkdir(parents=True, exist_ok=False)
stations_csv(out / "stations.csv", main + offset, secs)
survex(out / f"{a.name}.svx", main + offset, secs, name=a.name)
svg_plan(out / "plan.svg", main, left, right, secs)
np.save(out / "centerline_local.npy", main); np.save(out / "offset.npy", offset)

def dimension_summary(values):
    if not values:
        return {"min": None, "median": None, "max": None}
    return {"min": round(float(min(values)), 2), "median": round(float(np.median(values)), 2),
            "max": round(float(max(values)), 2)}

areas = [s.area for s in secs if s.area is not None]
summary = {
    "status": "draft_requires_review", "navigation": "not_validated",
    "scope": "single inferred trunk; branches and route connectivity are not validated",
    "physical_scale_verified": a.scale_confirmed,
    "unit_scale": a.unit_scale,
    "local_offset": offset.tolist(),
    "registration": registration.report if registration else None,
    "centerline_diagnostics": getattr(cl, 'diagnostics', {}),
    "pipeline_sha256": pipeline_fingerprint(),
    "missing_section_stations": sorted(set(range(len(main))) - {s.station for s in secs}),
    "area_available_count": len(areas),
    "warnings": getattr(cl, 'warnings', []) + ["Draft geometry is not independent survey evidence.",
                 "Section dimensions are observed extents, not certified minimum clearance.",
                 "Unmeasured geometry and changes since scanning require field verification."],
    "points_loaded": int(len(pts)), "extent_m": ext.round(1).tolist(),
    "centerline_length_m": round(float(L), 1), "stations": int(len(main)),
    "sections": len(secs),
    "width_m": dimension_summary([s.width for s in secs]),
    "height_m": dimension_summary([s.height for s in secs]),
    "area_m2_median": round(float(np.median(areas)), 2) if areas else None,
    "total_seconds": round(time.time() - t0, 1),
}
(out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False))
print(json.dumps(summary, indent=2, allow_nan=False))

fig, ax = plt.subplots(2, 2, figsize=(16, 11))
sub = ds[np.random.default_rng(0).choice(len(ds), min(150_000, len(ds)), replace=False)]
ax[0, 0].scatter(sub[:, 0], sub[:, 1], s=0.1, c=sub[:, 2], cmap="viridis")
ax[0, 0].plot(main[:, 0], main[:, 1], "r-", lw=1.5, label="centerline")
ax[0, 0].plot(left[:, 0], left[:, 1], "k-", lw=1); ax[0, 0].plot(right[:, 0], right[:, 1], "k-", lw=1, label="walls")
for i in range(0, len(main), 5):
    ax[0, 0].annotate(str(i), main[i, :2], fontsize=7, color="red")
ax[0, 0].set_aspect("equal"); ax[0, 0].legend(); ax[0, 0].set_title("Plan view (color = elevation)")
# skeleton graph
for u, v in cl.graph.edges:
    p, q = cl.graph.nodes[u]["xyz"], cl.graph.nodes[v]["xyz"]
    ax[0, 1].plot([p[0], q[0]], [p[1], q[1]], "b-", lw=0.5)
ax[0, 1].plot(main[:, 0], main[:, 1], "r-", lw=1.5); ax[0, 1].set_aspect("equal"); ax[0, 1].set_title("Skeleton graph (blue) and chosen path (red)")
# profile
d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(main, axis=0), axis=1))])
ax[1, 0].plot(d, main[:, 2], "r-", label="centerline z")
sd = {s.station: s for s in secs}
ax[1, 0].plot([d[i] for i in sd], [main[i, 2] + sd[i].floor for i in sd], "k-", lw=0.8, label="floor")
ax[1, 0].plot([d[i] for i in sd], [main[i, 2] + sd[i].ceiling for i in sd], "k-", lw=0.8, label="ceiling")
ax[1, 0].set_xlabel("distance along centerline (m)"); ax[1, 0].set_ylabel("z (m)"); ax[1, 0].legend(); ax[1, 0].set_title("Extended profile")
# a few cross-sections
pick = [s for s in secs if s.station % max(1, len(main) // 6) == 0][:6]
for k, s in enumerate(pick):
    ax[1, 1].scatter(s.local2d[:, 0] + k * 25, s.local2d[:, 1], s=0.5)
    ax[1, 1].text(k * 25, s.ceiling + 1, f"st {s.station}\n{s.width:.1f}w {s.height:.1f}h", ha="center", fontsize=8)
ax[1, 1].set_aspect("equal"); ax[1, 1].set_title("Sample cross-sections (looking along passage)")
fig.suptitle(f"UNVALIDATED TRUNK DRAFT | {a.name}: {L:.0f} m centerline, {len(secs)} sections, {summary['total_seconds']} s")
fig.tight_layout(); fig.savefig(out / "overview.png", dpi=100)
print("wrote", out)
