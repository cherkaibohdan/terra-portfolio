import copy
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'terra_uncertainty_circle.py'
spec = importlib.util.spec_from_file_location('terra_uncertainty_circle', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def sheet(**changes):
    return {'controls': [{'x': x, 'y': y, 'lat': 0.1 - y * 0.00002, 'lon': 0.1 + x * 0.00002}
                        for x, y in [(0, 0), (100, 0), (0, 100), (100, 100), (55, 60)]],
            'pin': {'x': 50, 'y': 50, 'uncertainty_px': 20},
            'control_accuracy_m': 25, **changes}


def test_circle_exposes_uncertainty_with_an_independent_control_check():
    accurate = module.circle(sheet())
    assert accurate['lat'] == 0.099
    assert accurate['lon'] == 0.101
    assert 70 <= accurate['radius_m'] <= 75
    drift = copy.deepcopy(sheet())
    drift['controls'][0]['lon'] += 0.0005
    distorted = module.circle(drift)
    assert distorted['maximum_held_out_control_error_m'] > 40
    assert distorted['radius_m'] > accurate['radius_m']


def test_extrapolation_and_line_control_are_rejected():
    with pytest.raises(ValueError, match='inside'):
        module.circle(sheet(pin={'x': 150, 'y': 50, 'uncertainty_px': 4}))
    flat = sheet()
    for i, point in enumerate(flat['controls']):
        point['x'] = i
        point['y'] = i
    with pytest.raises(ValueError, match='cover an area'):
        module.circle(flat)
