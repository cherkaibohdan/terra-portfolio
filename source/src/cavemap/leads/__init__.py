"""Terra LiDAR Lead Review: find candidate terrain depressions for human review.

This package produces *leads for a caver to check in the field*. A candidate is a
closed terrain depression in a public bare-earth DEM. It is not a verified cave
entrance and the algorithm score is not a probability that a cave exists.
"""

from .geo import BBox, Polygon, polygon_bbox, points_in_polygon, meters_per_degree
from .dem import DemGrid, fetch_dem, load_dem, save_dem, hillshade_png, HILLSHADE_RULES
from .depressions import Candidate, detect_depressions, fill_depressions, score_candidate
from .store import LeadStore
from .exchange import (
    candidates_to_gpx,
    gpx_to_points,
    candidates_to_geojson,
    geojson_to_polygon,
    geojson_to_points,
)

__all__ = [
    "BBox",
    "Polygon",
    "polygon_bbox",
    "points_in_polygon",
    "meters_per_degree",
    "DemGrid",
    "fetch_dem",
    "load_dem",
    "save_dem",
    "hillshade_png",
    "HILLSHADE_RULES",
    "Candidate",
    "detect_depressions",
    "fill_depressions",
    "score_candidate",
    "LeadStore",
    "candidates_to_gpx",
    "gpx_to_points",
    "candidates_to_geojson",
    "geojson_to_polygon",
    "geojson_to_points",
]
