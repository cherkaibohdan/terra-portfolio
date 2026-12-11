import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    'terra_raw_rank', Path(__file__).resolve().parents[1] / 'scripts' / 'terra_raw_rank.py',
)
ranker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ranker)


def fixtures(root, overlapping=False, reference=False):
    cases = []
    for group in range(3):
        sites = []
        values = {}
        for i in range(12):
            ident = f'candidate-{i}'
            positive = i % 2 == 0
            stage = 'reference' if reference and group == 0 and i == 0 else 'raw'
            points = [{'east': 0, 'north': 0, 'dz': -4 if positive else -1,
                       'role': 'low', 'classification': 7}]
            sites.append({'id': ident, 'stage': stage, 'letter': 'B', 'points': points, 'score': 12 - i,
                          'lat': 34 + (0 if overlapping else group) * 0.1 + i * 0.0001, 'lon': -98})
            values[ident] = 'unknown' if i == 11 else 'confirmed_target' if positive else 'confirmed_non_target'
        batch = {'schema_version': 1, 'source': {'run_id': str(group), 'vertical_unit': 'm', 'kind': 'synthetic',
                                                'processor': 'Terra raw returns fixture'}, 'sites': sites}
        labels = {'basis': 'synthetic_fixture', 'run_id': str(group), 'labels': values}
        for name, payload in [('batch', batch), ('labels', labels)]:
            (root / f'{name}-{group}.json').write_text(json.dumps(payload))
        cases.append({'property_id': str(group), 'partition': 'train' if group < 2 else 'holdout',
                      'batch': f'batch-{group}.json', 'labels': f'labels-{group}.json'})
    manifest = root / 'manifest.json'
    manifest.write_text(json.dumps({'schema_version': 1, 'properties': cases}))
    return manifest


def test_train_holds_out_whole_property_and_distinguishes_unknown(tmp_path):
    path = fixtures(tmp_path)
    with pytest.raises(ValueError, match='matching'):
        ranker.load_manifest(path)
    groups, separation = ranker.load_manifest(path, allow_synthetic=True)
    report = ranker.train(groups, separation, budget=6, synthetic=True)
    assert report['status'] == 'synthetic_pipeline_check'
    assert report['train_field_labels'] == 22
    metrics = report['held_out_metrics'][0]
    assert metrics['baseline']['recovered_confirmed_targets'] == 3
    assert metrics['trained']['recovered_confirmed_targets'] == 6
    all_results = ranker.train(groups, separation, budget=12, synthetic=True)['held_out_metrics'][0]['trained']
    assert all_results['unreviewed'] == 1 and all_results['field_reviewed'] == 11


@pytest.mark.parametrize('option,match', [('overlapping', '1 km'), ('reference', 'Reference')])
def test_does_not_train_on_neighboring_or_reference_data(tmp_path, option, match):
    with pytest.raises(ValueError, match=match):
        ranker.load_manifest(fixtures(tmp_path, **{option: True}), allow_synthetic=True)
