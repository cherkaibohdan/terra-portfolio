"""Do the candidate breakdown/rubble symbols land where the hand-drawn map shows rocks?

usage: .venv/bin/python scripts/eval_symbols_vs_map.py [--only key1,key2] [--grid 1.0] [--out data/processed/map_eval_fast]
                                                        [--detector points|mesh]
--detector points: cavemap.symbols.detect_symbols on the cached point cloud (breakdown + rubble).
--detector mesh:   cavemap.mesh_symbols.detect_mesh_candidates exactly as draft.build_mesh_draft calls it
                   (breakdown + rubble features), with the plan fitted from that run's own sampled points.

For each scan: fit the plan draft to its map exactly as eval_vs_map.py does (scale bar, fitted rotation and
translation), then place the candidate symbols from cavemap.symbols.detect_symbols with the same transform.
Map rocks = closed ink outlines inside the drawn passage (0.01-1.5 m2 in plan), ignoring a wall margin.
Scoring on a square grid (default 1 m) over passage cells both the map and the placed draft cover:
  precision = rock-candidate cells that the map also marks with rocks
  recall    = map rock cells that received a candidate
  base_rate = share of compared cells with map rocks (what precision a random guess would get)
Precision well above base_rate means the candidates carry information. Closed loops that are not rocks (numbers in
circles, pit symbols) count as map rocks; expect some noise. Outputs name caves: keep them private.
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src")); sys.path.insert(0, str(ROOT / "scripts"))
import numpy as np
from PIL import Image
from scipy import ndimage as ndi
from eval_vs_map import map_mask, rasterize, fit, best_shift, disk
from cavemap.outline import plan_outlines
from cavemap.symbols import detect_symbols
from cavemap.io import voxel_downsample


def mesh_run(scan_path, cfg=None, prominence=None):
    """Replicates draft.build_mesh_draft up to candidate detection (default DraftConfig, no controls)."""
    from cavemap.draft import DraftConfig
    from cavemap.mesh_geometry import load_mesh, mesh_from_arrays, classify_surfaces, sample_mesh_surface
    from cavemap.mesh_symbols import detect_mesh_candidates
    cfg = cfg or DraftConfig()
    if prominence is not None:
        from dataclasses import replace
        cfg = replace(cfg, candidate_prominence=prominence)
    mesh = load_mesh(scan_path, y_up=cfg.y_up)
    v = mesh.vertices * cfg.unit_scale
    mesh = mesh_from_arrays(v - v.min(0), mesh.faces)
    surfaces = classify_surfaces(mesh)
    count = min(max(10_000, int(np.ceil(mesh.face_areas.sum() * cfg.sample_density))), cfg.max_samples)
    points, face_ids = sample_mesh_surface(mesh, count, seed=cfg.seed)
    op = voxel_downsample(points, min(0.05, cfg.cell / 2))
    po = plan_outlines(op, cell=cfg.cell)
    cand = detect_mesh_candidates(mesh, surfaces, points, face_ids, cell=cfg.candidate_cell,
                                  prominence=cfg.candidate_prominence, background_window=cfg.candidate_window,
                                  max_grid_cells=cfg.max_grid_cells)
    cents = [np.asarray(f.points)[:, :2].mean(0) for f in cand.features if f.kind in ("breakdown", "rubble")]
    return po, cents


def to_map_px(P, polys, ppm, angle, mirror, k, dshape, pad=4):
    """Metres -> (row, col) in the map crop, using the frame rasterize() built for `polys`."""
    a = np.deg2rad(angle); R = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
    def tf(Q):
        Q = np.asarray(Q, float)[:, :2].copy()
        if mirror:
            Q[:, 0] = -Q[:, 0]
        return Q @ R.T * ppm
    allp = np.vstack([tf(Q) for Q in polys]); lo = allp.min(0) - pad; hi = allp.max(0) + pad
    H = int((hi - lo)[1]) + 1
    q = tf(P) - lo
    return np.column_stack([H - 1 - q[:, 1] + k[0] - dshape[0], q[:, 0] + k[1] - dshape[1]])


def _pointmask(pts, shape):
    m = np.zeros(shape, bool)
    if len(pts):
        ij = np.clip(np.round(np.asarray(pts)).astype(int), 0, np.array(shape) - 1)
        m[ij[:, 0], ij[:, 1]] = True
    return m


def map_rocks(img_path, crop, exclude, M, ppm, ink=128, margin_m=0.15):
    g = np.asarray(Image.open(img_path).convert("L")).astype(np.uint8).copy()
    for x0, y0, x1, y1 in exclude:
        g[y0:y1, x0:x1] = 255
    x0, y0, x1, y1 = crop
    inkm = g[y0:y1, x0:x1] < ink
    holes = ndi.binary_fill_holes(inkm) & ~inkm
    inner = ndi.binary_erosion(M, disk(max(1, int(margin_m * ppm))))
    lab, n = ndi.label(holes)
    if n == 0:
        return np.zeros((0, 2))
    area = ndi.sum(holes, lab, range(1, n + 1)) / ppm ** 2
    cen = np.array(ndi.center_of_mass(holes, lab, range(1, n + 1)))
    ok = (area >= 0.01) & (area <= 1.5)
    ci = np.clip(np.round(cen).astype(int), 0, np.array(M.shape) - 1)
    ok &= inner[ci[:, 0], ci[:, 1]]
    return cen[ok]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "data/private/maps/maps.json"))
    ap.add_argument("--out", default=str(ROOT / "data/processed/map_eval_fast"))
    ap.add_argument("--only", default=None)
    ap.add_argument("--grid", type=float, default=1.0)
    ap.add_argument("--prominence", type=float, default=None, help="mesh detector relief threshold (m); default DraftConfig")
    ap.add_argument("--zone", type=float, default=0.5, help="rock zone radius in metres")
    ap.add_argument("--detector", default="points", choices=["points", "mesh"])
    ap.add_argument("--scans", default=str(ROOT / "data/private/ian/scans"))
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text()); out = Path(a.out)
    keys = [k for k in cfg if not k.startswith("_") and (not a.only or k in a.only.split(","))]
    res = {}
    for key in keys:
        c = cfg[key]; ppm = c["px_per_m"]
        M = map_mask(Path(a.config).parent / c["image"], c["crop"], c["exclude"])
        rocks = map_rocks(Path(a.config).parent / c["image"], c["crop"], c["exclude"], M, ppm)
        g = max(1, int(round(a.grid * ppm)))
        gshape = (M.shape[0] // g + 1, M.shape[1] // g + 1)
        cell = lambda rc: tuple(np.clip((np.asarray(rc) // g).astype(int), 0, np.array(gshape) - 1).T)
        map_cells = np.zeros(gshape, bool)
        if len(rocks):
            map_cells[cell(rocks)] = True
        for scan in c["scans"]:
            if a.detector == "mesh":
                po, cents = mesh_run(Path(a.scans) / scan, prominence=a.prominence)
            else:
                p = np.load(out / (Path(scan).stem + "_ds05.npy"))
                po = plan_outlines(p, cell=0.1)
            polys = po.walls or po.extent
            met, pose, _, _ = fit(M, polys, ppm)
            if pose["mirror"] or not po.walls:
                continue  # unplaced scan, or vertical pit whose plan symbols are suppressed downstream
            D = rasterize(polys, ppm, pose["angle_deg"], False)
            _, k, _ = best_shift(M, D)
            if a.detector == "points":
                sym = detect_symbols(p, po)
                cents = [np.mean(R, axis=0) for R in sym.breakdown + sym.rubble]
            draft_cells = np.zeros(gshape, bool); inside = np.zeros(0, bool); rc = np.zeros((0, 2))
            if cents:
                rc = to_map_px(np.array(cents), polys, ppm, pose["angle_deg"], False, k, D.shape)
                inside = (rc[:, 0] >= 0) & (rc[:, 1] >= 0) & (rc[:, 0] < M.shape[0]) & (rc[:, 1] < M.shape[1])
                if inside.any():
                    draft_cells[cell(rc[inside])] = True
            # compare only grid cells where both the drawn passage and the placed draft have coverage
            Dp = np.zeros(M.shape, bool)
            ph, pw = D.shape
            r0, c0 = k[0] - ph, k[1] - pw
            rs, cs = max(0, r0), max(0, c0)
            re, ce = min(M.shape[0], r0 + ph), min(M.shape[1], c0 + pw)
            if re > rs and ce > cs:
                Dp[rs:re, cs:ce] = D[rs - r0:re - r0, cs - c0:ce - c0]
            both = M & Dp
            cov = np.zeros(gshape); np.add.at(cov, cell(np.argwhere(both)), 1)
            comp = cov >= 0.3 * g * g
            tp = int((comp & map_cells & draft_cells).sum()); fp = int((comp & ~map_cells & draft_cells).sum())
            fn = int((comp & map_cells & ~draft_cells).sum())
            # zone level: rock zone = within zone_m of a drawn rock, inside `both` (drawn passage and placed draft)
            zr = a.zone * ppm
            zone = lambda pts: (ndi.distance_transform_edt(~_pointmask(pts, M.shape)) <= zr) & both
            mz = zone(rocks)
            cp = rc[inside] if cents and inside.any() else np.zeros((0, 2))
            cp = cp[both[np.clip(cp[:, 0].astype(int), 0, M.shape[0] - 1), np.clip(cp[:, 1].astype(int), 0, M.shape[1] - 1)]]
            # hit rate: share of candidates inside a drawn-rock zone, against that zone's share of the compared
            # passage (what uniformly random candidates would score in expectation; unaffected by clustering)
            ij = lambda q: (np.clip(q[:, 0].astype(int), 0, M.shape[0] - 1), np.clip(q[:, 1].astype(int), 0, M.shape[1] - 1))
            hit = float(mz[ij(cp)].mean()) if len(cp) else 0.0
            zone_share = float(mz.sum() / max(both.sum(), 1))
            # binomial tail for P(hits >= observed | p = zone_share); candidates treated as independent, so
            # clustered candidates make this optimistic
            from scipy.stats import binom
            n_c, h_c = len(cp), int(round(hit * len(cp)))
            p_val = float(binom.sf(h_c - 1, n_c, zone_share)) if n_c else None
            r = dict(cave=key, scan=scan, provenance=c["provenance"], detector=a.detector, prominence=a.prominence, grid_m=a.grid, compared_cells=int(comp.sum()),
                     map_rock_cells=int((comp & map_cells).sum()), draft_cells=int((comp & draft_cells).sum()),
                     precision=round(tp / max(tp + fp, 1), 3), recall=round(tp / max(tp + fn, 1), 3),
                     base_rate=round(float((comp & map_cells).sum() / max(comp.sum(), 1)), 3),
                     zone_m=a.zone, candidates=n_c, zone_hit_rate=round(hit, 3), zone_share=round(zone_share, 3),
                     zone_lift=round(hit / max(zone_share, 1e-9), 2), p_value=round(p_val, 4) if p_val is not None else None)
            res[f"{key}/{scan}"] = r; print(json.dumps(r), flush=True)
    (out / f"symbols_vs_map_{a.detector}_{a.prominence}_{a.grid}.json").write_text(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
