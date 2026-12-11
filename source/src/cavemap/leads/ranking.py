"""Trained sinkhole ranking for detected dips (beta).

A model fitted on dips the app itself detected in sample squares of Virginia and Kentucky karst,
labelled by whether they match the state sinkhole inventories (docs/31). The model lives in
``sinkhole_model.json`` next to this file, either logistic weights or a small boosted-tree
ensemble, so it can be read, diffed and refitted without code changes and scored without numpy. The output is a 0-100 ranking of "looks like a mapped sinkhole"; it is not a probability
that a cave is there, and it sits beside the transparent algorithm score rather than replacing it.

Only detector pins are ranked; hand-placed and imported points have no measured shape.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence

MODEL_PATH = Path(__file__).with_name("sinkhole_model.json")
CAP_M = 500.0
NEIGHBOUR_M = 250.0
# Road kinds from cavemap.leads.context.ROAD_LAYERS that are usually built up on embankments.
MAJOR_ROADS = {"highway", "secondary", "ramp", "railroad"}

FEATURES = [
    "depth_m", "mean_depth_m", "log_area", "width_m", "compactness", "depth_ratio",
    "flat_frac", "likely_water", "road_m", "major_road", "water_mapped",
    "nn_dist_m", "dips_within_250m",
]
# Read from the project's elevation grid (terrain_stats); missing for a project without a grid.
TERRAIN = ["tpi_300m", "tpi_1km", "ring_slope_deg"]


def neighbour_stats(points: Sequence[Sequence[float]]) -> List[Dict[str, Optional[float]]]:
    """Distance to the nearest other dip and the count within 250 m, for (lon, lat) points."""
    if not points:
        return []
    lat0 = sum(p[1] for p in points) / len(points)
    kx, ky = 111320.0 * math.cos(math.radians(lat0)), 110540.0
    xy = [(p[0] * kx, p[1] * ky) for p in points]
    out = []
    for i, (x, y) in enumerate(xy):
        dists = [math.hypot(x - u, y - v) for j, (u, v) in enumerate(xy) if j != i]
        out.append({"nn_dist_m": min(dists) if dists else None,
                    "dips_within_250m": sum(1 for d in dists if d <= NEIGHBOUR_M)})
    return out


def terrain_stats(grid, depth, points: Sequence[Sequence[float]],
                  depth_threshold_m: float = 0.25) -> List[Dict[str, Optional[float]]]:
    """Where each dip sits in the landscape, read from the project's elevation grid.

    ``tpi_300m`` / ``tpi_1km``: the dip's spill-point elevation minus the mean ground within a
    300 m / 1 km window (positive on uplands, negative in valley floors, where culvert ponds sit).
    ``ring_slope_deg``: median slope of the surrounding ground in a ~10 m ring outside the dip
    (dips cut into hillsides are mostly terraces and road cuts). ``grid`` is a DemGrid and
    ``depth`` its depression depth (cavemap.leads.depressions.depression_depth).
    """
    import numpy as np
    from scipy import ndimage

    if not points:
        return []
    elev = grid.elev.astype(np.float64)
    valid = np.isfinite(elev)
    filled = np.where(valid, elev + depth, np.nan)
    gy, gx = np.gradient(np.where(valid, filled, np.nanmedian(filled)), grid.cell_m)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    base = np.where(valid, filled, 0.0)

    def local_mean(window_m: float):
        size = max(3, int(round(window_m / grid.cell_m)) | 1)
        total = ndimage.uniform_filter(base, size, mode="constant")
        count = ndimage.uniform_filter(valid.astype(np.float64), size, mode="constant")
        return total / np.maximum(count, 1e-9)

    mean300, mean1k = local_mean(300.0), local_mean(1000.0)
    labels, _ = ndimage.label(depth > depth_threshold_m, structure=np.ones((3, 3), dtype=int))
    objects = ndimage.find_objects(labels)
    ring_cells = max(1, int(round(10.0 / grid.cell_m)))
    h, w = labels.shape
    out = []
    for lon, lat in points:
        r, c = grid.rowcol_of(lon, lat)
        label = int(labels[r, c])
        if label == 0:  # pin a cell off the hollow: take the deepest labelled neighbour
            r0, r1, c0, c1 = max(r - 1, 0), min(r + 2, h), max(c - 1, 0), min(c + 2, w)
            win = np.where(labels[r0:r1, c0:c1] > 0, depth[r0:r1, c0:c1], -1.0)
            if win.max() > 0:
                dr, dc = np.unravel_index(int(np.argmax(win)), win.shape)
                label = int(labels[r0 + dr, c0 + dc])
        ring_slope = None
        if label:
            sl = objects[label - 1]
            a0, a1 = max(sl[0].start - ring_cells, 0), min(sl[0].stop + ring_cells, h)
            b0, b1 = max(sl[1].start - ring_cells, 0), min(sl[1].stop + ring_cells, w)
            comp = labels[a0:a1, b0:b1] == label
            ring = ndimage.binary_dilation(comp, iterations=ring_cells) & ~comp & valid[a0:a1, b0:b1]
            if ring.any():
                ring_slope = float(np.median(slope[a0:a1, b0:b1][ring]))
        rim = filled[r, c]
        ok = bool(np.isfinite(rim))
        out.append({
            "tpi_300m": round(float(rim - mean300[r, c]), 2) if ok else None,
            "tpi_1km": round(float(rim - mean1k[r, c]), 2) if ok else None,
            "ring_slope_deg": None if ring_slope is None else round(ring_slope, 2),
        })
    return out


def features(c: Dict) -> List[float]:
    """Feature vector for one dip; ``c`` carries detector, context and neighbour fields."""
    area = max(float(c.get("area_m2") or 0.0), 1.0)
    road = c.get("road_m")
    nn = c.get("nn_dist_m")
    return [
        float(c.get("depth_m") or 0.0), float(c.get("mean_depth_m") or 0.0), math.log10(area),
        float(c.get("width_m") or 0.0), float(c.get("compactness") or 0.0), float(c.get("depth_ratio") or 0.0),
        float(c.get("flat_floor_m2") or 0.0) / area, float(bool(c.get("likely_water"))),
        CAP_M if road is None else min(float(road), CAP_M),
        float(str(c.get("road_kind") or "").lower() in MAJOR_ROADS),
        float(bool(c.get("water_mapped"))),
        CAP_M if nn is None else min(float(nn), CAP_M),
        float(c.get("dips_within_250m") or 0),
    ]


def model_features(c: Dict, names: Sequence[str]) -> List[float]:
    """Base features plus any terrain features the model uses; NaN marks a missing value."""
    x = features(c)
    for name in names[len(FEATURES):]:
        v = c.get(name)
        x.append(math.nan if v is None else float(v))
    return x


@lru_cache(maxsize=1)
def load_model(path: Path = MODEL_PATH) -> Optional[Dict]:
    if not path.exists():
        return None
    model = json.loads(path.read_text())
    names = model.get("features") or []
    if names[: len(FEATURES)] != FEATURES or any(n not in TERRAIN for n in names[len(FEATURES):]):
        raise ValueError("sinkhole_model.json was fitted on a different feature list")
    return model


def _tree_value(nodes: List[List], x: List[float]) -> float:
    """Walk one tree. Node: [feature, threshold, missing_goes_left, left, right, value, is_leaf]."""
    i = 0
    while True:
        f, thr, miss_left, left, right, value, leaf = nodes[i]
        if leaf:
            return value
        v = x[f]
        i = (left if miss_left else right) if math.isnan(v) else (left if v <= thr else right)


def raw_score(model: Dict, x: List[float]) -> float:
    """Log-odds from either model kind."""
    if model.get("kind") == "boosted_trees":
        return model["baseline"] + sum(_tree_value(t, x) for t in model["trees"])
    return model["intercept"] + sum(w * (0.0 if math.isnan(v) else (v - m) / sd)
                                    for w, v, m, sd in zip(model["coef"], x, model["mean"], model["scale"]))


def score_rows(candidates: Sequence[Dict], model: Dict,
               terrain: Optional[Dict[int, Dict]] = None) -> List[Dict]:
    """Per detector pin: id, model log-odds and the base feature vector (used by review tuning)."""
    pins = [c for c in candidates if c.get("origin", "detector") == "detector" and c.get("depth_m") is not None]
    stats = neighbour_stats([(c["lon"], c["lat"]) for c in pins])
    rows = []
    for c, s in zip(pins, stats):
        merged = {**c, **s, **((terrain or {}).get(int(c["id"])) or {})}
        x = model_features(merged, model["features"])
        rows.append({"id": int(c["id"]), "logit": max(-40.0, min(40.0, raw_score(model, x))),
                     "x": x[: len(FEATURES)]})
    return rows


def to_score(logit: float) -> float:
    return round(100.0 / (1.0 + math.exp(-logit)), 1)


def rank(candidates: Sequence[Dict], model: Optional[Dict] = None,
         terrain: Optional[Dict[int, Dict]] = None) -> Dict[int, float]:
    """0-100 sinkhole ranking for detector pins, keyed by candidate id.

    ``terrain`` maps candidate id to terrain_stats() output; without it terrain features are missing.
    """
    model = model or load_model()
    if model is None:
        return {}
    return {r["id"]: to_score(r["logit"]) for r in score_rows(candidates, model, terrain)}


# Measurements explained together (correlated ones would otherwise be counted twice).
REASON_GROUPS = {
    "depth": ("depth_m", "mean_depth_m"),
    "size": ("log_area", "width_m"),
    "shape": ("compactness",),
    "sides": ("depth_ratio",),
    "floor": ("flat_frac", "likely_water"),
    "road": ("road_m", "major_road"),
    "water": ("water_mapped",),
    "cluster": ("nn_dist_m", "dips_within_250m"),
}
MIN_EFFECT = 0.15  # log-odds; smaller effects are not worth a word


def _reason_text(group: str, v: Dict[str, float], ref: Dict[str, float]) -> str:
    if group == "depth":
        return f"{'deep' if v['depth_m'] >= ref['depth_m'] else 'shallow'} ({v['depth_m']:.1f} m)"
    if group == "size":
        area = 10 ** v["log_area"]
        return f"{'large' if v['log_area'] >= ref['log_area'] else 'small'} ({area:,.0f} m²)"
    if group == "shape":
        return "round" if v["compactness"] >= ref["compactness"] else "elongated, like a ditch or gully"
    if group == "sides":
        return "steep-sided" if v["depth_ratio"] >= ref["depth_ratio"] else "gently sloping sides"
    if group == "floor":
        if v["likely_water"]:
            return "dead-flat floor, probably water"
        return "flat floor" if v["flat_frac"] > max(0.15, 3 * ref["flat_frac"]) else "bowl-shaped floor"
    if group == "road":
        if v["road_m"] >= CAP_M:
            return f"no road within {CAP_M:.0f} m"
        kind = "a highway or railroad" if v["major_road"] else "the nearest road"
        return f"{v['road_m']:.0f} m from {kind}"
    if group == "water":
        return "on mapped water" if v["water_mapped"] else "no mapped water"
    n = int(v["dips_within_250m"])
    if not n:
        return "no other dips within 250 m"
    lead = "only " if n < ref["dips_within_250m"] else ""
    return f"{lead}{n} other dip{'s' if n != 1 else ''} within 250 m"


def explain(model: Dict, x: List[float]) -> Dict[str, List[Dict]]:
    """Why the model ranks a dip where it does, in words.

    For each group of measurements: how much the log-odds would move if that group were typical
    (the training medians in ``model['reference']``). Returns up to three reasons for and two
    against, largest first. Only base features are explained.
    """
    ref_list = model.get("reference")
    if not ref_list:
        return {"for": [], "against": []}
    names = model["features"]
    x = list(x) + [math.nan] * (len(names) - len(x))
    base = raw_score(model, x)
    v = dict(zip(FEATURES, x[: len(FEATURES)]))
    ref = dict(zip(FEATURES, ref_list))
    effects = []
    for group, members in REASON_GROUPS.items():
        y = list(x)
        for name in members:
            y[names.index(name)] = ref[name]
        effect = base - raw_score(model, y)
        if abs(effect) >= MIN_EFFECT:
            effects.append({"group": group, "effect": round(effect, 2), "text": _reason_text(group, v, ref)})
    effects.sort(key=lambda e: -abs(e["effect"]))
    return {"for": [e for e in effects if e["effect"] > 0][:3],
            "against": [e for e in effects if e["effect"] < 0][:2]}
