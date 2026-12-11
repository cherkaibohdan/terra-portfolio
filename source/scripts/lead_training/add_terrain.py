"""Add terrain-position features (cavemap.leads.ranking.terrain_stats) to a labelled dip dataset.

Reads each square's elevation grid from the private server the dataset builder ran, so no new
downloads are needed. Writes dips_terrain.jsonl next to dips.jsonl.

    python scripts/lead_training/add_terrain.py --data data/private/training/va-pilot
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from cavemap.leads import ranking  # noqa: E402
from cavemap.leads.dem import load_dem  # noqa: E402
from cavemap.leads.depressions import depression_depth  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, type=Path)
    args = ap.parse_args(argv)

    db = sqlite3.connect(args.data / "server" / "leads.db")
    dem_of = {}
    for name, path in db.execute("SELECT name, dem_path FROM projects"):
        p = Path(path)
        if not p.is_absolute():  # stored relative to the repo the builder ran in
            p = args.data / "server" / "dem" / p.name
        dem_of[name] = p
    rows = [json.loads(l) for l in (args.data / "dips.jsonl").open()]
    by_sq = defaultdict(list)
    for r in rows:
        by_sq[r["square"]].append(r)
    missing = 0
    for sq, items in by_sq.items():
        path = dem_of.get(sq)
        if path is None or not path.exists():
            missing += len(items)
            continue
        grid = load_dem(path)
        stats = ranking.terrain_stats(grid, depression_depth(grid.elev), [(r["lon"], r["lat"]) for r in items])
        for r, s in zip(items, stats):
            r.update(s)
    with (args.data / "dips_terrain.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    print(f"{len(rows)} dips in {len(by_sq)} squares; {missing} without an elevation grid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
