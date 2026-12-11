"""Build the offline demo dataset for the LiDAR lead review prototype.

Downloads one small bare-earth elevation tile from the public USGS 3DEP
ImageServer and stores it inside the app, together with a demo property
boundary. The demo lets the review workflow be shown, and tested, when the
network or the 3DEP service is unavailable.

The demo tile is an arbitrary block of public Texas Hill Country terrain used
because it contains plenty of closed depressions. It is sample data: it is not
one of Ian's caves, it is not a customer property, and no cave location is
recorded in it.

    python scripts/build_lead_review_demo.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from cavemap.leads.dem import fetch_dem, load_dem, save_dem  # noqa: E402
from cavemap.leads.depressions import DetectionParams, detect_depressions  # noqa: E402
from cavemap.leads.geo import BBox, close_ring, polygon_area_m2  # noqa: E402

DEMO_DIR = REPO_ROOT / "apps" / "lead_review" / "demo"

# Sample area: public terrain west of Johnson City, Texas. Chosen for karst-like
# relief, not because anything is known to be there.
DEMO_BBOX = BBox(-98.3150, 30.1950, -98.2850, 30.2200)

# Demo property inside that tile, inset so depression rims stay inside the DEM.
DEMO_BOUNDARY = [
    (-98.3140, 30.1962),
    (-98.2868, 30.1958),
    (-98.2862, 30.2140),
    (-98.2980, 30.2188),
    (-98.3138, 30.2150),
]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cell-m", type=float, default=3.0)
    parser.add_argument("--max-pixels", type=int, default=800)
    args = parser.parse_args(argv)

    DEMO_DIR.mkdir(parents=True, exist_ok=True)
    dem_path = DEMO_DIR / "demo_property_dem.npz"

    print(f"requesting USGS 3DEP elevation for {DEMO_BBOX.as_tuple()} ...")
    grid = fetch_dem(DEMO_BBOX, cell_m=args.cell_m, max_pixels=args.max_pixels)
    save_dem(grid, dem_path)
    reloaded = load_dem(dem_path)
    print(
        f"  {reloaded.shape[0]}x{reloaded.shape[1]} cells at {reloaded.cell_m:.2f} m, "
        f"{dem_path.stat().st_size / 1024:.0f} KB, elevation {reloaded.stats()}"
    )

    boundary = close_ring(DEMO_BOUNDARY)
    # A slightly lower depth floor than the product default, so the demo has
    # enough leads to walk through a full review session.
    params = DetectionParams(min_depth_m=0.4)
    candidates = detect_depressions(reloaded, boundary, params)
    print(f"  demo detection: {len(candidates)} candidates inside the demo boundary")
    if candidates:
        top = candidates[0]
        print(
            f"  top lead: score {top.score}, depth {top.depth_m} m, area {top.area_m2} m2"
        )

    meta = {
        "name": "DEMO - Sample Ranch (demo data, not a real customer property)",
        "notes": (
            "Demo project built from one public USGS 3DEP tile in the Texas Hill Country. "
            "Sample data for testing and demonstration. Candidates are terrain depressions "
            "for human review, not verified cave entrances."
        ),
        "is_demo": True,
        "boundary": [[x, y] for x, y in boundary],
        "boundary_area_m2": round(polygon_area_m2(boundary), 1),
        "dem": {
            "file": dem_path.name,
            "bbox": list(reloaded.bbox.as_tuple()),
            "cell_m": round(reloaded.cell_m, 3),
            "rows": int(reloaded.shape[0]),
            "cols": int(reloaded.shape[1]),
            "source": reloaded.source,
            "fetched_at": reloaded.fetched_at,
        },
        "params": params.__dict__,
        "expected_candidates": len(candidates),
    }
    (DEMO_DIR / "demo_project.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"wrote {DEMO_DIR / 'demo_project.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
