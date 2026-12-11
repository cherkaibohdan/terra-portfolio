"""Rain totals and flood-watch levels (pure functions, no network)."""

from __future__ import annotations

from datetime import datetime, timezone

from cavemap.terra.weather import flood_level, flood_prone, rain_totals

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)


def test_rain_totals_prorate_partial_intervals():
    values = [
        {"validTime": "2026-10-02T06:00:00+00:00/PT12H", "value": 12.0},  # half inside the window
        {"validTime": "2026-10-02T18:00:00+00:00/PT6H", "value": 4.0},
        {"validTime": "2026-10-04T00:00:00+00:00/P1DT12H", "value": 36.0},  # ends exactly at +72 h
        {"validTime": "2026-10-03T00:00:00+00:00/PT6H", "value": None},
    ]
    totals = rain_totals(values, NOW)
    assert totals["mm_24h"] == 10.0
    assert totals["mm_48h"] == 22.0
    assert totals["mm_72h"] == 46.0


def test_flood_levels():
    dry = [{"pop": 10, "short": "Sunny"}] * 4
    assert flood_level(dry, {"mm_48h": 0})[0] == "low"
    assert flood_level([{"pop": 45, "short": "Chance Rain"}] + dry, {"mm_48h": 3})[0] == "moderate"
    assert flood_level(dry, {"mm_48h": 30})[0] == "high"
    storms = [{"pop": 45, "short": "Chance Showers And Thunderstorms"}] + dry
    assert flood_level(storms, {"mm_48h": 2})[0] == "high"


def test_flood_prone_hazards():
    assert flood_prone({"hazards": ["vertical", "flooding"]})
    assert not flood_prone({"hazards": ["vertical"]})
