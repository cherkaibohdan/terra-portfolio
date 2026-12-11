import copy

import numpy as np
import pytest

from cavemap.mesh_registration import fit_controls


def controls():
    source = np.array([[0,0,0],[4,0,0],[0,3,0],[1,2,1],[3,1,2]], float)
    angle = np.radians(37)
    rotation = np.array([[np.cos(angle),-np.sin(angle),0],[np.sin(angle),np.cos(angle),0],[0,0,1]])
    target = 1.03 * source @ rotation.T + [500, -400, 12]
    doc = {'schema': 'terra-controls-1', 'coordinate_convention': 'z-up-after-unit-scale',
           'target_coordinate_convention': 'z-up-metres',
           'target_frame': 'synthetic survey metres', 'controls': [
               {'id': f's{i}', 'scan': a.tolist(), 'survey': b.tolist(), 'role': 'fit' if i < 3 else 'check'}
               for i, (a,b) in enumerate(zip(source,target))]}
    return doc, source, target


def test_explicit_controls_recover_transform_and_report_independent_checks():
    doc, source, target = controls()
    result = fit_controls(doc, allow_scale=True)
    np.testing.assert_allclose(result.transform.apply(source), target, atol=1e-9)
    assert result.report['fit']['count'] == 3
    assert result.report['held_out_checks']['count'] == 2
    assert result.report['held_out_checks']['max_m'] < 1e-9
    assert 'not independent' in result.report['accuracy_statement']


def test_bad_check_does_not_move_fit():
    doc, source, target = controls()
    clean = fit_controls(doc, allow_scale=True)
    doc['controls'][4]['survey'][2] += 2
    result = fit_controls(doc, allow_scale=True)
    np.testing.assert_allclose(result.transform.R, clean.transform.R)
    np.testing.assert_allclose(result.transform.t, clean.transform.t)
    assert result.report['held_out_checks']['max_m'] == pytest.approx(2)
    assert result.report['fit']['max_m'] < 1e-9


def test_no_held_out_checks_is_not_accuracy():
    doc, _, _ = controls()
    doc['controls'] = doc['controls'][:3]
    result = fit_controls(doc, allow_scale=True)
    assert result.report['held_out_checks'] == {'count':0, 'rms_m':None, 'max_m':None}


@pytest.mark.parametrize('defect', ['duplicate_id','reused_check','duplicate_check','collinear','nan','frame','target_frame','role','few_fit'])
def test_invalid_or_false_held_out_controls_rejected(defect):
    doc, _, _ = controls()
    if defect == 'duplicate_id': doc['controls'][1]['id'] = 's0'
    if defect == 'reused_check': doc['controls'][4]['scan'] = doc['controls'][0]['scan']
    if defect == 'duplicate_check': doc['controls'][4]['survey'] = doc['controls'][3]['survey']
    if defect == 'collinear': doc['controls'][2]['scan'] = [8,0,0]
    if defect == 'nan': doc['controls'][0]['scan'][0] = float('nan')
    if defect == 'frame': del doc['coordinate_convention']
    if defect == 'target_frame': del doc['target_coordinate_convention']
    if defect == 'role': doc['controls'][0]['role'] = 'reference'
    if defect == 'few_fit': doc['controls'][0]['role'] = 'check'
    with pytest.raises(ValueError): fit_controls(doc)
