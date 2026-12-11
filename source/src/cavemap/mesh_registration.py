"""Explicit station-control registration with separate held-out check evidence."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np

from .register import Transform, umeyama
from .validation import assess_controls


@dataclass
class MeshRegistration:
    transform: Transform
    report: dict


def read_controls(path):
    path = Path(path)
    if path.stat().st_size > 1024 * 1024:
        raise ValueError('control JSON exceeds 1 MB limit')
    return json.loads(path.read_text())


def fit_controls(document, *, allow_scale=False):
    """Fit only rows marked fit; never use check rows to improve the fit.

    Scan points are in Z-up coordinates after input unit scaling, before local
    translation or registration. Target coordinates use the stated survey frame.
    The caller, not the software, establishes control provenance and units.
    """
    if not isinstance(document, dict) or document.get('schema') != 'terra-controls-1':
        raise ValueError('expected control schema terra-controls-1')
    if document.get('coordinate_convention') != 'z-up-after-unit-scale':
        raise ValueError('controls must explicitly use z-up-after-unit-scale coordinates')
    if document.get('target_coordinate_convention') != 'z-up-metres':
        raise ValueError('target controls must explicitly use z-up-metres coordinates')
    frame = document.get('target_frame')
    if not isinstance(frame, str) or not frame.strip() or len(frame) > 200:
        raise ValueError('controls require a target_frame description')
    rows = document.get('controls')
    if not isinstance(rows, list) or not 3 <= len(rows) <= 1000:
        raise ValueError('controls must contain 3 to 1000 rows')
    source, target, names, roles = [], [], [], []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('each control must be an object')
        identity, role = row.get('id'), row.get('role')
        if not isinstance(identity, str) or not identity.strip() or len(identity) > 200 or identity in names:
            raise ValueError('control IDs must be distinct nonempty strings')
        if role not in ('fit', 'check'):
            raise ValueError('each control role must be fit or check')
        try:
            a, b = np.asarray(row['scan'], float), np.asarray(row['survey'], float)
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError('control coordinates must be finite 3-vectors') from error
        if a.shape != (3,) or b.shape != (3,) or not np.isfinite(a).all() or not np.isfinite(b).all():
            raise ValueError('control coordinates must be finite 3-vectors')
        source.append(a); target.append(b); names.append(identity); roles.append(role)
    source, target = np.asarray(source), np.asarray(target)
    fit = np.array([r == 'fit' for r in roles])
    if fit.sum() < 3:
        raise ValueError('at least three fit controls are required')
    if (~fit).any():
        # Calling a reused fitted point a held-out check would manufacture
        # independent evidence. Reject duplicates in either coordinate frame.
        for points in (source, target):
            distance = np.linalg.norm(points[fit, None, :] - points[None, ~fit, :], axis=2)
            if np.any(distance <= 1e-6):
                raise ValueError('check controls must not reuse a fitted control point')
            checks = points[~fit]
            distances = np.linalg.norm(checks[:, None, :] - checks[None, :, :], axis=2)
            if np.any(distances[np.triu_indices(len(checks), 1)] <= 1e-6):
                raise ValueError('check controls must represent distinct held-out points')
    transform = umeyama(source[fit], target[fit], with_scale=allow_scale)
    residuals = np.linalg.norm(transform.apply(source) - target, axis=1)

    def summary(mask):
        if not mask.any():
            return {'count': 0, 'rms_m': None, 'max_m': None}
        return {'count': int(mask.sum()), 'rms_m': float(np.sqrt(np.mean(residuals[mask]**2))),
                'max_m': float(residuals[mask].max())}

    canonical = json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False)
    report = {'schema': 'terra-registration-1', 'controls_sha256': hashlib.sha256(canonical.encode()).hexdigest(),
              'target_frame': frame, 'coordinate_convention': document['coordinate_convention'],
              'target_coordinate_convention': document['target_coordinate_convention'],
              'rotation': transform.R.tolist(), 'translation': transform.t.tolist(), 'scale': transform.s,
              'fit': summary(fit), 'held_out_checks': summary(~fit),
              'residuals': [{'id': name, 'role': role, 'residual_m': float(error)}
                            for name, role, error in zip(names, roles, residuals)],
              'provenance': 'User-supplied controls; measurement independence and units require human verification.',
              'accuracy_statement': 'Fit residuals are not independent accuracy evidence.'}
    report['validation'] = assess_controls(document, report)
    return MeshRegistration(transform, report)
