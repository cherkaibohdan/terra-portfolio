"""Bounded offline baseline for airborne LiDAR returns below nearby ground."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial import cKDTree


MAX_CROP_POINTS = 350_000
MAX_PROPOSALS = 12_000
MAX_SITES = 80


@dataclass(frozen=True)
class ScanSettings:
    minimum_depth_m: float = 0.8
    maximum_depth_m: float = 30.0
    inner_radius_m: float = 2.5
    outer_radius_m: float = 8.0
    maximum_slope: float = 0.8
    maximum_roughness_m: float = 0.45
    minimum_ground: int = 12
    cluster_radius_m: float = 1.4
    maximum_sites: int = 24

    def validate(self):
        limits = (
            (self.minimum_depth_m, 0.3, 5.0),
            (self.maximum_depth_m, self.minimum_depth_m + 1.0, 80.0),
            (self.inner_radius_m, 1.5, 5.0),
            (self.outer_radius_m, self.inner_radius_m + 1.0, 18.0),
            (self.maximum_slope, 0.15, 1.25),
            (self.maximum_roughness_m, 0.1, 1.0),
            (self.cluster_radius_m, 0.2, 2.0),
        )
        if any(not lower <= number <= upper for number, lower, upper in limits):
            raise ValueError('Detector configuration is outside the supported limits')
        if not 8 <= self.minimum_ground <= 100 or not 1 <= self.maximum_sites <= MAX_SITES:
            raise ValueError('Detector count is outside the supported limits')


@dataclass
class Cloud:
    xyz_m: np.ndarray
    classification: np.ndarray
    source_number: np.ndarray
    withheld: np.ndarray


@dataclass
class Surface:
    intercept: float
    slope_x: float
    slope_y: float
    roughness: float
    support: np.ndarray

    def z(self, offset):
        return self.intercept + offset[..., 0] * self.slope_x + offset[..., 1] * self.slope_y


@dataclass
class Return:
    index: int
    depth: float
    surface: Surface


def _directions_cover_site(offsets):
    angles = np.sort(np.arctan2(offsets[:, 1], offsets[:, 0]))
    gaps = np.diff(np.append(angles, angles[0] + 2 * math.pi))
    return np.max(gaps) <= math.radians(145)


def _thin_ground_neighborhood(indices, delta, z, outer_radius):
    """Bound the fit cost and prevent dense strips from dominating an annulus."""
    if len(indices) <= 160:
        return indices
    angle = (np.arctan2(delta[:, 1], delta[:, 0]) + np.pi) / (2 * np.pi)
    distance = np.linalg.norm(delta, axis=1)
    azimuth = (angle * 24).astype(int) % 24
    radius = np.minimum((distance * 5 / outer_radius).astype(int), 4)
    bins = azimuth * 5 + radius
    order = np.argsort(bins, kind='stable')
    cuts = np.flatnonzero(np.diff(bins[order])) + 1
    representatives = []
    for group in np.split(order, cuts):
        median = np.median(z[group])
        representatives.append(indices[group[np.argmin(abs(z[group] - median))]])
    return np.asarray(representatives, dtype=np.intp)


def _fit_surface(center, ground, ground_tree, settings):
    neighbors = np.asarray(ground_tree.query_ball_point(center, settings.outer_radius_m), dtype=np.intp)
    if len(neighbors) < settings.minimum_ground:
        return None
    delta = ground[neighbors, :2] - center
    annulus = np.sum(delta ** 2, axis=1) >= settings.inner_radius_m ** 2
    neighbors = neighbors[annulus]
    if len(neighbors) < settings.minimum_ground:
        return None
    delta = delta[annulus]
    neighbors = _thin_ground_neighborhood(neighbors, delta, ground[neighbors, 2], settings.outer_radius_m)
    delta = ground[neighbors, :2] - center
    z = ground[neighbors, 2]
    design = np.column_stack((np.ones(len(delta)), delta))
    inliers = np.ones(len(delta), dtype=bool)
    for _ in range(4):
        if np.count_nonzero(inliers) < settings.minimum_ground or not _directions_cover_site(delta[inliers]):
            return None
        fit, _, rank, _ = np.linalg.lstsq(design[inliers], z[inliers], rcond=None)
        if rank != 3:
            return None
        residual = z - design @ fit
        median = np.median(residual[inliers])
        roughness = 1.4826 * np.median(np.abs(residual[inliers] - median))
        next_inliers = np.abs(residual - median) <= max(0.22, 3.5 * roughness)
        if np.array_equal(inliers, next_inliers):
            break
        inliers = next_inliers
    # Refit the final inlier set, then recheck terrain coverage and roughness.
    if np.count_nonzero(inliers) < settings.minimum_ground or not _directions_cover_site(delta[inliers]):
        return None
    fit, _, rank, _ = np.linalg.lstsq(design[inliers], z[inliers], rcond=None)
    residual = z[inliers] - design[inliers] @ fit
    roughness = 1.4826 * np.median(np.abs(residual - np.median(residual)))
    if rank != 3 or math.hypot(fit[1], fit[2]) > settings.maximum_slope or roughness > settings.maximum_roughness_m:
        return None
    return Surface(*(float(value) for value in fit), float(roughness), neighbors[inliers])


def _unique_positions(xyz, indices, xyz_unit):
    quantized = np.rint(xyz[indices] / xyz_unit).astype(np.int64)
    _, first = np.unique(quantized, axis=0, return_index=True)
    return indices[np.sort(first)]


def _select_ground_samples(ground, center, inliers):
    """Cover both viewer slices, with the rest distributed across the ring."""
    delta = ground[inliers, :2] - center
    selected = {}
    for axis in range(2):
        line = np.flatnonzero(abs(delta[:, 1 - axis]) <= 1)
        line = line[np.argsort(delta[line, axis])]
        for index in np.linspace(0, len(line) - 1, min(12, len(line)), dtype=int):
            selected[int(inliers[line[index]])] = True
    for index in np.linspace(0, len(inliers) - 1, min(32, len(inliers)), dtype=int):
        selected[int(inliers[index])] = True
    return selected


def _point(relative, dz, classification, role, source_number=0):
    item = {
        'east': round(float(relative[0]), 4),
        'north': round(float(relative[1]), 4),
        'dz': round(float(dz), 4),
        'classification': int(classification),
        'role': role,
    }
    if source_number:
        item['source_id'] = str(int(source_number))
    return item


def _make_site(group, cloud, ground, ground_indices, settings):
    seed = group[0]
    center = cloud.xyz_m[seed.index, :2]
    low = []
    low_positions = []
    # Recompute every low return against one displayed reference plane.
    for candidate in group:
        index = candidate.index
        relative = cloud.xyz_m[index, :2] - center
        dz = cloud.xyz_m[index, 2] - seed.surface.z(relative)
        if dz < -settings.minimum_depth_m:
            low_positions.append(relative)
            if len(low) < 24:
                low.append(_point(relative, dz, cloud.classification[index], 'low', cloud.source_number[index]))
    # A candidate is evaluated using its own plane and therefore always anchors a site.
    if not low:
        relative = np.zeros(2)
        low = [_point(relative, -seed.depth, cloud.classification[seed.index],
                      'low', cloud.source_number[seed.index])]
        low_positions = [relative]
    spans = np.linalg.norm(np.asarray(low_positions) - low_positions[0], axis=1)
    distinct = bool(np.any(spans >= 0.15))
    ground_points = []
    for index in _select_ground_samples(ground, center, seed.surface.support):
        relative = ground[index, :2] - center
        dz = ground[index, 2] - seed.surface.z(relative)
        ground_points.append(_point(relative, dz, 2, 'ground', cloud.source_number[ground_indices[index]]))
    warnings = [
        f'Fitted ground: {len(seed.surface.support)} surrounding samples, residual scale {seed.surface.roughness:.2f} m.',
        'Low returns can be sensor noise, terrain breaks, or exposed surfaces. Field status is unknown.',
    ]
    if len(low_positions) > len(low):
        warnings.append('Viewer samples the deepest returns in this cluster.')
    if any(cloud.withheld[candidate.index] for candidate in group):
        warnings.append('The input contains returns marked withheld. Inspect them in the original point cloud.')
    if not distinct and len(low_positions) > 1:
        warnings.append('Low returns are effectively at one horizontal position. Independent support is unknown.')
    score = seed.depth / max(0.25, seed.surface.roughness) + (1.0 if distinct else 0.0)
    return {
        'x_m': float(center[0]),
        'y_m': float(center[1]),
        'stage': 'raw',
        'letter': 'A' if distinct else 'B',
        'source_label': 'Baseline suggestion',
        'points': low + ground_points,
        'warnings': warnings,
        'score': round(score, 3),
        'score_meaning': 'Reference-relative depth divided by local ground roughness (floor 0.25 m), with one point added for separated low returns.',
    }


def detect_returns(cloud, bounds_m, settings=ScanSettings()):
    """Return projected evidence sites and counts. All distances are in metres."""
    settings.validate()
    xyz = np.asarray(cloud.xyz_m)
    if (xyz.ndim != 2 or xyz.shape[1] != 3 or len(xyz) > MAX_CROP_POINTS
            or not np.isfinite(xyz).all()):
        raise ValueError('Scan expects at most 350,000 finite XYZ points')
    if any(np.asarray(field).shape != (len(xyz),) for field in
           (cloud.classification, cloud.source_number, cloud.withheld)):
        raise ValueError('Point metadata must match the XYZ rows')
    west, south, east, north = bounds_m
    if not (west < east and south < north and east - west <= 1_500 and north - south <= 1_500):
        raise ValueError('Use projected bounds no more than 1.5 km across')
    selected = (
        (xyz[:, 0] >= west) & (xyz[:, 0] <= east) &
        (xyz[:, 1] >= south) & (xyz[:, 1] <= north)
    )
    stats = {
        'crop_points': len(xyz),
        'ground_positions': 0,
        'distinct_possible_returns': 0,
        'coincident_returns_removed': 0,
        'proposed_returns': 0,
        'rejected_ground_fit': 0,
        'insufficient_depth': 0,
        'excessive_depth': 0,
        'anomalous_returns': 0,
        'clustered_sites': 0,
        'sites_retained': 0,
    }
    ground_mask = (cloud.classification == 2) & ~cloud.withheld
    ground_indices = _unique_positions(xyz, np.flatnonzero(ground_mask), 0.02)
    stats['ground_positions'] = len(ground_indices)
    if len(ground_indices) < settings.minimum_ground:
        raise ValueError('No usable class-2 ground support in the cropped input')
    ground = xyz[ground_indices]
    ground_tree = cKDTree(ground[:, :2])
    # Low-noise returns may carry useful evidence. Only class-2 points fit ground.
    # Prefer retaining the class-7 label if coincident points disagree.
    possible = np.flatnonzero(selected & np.isin(cloud.classification, [0, 1, 7]))
    is_low_noise = cloud.classification[possible] == 7
    ordered = np.concatenate((possible[is_low_noise], possible[~is_low_noise]))
    distinct = _unique_positions(xyz, ordered, 0.02)
    stats['distinct_possible_returns'] = len(distinct)
    stats['coincident_returns_removed'] = len(possible) - len(distinct)
    if not len(distinct):
        return [], stats
    distance, nearest = ground_tree.query(xyz[distinct, :2])
    approximate_depth = ground[nearest, 2] - xyz[distinct, 2]
    # Allow for the biggest accepted slope and its residual. Every shortlisted
    # point still needs a fresh annulus fit before it can become evidence.
    tolerance = settings.maximum_slope * distance + min(0.3, settings.maximum_roughness_m)
    proposed = distinct[
        (distance <= settings.outer_radius_m) &
        (approximate_depth + tolerance >= settings.minimum_depth_m)
    ]
    stats['proposed_returns'] = len(proposed)
    if len(proposed) > MAX_PROPOSALS:
        raise ValueError(f'Scan has {len(proposed):,} possible returns before ground fitting. Select a smaller area.')
    anomalies = []
    for index in proposed:
        surface = _fit_surface(xyz[index, :2], ground, ground_tree, settings)
        if surface is None:
            stats['rejected_ground_fit'] += 1
            continue
        depth = surface.intercept - xyz[index, 2]
        if depth > settings.maximum_depth_m:
            stats['excessive_depth'] += 1
        elif depth < max(settings.minimum_depth_m, 3 * surface.roughness):
            stats['insufficient_depth'] += 1
        else:
            anomalies.append(Return(int(index), float(depth), surface))
    stats['anomalous_returns'] = len(anomalies)
    if not anomalies:
        return [], stats
    anomalies.sort(key=lambda item: (-item.depth, *xyz[item.index, :2]))
    xy = np.asarray([xyz[item.index, :2] for item in anomalies])
    anomaly_tree = cKDTree(xy)
    assigned = set()
    sites = []
    for i, seed in enumerate(anomalies):
        if i in assigned:
            continue
        nearby = sorted(anomaly_tree.query_ball_point(xy[i], settings.cluster_radius_m))
        group_indices = [
            j for j in nearby if j not in assigned and
            (abs(anomalies[j].depth - seed.depth) <= 3.0 or np.linalg.norm(xy[j] - xy[i]) <= 0.15)
        ]
        assigned.update(group_indices)
        group = [anomalies[j] for j in group_indices]
        sites.append(_make_site(group, cloud, ground, ground_indices, settings))
    stats['clustered_sites'] = len(sites)
    sites.sort(key=lambda item: (-item['score'], item['x_m'], item['y_m']))
    sites = sites[:settings.maximum_sites]
    stats['sites_retained'] = len(sites)
    return sites, stats
