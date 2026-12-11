"""Before/after evaluation of plan outlines on real scans (private data; outputs stay in data/processed).

usage: .venv/bin/python scripts/eval_outlines.py [--scans DIR] [--before-ref main] [--out data/processed/outline_eval]

For each scan: load (mesh sampled, Y-up -> Z-up), subtract min, voxel-downsample to 0.05 m (cached as .npy
under the out dir), then run plan_outlines from --before-ref (via `git show`) and from the working tree.
Reports wall area, wall polygon count and runtime at cell 0.10, and the wall-area spread across cells
0.08/0.10/0.12 (stability). Writes a side-by-side contact sheet PNG, table.md and results.json.
Scan names are private: never copy these outputs into the repo.
"""
import argparse, importlib.util, json, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import numpy as np, matplotlib
matplotlib.use("Agg"); import matplotlib.pyplot as plt
from cavemap.io import load_points, voxel_downsample
from cavemap import outline as after_mod

CELLS = (0.08, 0.10, 0.12)
DEFAULT_SCANS = ROOT.parent.parent.parent / "data/private/ian/scans" if ".claude" in ROOT.parts else ROOT / "data/private/ian/scans"


def load_before(ref, out):
    src = subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:src/cavemap/outline.py"], check=True,
                         capture_output=True, text=True).stdout
    f = out / "outline_before.py"; f.write_text(src)
    spec = importlib.util.spec_from_file_location("outline_before", f)
    m = importlib.util.module_from_spec(spec); sys.modules["outline_before"] = m; spec.loader.exec_module(m)
    return m


def cloud(glb, cache):
    c = cache / f"{glb.stem}.npy"
    if c.exists():
        return np.load(c).astype(float)
    p = load_points(glb, max_points=6_000_000); p = p - p.min(0); p = voxel_downsample(p, 0.05)
    np.save(c, p.astype(np.float32)); return p


def run(mod, p, cell):
    t = time.time(); po = mod.plan_outlines(p, cell=cell); return po, time.time() - t


def spread(areas):
    a = np.array(areas, float)
    return float((a.max() - a.min()) / a.mean() * 100) if a.mean() > 0 else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scans", default=str(DEFAULT_SCANS)); ap.add_argument("--before-ref", default="main")
    ap.add_argument("--out", default=str(ROOT / "data/processed/outline_eval"))
    a = ap.parse_args()
    out = Path(a.out); cache = out / "cache"; cache.mkdir(parents=True, exist_ok=True)
    before = load_before(a.before_ref, out)
    scans = sorted(Path(a.scans).glob("*.glb"))
    rows, figs = [], []
    for g in scans:
        p = cloud(g, cache)
        r = {"scan": g.stem, "points": len(p)}
        for tag, mod in (("before", before), ("after", after_mod)):
            areas = {}
            for c in CELLS:
                po, dt = run(mod, p, c)
                areas[c] = po.stats["wall_area_m2"]
                if c == 0.10:
                    r[f"{tag}_area"] = po.stats["wall_area_m2"]; r[f"{tag}_polys"] = len(po.walls)
                    r[f"{tag}_sec"] = round(dt, 2); r[f"{tag}_note"] = po.stats.get("vertical", "")
                    r[f"{tag}_headroom"] = po.stats.get("median_passage_headroom_m")
                    figs.append((g.stem, tag, po, p))
            r[f"{tag}_areas_by_cell"] = areas
            r[f"{tag}_spread_pct"] = round(spread(list(areas.values())), 1)
        r["change_pct"] = round((r["after_area"] - r["before_area"]) / r["before_area"] * 100, 1) if r["before_area"] else None
        rows.append(r); print(json.dumps(r), flush=True)

    (out / "results.json").write_text(json.dumps(rows, indent=2))
    hdr = "| scan | before m2 | after m2 | change | polys b/a | sec b/a | spread b/a (cells .08-.12) | note |\n|---|---|---|---|---|---|---|---|\n"
    body = "".join(f"| {r['scan']} | {r['before_area']} | {r['after_area']} | {r['change_pct']}% | {r['before_polys']}/{r['after_polys']} | "
                   f"{r['before_sec']}/{r['after_sec']} | {r['before_spread_pct']}%/{r['after_spread_pct']}% | {r['after_note']} |\n" for r in rows)
    (out / "table.md").write_text(hdr + body); print(hdr + body)

    n = len(scans)
    fig, axs = plt.subplots(n, 2, figsize=(12, 5.2 * n))
    axs = np.atleast_2d(axs)
    rng = np.random.default_rng(0)
    for k, (name, tag, po, p) in enumerate(figs):
        ax = axs[k // 2, k % 2]
        sub = p[rng.choice(len(p), min(40000, len(p)), replace=False)]
        ax.scatter(sub[:, 0], sub[:, 1], s=0.1, c="#9cc", zorder=1)
        for P in po.extent: ax.plot(*P.T, color="#777", ls="--", lw=0.8)
        for P in po.low_zones: ax.fill(*P.T, color="#d6336c", alpha=0.15)
        for P in po.walls: ax.plot(*P.T, color="k", lw=1.6)
        note = po.stats.get("vertical", "")
        ax.set_title(f"{name} [{tag}] walls {po.stats['wall_area_m2']} m2, {len(po.walls)} poly {note}", fontsize=9)
        ax.set_aspect("equal")
    fig.tight_layout(); fig.savefig(out / "contact_sheet.png", dpi=70)
    print("contact sheet:", out / "contact_sheet.png")


if __name__ == "__main__":
    main()
