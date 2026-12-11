"""Small geodesy helpers for property-scale work in geographic coordinates.

Properties are a few kilometres across at most, so a local flat-earth
approximation around the centre latitude is accurate to well under a metre,
which is finer than the 1 m best case of USGS 3DEP.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, radians
from typing import Iterable, List, Sequence, Tuple

import numpy as np

# WGS84 local scale factors, adequate at property scale.
METERS_PER_DEG_LAT = 110_574.0
METERS_PER_DEG_LON_EQ = 111_320.0

Point = Tuple[float, float]  # (lon, lat)
Polygon = List[Point]


def meters_per_degree(lat: float) -> Tuple[float, float]:
    """Return (metres per degree of longitude, metres per degree of latitude)."""
    return METERS_PER_DEG_LON_EQ * cos(radians(lat)), METERS_PER_DEG_LAT


@dataclass(frozen=True)
class BBox:
    west: float
    south: float
    east: float
    north: float

    def __post_init__(self) -> None:
        if self.east <= self.west or self.north <= self.south:
            raise ValueError(f"degenerate bbox: {self}")

    @property
    def center(self) -> Point:
        return (0.5 * (self.west + self.east), 0.5 * (self.south + self.north))

    @property
    def size_meters(self) -> Tuple[float, float]:
        mlon, mlat = meters_per_degree(self.center[1])
        return ((self.east - self.west) * mlon, (self.north - self.south) * mlat)

    def buffered(self, meters: float) -> "BBox":
        """Grow the box, so depressions near the boundary keep their rim."""
        mlon, mlat = meters_per_degree(self.center[1])
        return BBox(
            self.west - meters / mlon,
            self.south - meters / mlat,
            self.east + meters / mlon,
            self.north + meters / mlat,
        )

    def as_tuple(self) -> Tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)


def polygon_bbox(polygon: Sequence[Point]) -> BBox:
    if len(polygon) < 3:
        raise ValueError("a polygon needs at least three vertices")
    lons = [p[0] for p in polygon]
    lats = [p[1] for p in polygon]
    return BBox(min(lons), min(lats), max(lons), max(lats))


def polygon_area_m2(polygon: Sequence[Point]) -> float:
    """Shoelace area in square metres using the local flat-earth scale."""
    if len(polygon) < 3:
        return 0.0
    lat0 = sum(p[1] for p in polygon) / len(polygon)
    mlon, mlat = meters_per_degree(lat0)
    xs = np.array([p[0] * mlon for p in polygon], dtype=float)
    ys = np.array([p[1] * mlat for p in polygon], dtype=float)
    return 0.5 * abs(float(np.dot(xs, np.roll(ys, -1)) - np.dot(ys, np.roll(xs, -1))))


def points_in_polygon(
    lons: Iterable[float], lats: Iterable[float], polygon: Sequence[Point]
) -> np.ndarray:
    """Vectorised even-odd ray casting test. Returns a boolean array."""
    px = np.asarray(list(lons), dtype=float)
    py = np.asarray(list(lats), dtype=float)
    inside = np.zeros(px.shape, dtype=bool)
    if px.size == 0 or len(polygon) < 3:
        return inside
    vx = np.array([p[0] for p in polygon], dtype=float)
    vy = np.array([p[1] for p in polygon], dtype=float)
    n = len(polygon)
    for i in range(n):
        j = (i - 1) % n
        x1, y1, x2, y2 = vx[i], vy[i], vx[j], vy[j]
        straddles = (py < y1) != (py < y2)
        with np.errstate(divide="ignore", invalid="ignore"):
            x_cross = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
        crosses = straddles & (px < x_cross)
        inside ^= np.nan_to_num(crosses, nan=False).astype(bool)
    return inside


def close_ring(polygon: Sequence[Point]) -> Polygon:
    """Drop a duplicated closing vertex, as GeoJSON rings carry one."""
    pts = [(float(x), float(y)) for x, y in polygon]
    if len(pts) > 3 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts
