"""Rain forecast and flood watch for a cave, from the US National Weather Service.

Flooding is one of the main ways cavers die, and the rain that floods a cave can
fall hours earlier and miles upstream. For a cave marked with a water, flooding
or sump hazard, Terra shows the next days' rain chance and expected amount and a
plain flood-watch level. api.weather.gov is free and keyless (US only). The last
forecast is kept on disk so it is still readable at the trailhead with no signal.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

NWS = "https://api.weather.gov"
USER_AGENT = "terra-cave-app/0.2 (local prototype)"
FLOOD_HAZARDS = ("water", "flooding", "dive")
CACHE_SECONDS = 30 * 60


class WeatherUnavailable(RuntimeError):
    pass


def _get(url: str, timeout: float = 20.0) -> Dict:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/geo+json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise WeatherUnavailable("No NWS forecast for this location (US only)") from exc
        raise WeatherUnavailable(f"Weather service error {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise WeatherUnavailable(f"Weather service unreachable: {exc}") from exc


_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?")


def _interval(valid_time: str) -> Tuple[datetime, datetime]:
    start_text, duration = valid_time.split("/")
    start = datetime.fromisoformat(start_text.replace("Z", "+00:00"))
    match = _DURATION.fullmatch(duration)
    days, hours, minutes = (int(v) if v else 0 for v in (match.groups() if match else (0, 1, 0)))
    return start, start + timedelta(days=days, hours=hours, minutes=minutes)


def rain_totals(values: Sequence[Dict], now: datetime) -> Dict[str, float]:
    """Sum quantitative precipitation (mm) over the next 24/48/72 h, prorating partial intervals."""
    totals = {"mm_24h": 0.0, "mm_48h": 0.0, "mm_72h": 0.0}
    for item in values:
        amount = item.get("value")
        if amount is None:
            continue
        start, end = _interval(item["validTime"])
        span = max((end - start).total_seconds(), 1.0)
        for key, hours in (("mm_24h", 24), ("mm_48h", 48), ("mm_72h", 72)):
            window_end = now + timedelta(hours=hours)
            overlap = (min(end, window_end) - max(start, now)).total_seconds()
            if overlap > 0:
                totals[key] += float(amount) * overlap / span
    return {k: round(v, 1) for k, v in totals.items()}


def flood_level(periods: Sequence[Dict], totals: Dict[str, float]) -> Tuple[str, str]:
    """A plain-language flood-watch level for a flood-prone cave."""
    next48 = periods[:4]
    max_pop = max((p.get("pop") or 0 for p in next48), default=0)
    storms = any("thunder" in (p.get("short") or "").lower() for p in next48)
    if totals["mm_48h"] >= 25 or max_pop >= 70 or (storms and max_pop >= 40):
        return "high", "Significant rain or storms forecast in the next 48 h. Flood-prone passages may sump — reconsider or change objective."
    if totals["mm_48h"] >= 8 or max_pop >= 40:
        return "moderate", "Some rain likely in the next 48 h. Know your escape route and watch for rising water."
    return "low", "Little rain forecast in the next 48 h. Rain upstream earlier in the week can still be draining."


def fetch_forecast(lat: float, lon: float) -> Dict:
    point = _get(f"{NWS}/points/{lat:.4f},{lon:.4f}")["properties"]
    forecast = _get(point["forecast"])["properties"]
    periods = [
        {
            "name": p.get("name"),
            "start": p.get("startTime"),
            "day": p.get("isDaytime"),
            "temp": p.get("temperature"),
            "unit": p.get("temperatureUnit"),
            "pop": (p.get("probabilityOfPrecipitation") or {}).get("value") or 0,
            "short": p.get("shortForecast"),
            "wind": p.get("windSpeed"),
        }
        for p in forecast.get("periods", [])[:8]
    ]
    totals = {"mm_24h": 0.0, "mm_48h": 0.0, "mm_72h": 0.0}
    try:
        grid = _get(point["forecastGridData"])["properties"]
        totals = rain_totals(grid.get("quantitativePrecipitation", {}).get("values", []), datetime.now(timezone.utc))
    except (WeatherUnavailable, KeyError):
        pass
    level, advice = flood_level(periods, totals)
    relative = (point.get("relativeLocation") or {}).get("properties") or {}
    return {
        "place": ", ".join(v for v in (relative.get("city"), relative.get("state")) if v),
        "office": point.get("gridId"),
        "periods": periods,
        "rain": totals,
        "flood_level": level,
        "advice": advice,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "US National Weather Service (api.weather.gov)",
    }


class WeatherCache:
    """Per-site forecast cache: fresh for 30 minutes, last copy kept for offline use."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def get(self, site: Dict, refresh: bool = False) -> Dict:
        if site.get("lat") is None or site.get("lon") is None:
            return {"available": False, "reason": "Add coordinates to get a forecast."}
        path = self.root / f"site{site['id']}.json"
        cached: Optional[Dict] = None
        if path.exists():
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                cached = None
        key = f"{site['lat']:.4f},{site['lon']:.4f}"
        fresh = cached and cached.get("key") == key and time.time() - cached.get("stored", 0) < CACHE_SECONDS
        if fresh and not refresh:
            return {**cached["data"], "available": True, "cached": True}
        try:
            data = fetch_forecast(site["lat"], site["lon"])
        except WeatherUnavailable as exc:
            if cached and cached.get("key") == key:
                return {**cached["data"], "available": True, "stale": True, "error": str(exc)}
            return {"available": False, "reason": str(exc)}
        path.write_text(json.dumps({"key": key, "stored": time.time(), "data": data}), encoding="utf-8")
        return {**data, "available": True}


def flood_prone(site: Dict) -> bool:
    return any(h in FLOOD_HAZARDS for h in site.get("hazards") or [])
