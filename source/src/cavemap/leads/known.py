"""Does the detector find the caves the explorer already knows about?

This is the first honest accuracy number available before anyone walks a new
lead: for each confirmed cave the user imported, is there a detector pin
nearby, and how high did the detector rank it?
"""

from __future__ import annotations

import math
from typing import Dict, List, Sequence


def _metres(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    dy = (lat2 - lat1) * 111_320.0
    dx = (lon2 - lon1) * 111_320.0 * math.cos(math.radians((lat1 + lat2) / 2.0))
    return math.hypot(dx, dy)


def known_cave_check(candidates: Sequence[Dict], radius_m: float = 40.0) -> Dict:
    detector = [c for c in candidates if c.get("origin") == "detector"]
    ranked = sorted(detector, key=lambda c: -(c.get("score") or 0.0))
    rank_of = {c["id"]: i + 1 for i, c in enumerate(ranked)}
    known = [c for c in candidates if c.get("known_kind") == "confirmed_cave"]
    rows: List[Dict] = []
    for cave in known:
        best = None
        best_distance = float("inf")
        for pin in detector:
            distance = _metres(cave["lon"], cave["lat"], pin["lon"], pin["lat"])
            if distance < best_distance:
                best, best_distance = pin, distance
        found = best is not None and best_distance <= radius_m
        rows.append(
            {
                "id": cave["id"],
                "name": cave.get("source_name") or f"Known cave {cave.get('local_id')}",
                "found": found,
                "distance_m": None if best is None else round(best_distance, 1),
                "candidate_id": best["id"] if found else None,
                "candidate_local_id": best["local_id"] if found else None,
                "rank": rank_of.get(best["id"]) if found else None,
                "score": best.get("score") if found else None,
                "likely_water": bool(best.get("likely_water")) if found else None,
            }
        )
    found_rows = [r for r in rows if r["found"]]
    total = len(detector)
    return {
        "radius_m": radius_m,
        "known_caves": len(rows),
        "found": len(found_rows),
        "recall": None if not rows else round(len(found_rows) / len(rows), 3),
        "median_rank": None
        if not found_rows
        else sorted(r["rank"] for r in found_rows)[len(found_rows) // 2],
        "detector_pins": total,
        "rows": rows,
    }
