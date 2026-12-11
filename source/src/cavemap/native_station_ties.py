"""Bind an already registered draft to an explicit adjusted-station snapshot.

Native anchors use target survey positions, never fitted scan marks: Therion
otherwise performs another nonlinear warp. Check stations are display-only.
https://github.com/therion/therion/blob/v6.3.4/thbook/ch02.tex
"""
from __future__ import annotations

import hashlib
import json
import re

import numpy as np

from .mesh_registration import fit_controls

STATION_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}\Z')
REFERENCE_SURVEY = 'terra_reference'
TRANSFORM_ORDER = ['scene instances', 'axis rotation', 'unit scale',
                   'explicit control similarity (if supplied)', 'local translation']


def _json_default(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return value.item()
    raise TypeError(type(value).__name__)


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False, default=_json_default)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError('Station frame provenance must be finite JSON') from error


def coordinate_frame_digest(transform, registration):
    """Digest placed in draft config, which is bound to every exported review."""
    return hashlib.sha256(canonical({'transform': transform, 'registration': registration}).encode()).hexdigest()


def _array(value, shape, description):
    try:
        a = np.asarray(value, dtype=float)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f'{description} must contain finite coordinates') from error
    if a.shape != shape or not np.isfinite(a).all():
        raise ValueError(f'{description} must contain finite coordinates of shape {shape}')
    return a


def bind_stations(manifest, controls, stations, document):
    """Validate explicit control→station bindings before emitting any native files.

    The station catalog is an adjusted coordinate snapshot, not raw observations
    or inferred connectivity. No loop adjustment or coordinate-system conversion
    occurs here. Unknown north remains unknown.
    """
    registration, transform, config = (manifest.get(k) for k in ('registration', 'transform', 'config'))
    if not isinstance(registration, dict) or not isinstance(transform, dict) or not isinstance(config, dict):
        raise ValueError('Station-linked native export requires a draft generated with explicit controls')
    digest = config.get('coordinate_frame_sha256')
    if not isinstance(digest, str):
        raise ValueError('Registered draft lacks a review-bound coordinate frame; regenerate the draft with controls')
    if coordinate_frame_digest(transform, registration) != digest:
        raise ValueError('Coordinate frame does not match the reviewed draft binding')
    allow_scale = config.get('registration_scale')
    if type(allow_scale) is not bool:
        raise ValueError('Registered draft must declare registration_scale')
    recomputed = fit_controls(controls, allow_scale=allow_scale)
    if (recomputed.report['controls_sha256'] != registration.get('controls_sha256') or
            recomputed.report['controls_sha256'] != config.get('controls_sha256')):
        raise ValueError('Original controls do not match this registered draft')
    # Also compare fit/check evidence, policy and provenance. A hand-edited
    # report must never override the result computed from the original controls.
    if canonical(recomputed.report) != canonical(registration):
        raise ValueError('Registration transform or evidence differs from the original control fit; regenerate and review the draft with this runtime')
    if recomputed.report['validation']['status'] == 'failed':
        raise ValueError('Control validation failed; station-linked export withheld')
    if transform.get('order') != TRANSFORM_ORDER:
        raise ValueError('Unsupported source coordinate transform order')
    unit = config.get('unit_scale')
    if type(unit) not in (int, float) or not np.isfinite(unit) or unit <= 0 or transform.get('unit_scale') != unit:
        raise ValueError('Source unit scaling differs from the reviewed draft configuration')
    source_geometry = manifest.get('source_geometry')
    if not isinstance(source_geometry, dict):
        raise ValueError('Source axis-conversion evidence is missing')
    rotated = source_geometry.get('y_up_to_z_up')
    if type(rotated) is not bool:
        raise ValueError('Source axis-conversion evidence is missing')
    axis = _array(transform.get('rotation_matrix'), (3, 3), 'Source axis rotation')
    expected_axis = np.array([[1,0,0], [0,0,-1], [0,1,0]]) if rotated else np.eye(3)
    if not np.array_equal(axis, expected_axis):
        raise ValueError('Source axis rotation disagrees with loaded source evidence')
    if config.get('y_up') is not None and config['y_up'] != rotated:
        raise ValueError('Source axis rotation disagrees with the explicit up-axis configuration')
    local_translation = _array(transform.get('local_translation_after_registration'), (3,), 'Draft localization')
    if not isinstance(document, dict) or document.get('schema') != 'terra-station-bindings-1':
        raise ValueError('Expected explicit terra-station-bindings-1 document')
    if document.get('target_frame') != registration['target_frame']:
        raise ValueError('Station bindings and controls must name the same target coordinate frame')
    provenance = document.get('reference_provenance')
    if not isinstance(provenance, str) or not provenance.strip() or len(provenance) > 2000:
        raise ValueError('Station bindings require adjusted-coordinate source/date/uncertainty provenance')
    north = document.get('north_reference', 'unknown')
    if north not in ('unknown', 'local', 'grid', 'true'):
        raise ValueError('north_reference must be unknown, local, grid or true')
    if not isinstance(stations, dict) or not 3 <= len(stations) <= 10000:
        raise ValueError('Adjusted station catalog must contain 3 to 10000 stations')
    catalog = {}
    for name, xyz in stations.items():
        if not isinstance(name, str) or not name or len(name) > 200:
            raise ValueError('Adjusted station identities must be nonempty strings')
        catalog[name] = _array(xyz, (3,), 'Adjusted station')
    rows = document.get('bindings')
    source = {row['id']: row for row in controls['controls']}
    if not isinstance(rows, list) or len(rows) != len(source):
        raise ValueError('Explicit station bindings must cover every fit and check control exactly once')
    identities, names, bound = set(), set(), []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'control_id', 'station_name'}:
            raise ValueError('Each station binding requires exactly control_id and station_name')
        identity, name = row['control_id'], row['station_name']
        if not isinstance(identity, str) or identity not in source or identity in identities:
            raise ValueError('Station binding control IDs must be distinct original controls')
        if not isinstance(name, str) or not STATION_NAME.fullmatch(name) or name in names or name not in catalog:
            raise ValueError('Native station names must be distinct catalog identities using letters, digits, underscore, dot or hyphen')
        target = np.asarray(source[identity]['survey'], dtype=float)
        if not np.allclose(catalog[name], target, atol=1e-8, rtol=0):
            raise ValueError('Adjusted station coordinates differ from their original control target; rebuild with consistent controls')
        local = catalog[name] + local_translation
        if np.max(np.abs(local)) > 1_000_000:
            raise ValueError('Native station coordinates exceed the local drawing budget')
        identities.add(identity); names.add(name)
        bound.append({'control_id': identity, 'station_name': name, 'role': source[identity]['role'],
                      'survey_xyz': catalog[name].tolist(), 'draft_xyz': local.tolist(),
                      'transformed_scan_xyz': (recomputed.transform.apply(np.array([source[identity]['scan']]))[0] + local_translation).tolist()})
    anchors = np.array([b['draft_xyz'][:2] for b in bound if b['role'] == 'fit'])
    if np.max(np.linalg.norm(anchors-anchors[0], axis=1)) <= 1e-6:
        raise ValueError('Plan station anchors must have distinct projected positions')
    report = {'schema': 'terra-native-station-ties-1', 'coordinate_frame_sha256': digest,
              'controls_sha256': recomputed.report['controls_sha256'],
              'station_catalog_sha256': hashlib.sha256(canonical(catalog).encode()).hexdigest(),
              'bindings_sha256': hashlib.sha256(canonical(document).encode()).hexdigest(),
              'target_frame': document['target_frame'], 'reference_provenance': provenance,
              'north_reference': north, 'north_arrow': 'suppressed; no geographic orientation inferred',
              'station_coordinate_unit': 'supplied survey metre', 'stations': bound,
              'source_catalog_station_count': len(catalog), 'exported_station_count': len(bound),
              'anchor_semantics': 'Adjusted survey targets projected into the already registered draft; these are not scan-picked station marks.',
              'check_semantics': 'Held-out checks remain excluded from fitting and native scrap transformation; displayed via scrap stations only.',
              'localization': 'draft_xyz = survey_xyz + local_translation_after_registration; no second rotation or scale',
              'shots_created': 0, 'registration_validation': recomputed.report['validation'],
              'accuracy_statement': 'Native coordinate ties preserve the supplied survey frame; they do not validate field accuracy or navigation.'}
    return {'stations': bound, 'report': report, 'local_translation': local_translation}


def survey_snapshot(ties):
    """Therion fixes preserve supplied adjusted coordinates, without inventing legs."""
    lines = ['encoding utf-8', '# Adjusted coordinate snapshot, not raw survey observations.',
             '# Fix means preserve supplied coordinates computationally, not zero measurement uncertainty.',
             '# Original station identities/provenance and fit/check evidence are in therion-report.json.',
             f'survey {REFERENCE_SURVEY}', ' centreline', '  units length meters']
    for station in ties['stations']:
        xyz = ' '.join(format(v, '.17g') for v in station['survey_xyz'])
        lines.append(f'  fix {station["station_name"]} {xyz}')
    return '\n'.join([*lines, ' endcentreline', 'endsurvey', ''])
