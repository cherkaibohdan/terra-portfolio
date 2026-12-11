"""Compare the public snapshot's source records and circles. Never modifies either DB."""
import argparse
from collections import Counter, defaultdict
from itertools import product
import json
import math
from pathlib import Path
import sqlite3


def open_public_db(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def cartesian(lat, lon):
    lat, lon = map(math.radians, (lat, lon))
    r = 6_371_008.8
    return (r * math.cos(lat) * math.cos(lon), r * math.cos(lat) * math.sin(lon),
            r * math.sin(lat))


def audit(directory):
    exact = defaultdict(list)
    adit_sources = Counter()
    named_adits = []
    nearby = Counter()
    cells = defaultdict(list)
    neighbors = list(product((-1, 0, 1), repeat=3))
    public_count = 0
    with open_public_db(directory / "catalog.sqlite3") as db:
        for identifier, source, category, kind, name, lat, lon in db.execute(
            "SELECT id,source,type,kind,name,lat,lng FROM catalog_underground ORDER BY id"
        ):
            public_count += 1
            name = (name or "").strip().casefold()
            exact[category, name, lat, lon].append((identifier, kind))
            if name == "adit":
                named_adits.append(identifier)
            if name or (kind or "").casefold() != "adit":
                continue
            adit_sources[source] += 1
            point = cartesian(lat, lon)
            cell = tuple(math.floor(axis / 25) for axis in point)
            for dx, dy, dz in neighbors:
                adjacent = cell[0] + dx, cell[1] + dy, cell[2] + dz
                for previous, previous_source in cells.get(adjacent, ()):
                    distance = math.dist(point, previous)
                    if distance <= 25:
                        band = "coincident" if distance == 0 else "within_10m" if distance <= 10 else "10_to_25m"
                        relation = "same_source" if source == previous_source else "different_sources"
                        nearby[band, relation] += 1
            cells[cell].append((point, source))
    candidates = [group for group in exact.values() if len(group) > 1]
    groups = defaultdict(list)
    count = 0
    with open_public_db(directory / "terra.sqlite3") as db:
        for identifier, document in db.execute("SELECT id,document FROM evidence_sites WHERE status='public' ORDER BY id"):
            count += 1
            circle = json.loads(document)
            key = tuple(circle[k] for k in ("kind", "lat", "lon", "radius_m"))
            groups[(circle["name"].strip().casefold(), *key)].append(identifier)
    return {
        "scope": "Guest-visible catalog and reviewed circles. A repeated name or nearby point is a review lead. Counts describe source records, not unique workings. No records are changed.",
        "catalog_records": public_count,
        "catalog_exact_match_rule": "Same broad type, trimmed case-insensitive name (including blank), and identical stored latitude and longitude. Subtype may differ. Other spellings and shifted positions can be missed.",
        "catalog_exact_groups": len(candidates),
        "catalog_records_in_groups": sum(map(len, candidates)),
        "catalog_groups_with_different_subtypes": sum(len({kind for _, kind in g}) > 1 for g in candidates),
        "generic_adit_label": {
            "unnamed_by_source": dict(adit_sources),
            "explicit_name_adit_ids": named_adits,
            "proximity_rule": "Distinct unordered pairs of unnamed adit records. Spherical distances, rounded Earth radius. Bands are disjoint: exactly coincident, greater than zero through 10 m, and greater than 10 through 25 m.",
            "nearby_pairs": {band: {rel: nearby[band, rel] for rel in ("same_source", "different_sources")}
                             for band in ("coincident", "within_10m", "10_to_25m")},
        },
        "reviewed_circles": count,
        "circle_exact_match_rule": "Same trimmed case-insensitive name, kind, center coordinates, and radius. Different cave names can legitimately share a town-level center.",
        "circle_exact_match_groups": [g for g in groups.values() if len(g) > 1],
        "catalog_exact_match_source_ids": [[identifier for identifier, _ in g] for g in candidates],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_db_directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit(args.public_db_directory), indent=2) + "\n", encoding="utf-8")
