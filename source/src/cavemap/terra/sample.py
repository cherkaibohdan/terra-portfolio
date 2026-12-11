"""A fictional sample cave book so a first-time user sees a working app.

Every name and location here is invented. The caves sit inside the public demo
property (one arbitrary USGS 3DEP tile), not on any real cave.
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone
from typing import Dict, List


def sample_survey(seed: int = 7) -> str:
    """A plausible Survex file: a winding main passage, a loop, a side branch and a pit."""
    rng = random.Random(seed)
    lines = [
        "*begin sample",
        "*title \"Sample Cave (fictional)\"",
        "*entrance 0",
        "*data normal from to tape compass clino left right up down",
    ]
    bearing = 40.0
    pos = {0: (0.0, 0.0, 0.0)}
    for i in range(24):
        bearing += rng.uniform(-28, 28)
        tape = rng.uniform(4.5, 9.5)
        clino = rng.uniform(-14, 6) if i < 8 else rng.uniform(-6, 6)
        width = rng.uniform(0.8, 3.5)
        h = tape * math.cos(math.radians(clino))
        x, y, z = pos[i]
        pos[i + 1] = (x + h * math.sin(math.radians(bearing)), y + h * math.cos(math.radians(bearing)),
                      z + tape * math.sin(math.radians(clino)))
        lines.append(
            f"{i} {i + 1} {tape:.2f} {bearing % 360:.1f} {clino:.1f} "
            f"{width * rng.uniform(.4, .6):.1f} {width * rng.uniform(.4, .6):.1f} {rng.uniform(1, 4):.1f} {rng.uniform(.2, 1):.1f}"
        )
    # Side branch off station 9.
    branch = (bearing + 95) % 360
    prev = "9"
    for j in range(6):
        branch += rng.uniform(-20, 20)
        name = f"b{j + 1}"
        lines.append(f"{prev} {name} {rng.uniform(3, 6):.2f} {branch % 360:.1f} {rng.uniform(-8, 8):.1f} 0.6 0.6 1.2 0.3")
        prev = name

    def shot(a, b, noise=0.15):
        dx, dy, dz = (b[k] - a[k] for k in range(3))
        dx += rng.uniform(-noise, noise)
        dy += rng.uniform(-noise, noise)
        tape = math.sqrt(dx * dx + dy * dy + dz * dz)
        return tape, math.degrees(math.atan2(dx, dy)) % 360, math.degrees(math.asin(dz / tape))

    # Oxbow loop from 14 round to 17, offset to one side, closing within survey error.
    ax, ay, az = pos[14]
    bx, by, bz = pos[17]
    nx, ny = -(by - ay), bx - ax
    norm = math.hypot(nx, ny) or 1.0
    off = 7.0
    x1 = (ax + (bx - ax) * 0.3 + nx / norm * off, ay + (by - ay) * 0.3 + ny / norm * off, az + 0.5)
    x2 = (ax + (bx - ax) * 0.7 + nx / norm * off, ay + (by - ay) * 0.7 + ny / norm * off, bz + 0.3)
    for frm, to, a, b in (("14", "x1", pos[14], x1), ("x1", "x2", x1, x2), ("x2", "17", x2, pos[17])):
        tape, comp, clin = shot(a, b)
        lines.append(f"{frm} {to} {tape:.2f} {comp:.1f} {clin:.1f} 0.7 0.7 1.0 0.3")
    # A 22 m pit at the end.
    lines.append("24 p1 22.0 - down 1.5 1.5 0 0")
    lines.append("p1 p2 6.5 130 -10 1.2 1.2 3 0.5")
    lines.append("*flags splay")
    for i in range(0, 24, 3):
        lines.append(f"{i} - {rng.uniform(1, 4):.2f} {rng.uniform(0, 360):.0f} {rng.uniform(-30, 40):.0f}")
    lines.append("*flags not splay")
    lines.append("*end sample")
    return "\n".join(lines) + "\n"


def sample_book(lon0: float = -98.300, lat0: float = 30.207) -> Dict[str, List[Dict]]:
    # Local time, so sample trips read as daytime trips wherever the app runs.
    now = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)

    def at(days: float, hour: int) -> str:
        return (now - timedelta(days=days)).replace(hour=hour).isoformat()

    sites = [
        {
            "key": "fern",
            "name": "Fern Hollow Cave (sample)",
            "kind": "cave",
            "lon": lon0 + 0.0031,
            "lat": lat0 + 0.0018,
            "elevation_m": 382,
            "access": "permission",
            "access_notes": "Ranch owner asks for a text the day before. Gate code from the owner.",
            "owner_contact": "Sample Ranch office",
            "region": "Sample Ranch · Hill Country",
            "description": "Fictional sample cave. Walking entrance under an oak ledge drops to a winding stream "
                           "passage with a side crawl, an oxbow loop and a 22 m pit at the far end.",
            "entrance_notes": "Park at the windmill, follow the fence line 300 m north-east to the oak ledge.",
            "gear": "Helmet, three lights, knee pads. Pit needs a 35 m rope and SRT kit.",
            "rigging": "Pit: 35 m rope, natural anchor (big flake) plus one bolt 2 m back. Rebelay at -6 m.",
            "hazards": ["vertical", "water", "flooding", "bats"],
            "tags": ["sample", "project cave"],
            "survey_state": "partial",
            "favorite": True,
        },
        {
            "key": "windmill",
            "name": "Windmill Sink (sample)",
            "kind": "sink",
            "lon": lon0 - 0.0042,
            "lat": lat0 + 0.0051,
            "access": "permission",
            "region": "Sample Ranch · Hill Country",
            "description": "Fictional sample. 4 m deep collapse sink with air blowing from rocks in the floor. Dig lead.",
            "hazards": ["loose_rock"],
            "tags": ["sample", "dig"],
            "depth_m": 4,
        },
        {
            "key": "bluff",
            "name": "Bluff Shelter Pit (sample)",
            "kind": "pit",
            "lon": lon0 + 0.0102,
            "lat": lat0 - 0.0039,
            "access": "sensitive",
            "access_notes": "Bat roost. Closed 1 April to 15 October.",
            "region": "Sample Ranch · creek bluff",
            "description": "Fictional sample. 12 m entrance pit into a single chamber.",
            "hazards": ["vertical", "bats", "loose_rock"],
            "tags": ["sample"],
            "depth_m": 18,
            "length_m": 46,
            "survey_state": "surveyed",
        },
    ]
    trips = [
        {
            "site": "fern", "title": "First look and entrance series", "team": ["Ryan", "Ian"],
            "start": at(41, 9), "out": at(41, 14), "surveyed_m": 0,
            "objective": "Check the lead Ryan found from LiDAR.",
            "report": "Walking entrance under the ledge, stream passage heading NE. Good airflow. Turned around at a "
                      "low wet crawl. Definitely worth surveying.",
            "discoveries": "Low wet crawl at the end, side passage on the left about 40 m in.",
        },
        {
            "site": "fern", "title": "Survey trip 1", "team": ["Ian", "Bohdan", "Ryan"],
            "start": at(20, 8), "out": at(20, 17), "surveyed_m": 168,
            "objective": "Survey from the entrance to the crawl, scan the main passage.",
            "report": "Surveyed 24 legs to the pit head plus the side crawl. Phone LiDAR scan of the first 60 m.",
            "discoveries": "Pit at the end, ~20 m, rocks fall a long way. Oxbow loop near station 14.",
        },
        {
            "site": "windmill", "title": "Dig session", "team": ["Ryan"],
            "start": at(9, 10), "out": at(9, 13), "surveyed_m": 0,
            "report": "Moved about 30 buckets. Strong cold air. Next session needs a bar and a second person.",
        },
        {
            "site": "fern", "title": "Rig and drop the pit", "team": ["Ian", "Bohdan"],
            "start": (now + timedelta(days=5)).replace(hour=8).isoformat(),
            "callout_hours": 9, "planned": True,
            "objective": "Rig the pit, survey the bottom, look for the way on.",
            "surface": "Ryan · 555-0142",
            "gear": ["Helmet", "Primary light", "Backup light ×2", "SRT kit", "Rope", "Rigging kit", "Survey kit", "First aid", "Food & water"],
        },
    ]
    return {"sites": sites, "trips": trips}
