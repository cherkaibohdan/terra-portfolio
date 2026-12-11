"""Evidence checks for a reviewable draft; never a navigation certification."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np


def pipeline_fingerprint():
    """Hash actual Python sources, including uncommitted edits in shared checkouts."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(__file__).parent.glob('*.py'))}


def assess_controls(document, report):
    """Check declared tolerances without fitting, tuning or discarding check points.

    A policy is supplied with the control document, not selected to make a run
    pass. Independence/provenance are operator declarations, not verified facts.
    Even a passing result applies only at the supplied check points.
    """
    result = {'status': 'unvalidated', 'scope': 'supplied control points only',
              'navigation': 'not_validated', 'reasons': [], 'policy': None}
    policy = document.get('validation')
    if policy is None:
        result['reasons'].append('No predeclared control error tolerances and provenance supplied.')
        return result
    if not isinstance(policy, dict):
        raise ValueError('validation must be an object')
    allowed = {'max_fit_error_m', 'max_check_error_m', 'min_check_count',
               'independent_measurements', 'reference_provenance'}
    if set(policy) != allowed:
        raise ValueError('validation requires exactly: ' + ', '.join(sorted(allowed)))
    for key in ('max_fit_error_m', 'max_check_error_m'):
        value = policy[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value) or value <= 0:
            raise ValueError(f'{key} must be finite and positive')
    count = policy['min_check_count']
    if isinstance(count, bool) or not isinstance(count, int) or not 3 <= count <= 997:
        raise ValueError('min_check_count must be an integer from 3 to 997')
    if not isinstance(policy['independent_measurements'], bool):
        raise ValueError('independent_measurements must be a boolean')
    provenance = policy['reference_provenance']
    if not isinstance(provenance, str) or not provenance.strip() or len(provenance) > 2000:
        raise ValueError('reference_provenance must describe measurement source, date and uncertainty')
    result['policy'] = dict(policy)
    failures, missing = [], []
    if report['fit']['max_m'] > policy['max_fit_error_m']:
        failures.append('A fitted control exceeds max_fit_error_m.')
    checks = report['held_out_checks']
    if checks['count'] and checks['max_m'] > policy['max_check_error_m']:
        failures.append('A held-out control exceeds max_check_error_m.')
    if checks['count'] < count:
        missing.append(f'Need at least {count} distinct held-out checks; received {checks["count"]}.')
    if not policy['independent_measurements']:
        missing.append('Reference measurements are not declared independent of the scan.')
    if checks['count'] >= 3:
        for frame in ('scan', 'survey'):
            points = np.array([r[frame] for r in document['controls'] if r['role'] == 'check'])
            singular = np.linalg.svd(points - points.mean(0), compute_uv=False)
            if singular[1] <= max(1e-6, singular[0] * 1e-3):
                missing.append(f'Held-out {frame} points are nearly collinear; spatial checking is inadequate.')
    result['status'] = 'failed' if failures else ('unvalidated' if missing else 'checks_within_tolerance')
    result['reasons'] = failures + missing + [
        'Unmeasured passages, obstacles, connectivity and changes since scanning remain unvalidated.',
        'Operator-declared provenance and tolerances require surveyor review.']
    return result


def inspect_draft(directory):
    """Verify a run's required artifacts against its manifest before review.

    Hashes detect missing, edited or mixed-run artifacts; they are not signatures
    and do not establish that geometry or operator declarations are correct.
    """
    directory = Path(directory)
    path = directory / 'manifest.json'
    if path.stat().st_size > 10 * 1024 * 1024:
        raise ValueError('manifest exceeds 10 MB')
    def reject_constant(value):
        raise ValueError(f'non-finite JSON value: {value}')
    manifest = json.loads(path.read_text(), parse_constant=reject_constant)
    if not isinstance(manifest, dict) or manifest.get('schema') != 'terra-draft-1':
        raise ValueError('expected terra-draft-1 manifest')
    expected = {'draft.svg', 'features.json', 'sections.json', 'review.html'}
    hashes = manifest.get('outputs', {})
    if not isinstance(hashes, dict) or set(hashes) != expected:
        raise ValueError('manifest must list all four required draft artifacts')
    failures = []
    for name in sorted(expected):
        digest = hashlib.sha256()
        artifact = directory / name
        if artifact.is_symlink() or not artifact.is_file():
            failures.append(f'{name}: missing or linked artifact')
            continue
        with artifact.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        if hashes[name] != digest.hexdigest():
            failures.append(f'{name}: content differs from this run manifest')
    integrity_failed = bool(failures)
    control = (manifest.get('registration') or {}).get('validation', {'status': 'unvalidated'})
    if control.get('status') == 'failed':
        failures.append('Control errors exceed the declared tolerance.')
    return {'schema': 'terra-draft-check-1',
            'status': 'blocked' if failures else 'draft_requires_review',
            'artifact_integrity': 'failed' if integrity_failed else 'matched',
            'navigation': 'not_validated', 'control_check_status': control.get('status', 'unvalidated'),
            'failures': failures, 'limitations': [
                'Artifact integrity is not accuracy validation.',
                'Candidate decisions do not approve walls, clearance, topology or navigation.',
                'Independent measured coverage and surveyor acceptance are still required.']}
