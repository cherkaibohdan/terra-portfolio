import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest
import trimesh

from cavemap.draft import DraftConfig, build_mesh_draft
from cavemap.mesh_registration import fit_controls
from cavemap.validation import inspect_draft


def control_document():
    points = [[0, 0, 0], [4, 0, 0], [0, 4, 0], [1, 1, 1], [3, 1, 1], [1, 3, 1]]
    return {'schema': 'terra-controls-1', 'coordinate_convention': 'z-up-after-unit-scale',
            'target_coordinate_convention': 'z-up-metres', 'target_frame': 'synthetic test frame',
            'controls': [{'id': str(i), 'role': 'fit' if i < 3 else 'check',
                          'scan': p, 'survey': (np.array(p) + [10, 20, 30]).tolist()}
                         for i, p in enumerate(points)],
            'validation': {'max_fit_error_m': .1, 'max_check_error_m': .2, 'min_check_count': 3,
                           'independent_measurements': True,
                           'reference_provenance': 'Analytic fixture only; exact synthetic coordinates.'}}


def test_perfect_fit_does_not_hide_bad_holdout_or_drop_it():
    controls = control_document()
    clean = fit_controls(controls)
    controls['controls'][-1]['survey'][2] += 2
    result = fit_controls(controls)
    np.testing.assert_allclose(result.transform.t, clean.transform.t)
    assert result.report['fit']['max_m'] < 1e-10
    assert result.report['held_out_checks']['max_m'] == pytest.approx(2)
    assert result.report['validation']['status'] == 'failed'
    assert result.report['validation']['navigation'] == 'not_validated'


def test_passing_checks_never_certify_navigation():
    report = fit_controls(control_document()).report
    assert report['validation']['status'] == 'checks_within_tolerance'
    assert report['validation']['navigation'] == 'not_validated'
    assert report['validation']['scope'] == 'supplied control points only'


@pytest.mark.parametrize('defect', ['missing_policy', 'nonindependent', 'few_checks', 'collinear'])
def test_inadequate_evidence_cannot_pass(defect):
    doc = control_document()
    if defect == 'missing_policy': del doc['validation']
    if defect == 'nonindependent': doc['validation']['independent_measurements'] = False
    if defect == 'few_checks': doc['controls'] = doc['controls'][:-1]
    if defect == 'collinear':
        for i, row in enumerate(doc['controls'][3:]):
            row['scan'] = [1 + i, 1, 1]
            row['survey'] = [11 + i, 21, 31]
    assert fit_controls(doc).report['validation']['status'] == 'unvalidated'


@pytest.mark.parametrize('key,value', [('max_check_error_m', float('nan')), ('max_fit_error_m', 0),
    ('min_check_count', 1), ('min_check_count', True), ('reference_provenance', ''),
    ('independent_measurements', 'yes'), ('typo_tolerance', .1)])
def test_invalid_policy_rejected(key, value):
    doc = control_document()
    doc['validation'][key] = value
    with pytest.raises(ValueError): fit_controls(doc)


def test_known_bad_registration_cannot_create_a_draft(tmp_path):
    source = tmp_path / 'room.obj'
    source.write_text(trimesh.exchange.obj.export_obj(trimesh.creation.box(extents=[4, 4, 2])))
    doc = control_document()
    doc['controls'][-1]['survey'][2] += 2
    with pytest.raises(ValueError, match='draft withheld'):
        build_mesh_draft(source, tmp_path / 'out', DraftConfig(max_samples=1000), controls=doc)
    assert not (tmp_path / 'out').exists()


@pytest.fixture
def artifacts(tmp_path):
    outputs = {}
    for name in ('draft.svg', 'features.json', 'sections.json', 'review.html'):
        (tmp_path / name).write_text('synthetic-' + name)
        outputs[name] = hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
    (tmp_path / 'manifest.json').write_text(json.dumps({'schema': 'terra-draft-1', 'outputs': outputs}))
    return tmp_path


def test_integrity_is_separate_from_accuracy_and_missing_artifact_blocks(artifacts):
    result = inspect_draft(artifacts)
    assert result['artifact_integrity'] == 'matched'
    assert result['navigation'] == 'not_validated'
    assert result['control_check_status'] == 'unvalidated'
    (artifacts / 'sections.json').unlink()
    result = inspect_draft(artifacts)
    assert result['status'] == 'blocked'


def test_mixed_or_edited_runs_are_blocked(artifacts):
    (artifacts / 'draft.svg').write_text('changed map')
    assert inspect_draft(artifacts)['status'] == 'blocked'


def test_omitting_hash_does_not_bypass_validation(artifacts):
    path = artifacts / 'manifest.json'
    manifest = json.loads(path.read_text())
    del manifest['outputs']['sections.json']
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='all four'):
        inspect_draft(artifacts)


def test_control_failure_is_separate_from_artifact_integrity(artifacts):
    path = artifacts / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest['registration'] = {'validation': {'status': 'failed'}}
    path.write_text(json.dumps(manifest))
    result = inspect_draft(artifacts)
    assert result['status'] == 'blocked'
    assert result['artifact_integrity'] == 'matched'


def test_navigation_requirement_exits_nonzero_even_for_intact_draft(artifacts):
    script = Path(__file__).resolve().parents[1] / 'scripts/validate_draft.py'
    run = subprocess.run([sys.executable, str(script), str(artifacts), '--require-navigation'],
                         capture_output=True, text=True)
    assert run.returncode == 1
    assert json.loads(run.stdout)['navigation'] == 'not_validated'
