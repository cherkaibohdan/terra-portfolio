"""Acceptance coverage for the opt-in review workflow and its privacy boundary."""
import copy
import json
from pathlib import Path
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from api import create_app
from test_server import ORIGIN, promote, register

ROOT = '/api/raw-evidence/batches'
FIXTURE = Path(__file__).parent / 'raw_evidence_static' / 'raw-evidence.json'


def fixture():
    return json.loads(FIXTURE.read_text(encoding='utf-8'))


def client(app, email=None):
    result = TestClient(app, headers={'Origin': ORIGIN})
    if email:
        register(result, email)
    return result


@pytest.fixture
def workspace(tmp_path):
    app = create_app(tmp_path, ORIGIN, raw_evidence_enabled=True)
    return app, client(app, 'reviewer@example.test')


def import_batch(owner, payload):
    response = owner.post(ROOT, json=payload)
    assert response.status_code == 200, response.text
    return ROOT + '/' + response.json()['batch']['id']


def review(owner, url, **changes):
    original = owner.get(url).json()
    return owner.put(url, json={'review': 'keep', 'outcome': 'unknown', 'note': '', 'priority': None,
                                'version': original['version'], **changes})


def test_opt_in_and_no_private_exports_to_other_accounts(tmp_path):
    plain = create_app(tmp_path / 'plain', ORIGIN)
    assert client(plain).get('/raw-evidence.html').status_code == 404
    assert client(plain).get(ROOT).status_code == 404
    app = create_app(tmp_path / 'enabled', ORIGIN, raw_evidence_enabled=True)
    anon = client(app)
    owner = client(app, 'one@example.test')
    admin = client(app, 'two@example.test')
    promote(app, admin.get('/api/session').json()['user']['id'])
    data = fixture()
    data['source']['kind'] = 'precomputed'
    batch_url = import_batch(owner, data)
    site_url = batch_url + '/sites/Cluster'
    assert owner.get('/api/leads/status').json()['raw_evidence'] is True
    assert owner.get('/raw-evidence.html').status_code == 200
    assert review(owner, site_url, priority=3).status_code == 200
    for url in (batch_url, site_url, batch_url + '/export.gpx', batch_url + '/export.geojson'):
        assert anon.get(url).status_code == 401
        assert admin.get(url).status_code == 404
    assert admin.get(ROOT).json() == {'batches': []}
    assert admin.delete(batch_url).status_code == 404
    assert admin.put(site_url, json={'review': 'keep', 'outcome': 'unknown', 'version': 1}).status_code == 404
    response = owner.get(site_url)
    assert response.headers['cache-control'] == 'no-store'
    assert not any(place['name'] == 'Cluster' for place in anon.get('/api/places').json()['places'])


def test_import_review_restart_idempotence_and_stale_tab(tmp_path):
    app = create_app(tmp_path, ORIGIN, raw_evidence_enabled=True)
    owner = client(app, 'one@example.test')
    data = fixture()
    batch = import_batch(owner, data)
    site = batch + '/sites/Single-return'
    assert review(owner, site, priority=5, note='Review note').status_code == 200
    assert review(owner, site, version=1).status_code == 409
    assert review(owner, site, outcome='cave_confirmed', note='Fabricated').status_code == 422
    assert owner.get(batch + '/export.gpx').status_code == 409
    assert owner.post(ROOT, json=data).json()['reused'] is True
    restarted = client(create_app(tmp_path, ORIGIN, raw_evidence_enabled=True))
    restarted.cookies.update(owner.cookies)
    reloaded = restarted.get(site).json()
    assert (reloaded['review'], reloaded['priority'], reloaded['note'], reloaded['outcome']) == ('keep', 5, 'Review note', 'unknown')
    assert reloaded['support'] == {'returns': 1, 'depth': 1.6, 'pulses': None, 'sources': None, 'acquisitions': None}
    assert owner.delete(batch).status_code == 200
    assert restarted.get(site).status_code == 404


def test_reference_uncertain_and_creek_excluded_from_private_ranked_exports(workspace):
    _, owner = workspace
    data = fixture()
    data['source']['kind'] = 'precomputed'
    data['sites'] += [
        dict(data['sites'][1], id='Creek', letter='S'),
        dict(data['sites'][1], id='Unsure', letter='?'),
    ]
    data['sites'][2]['letter'] = 'A'
    batch = import_batch(owner, data)
    for item in data['sites']:
        site = batch + '/sites/' + item['id']
        assert review(owner, site, priority=5 if item['letter'] == 'B' else 1).status_code == 200
    assert review(owner, batch + '/sites/Cluster', outcome='cave_confirmed').status_code == 422
    assert review(owner, batch + '/sites/Cluster', outcome='inconclusive', note='Field visit was inconclusive.').status_code == 200
    geo = owner.get(batch + '/export.geojson')
    assert geo.headers['content-type'].startswith('application/geo+json')
    assert [f['properties']['site_id'] for f in geo.json()['features']] == ['Single-return', 'Cluster']
    gpx = ElementTree.fromstring(owner.get(batch + '/export.gpx').text)
    assert len(gpx.findall('{*}wpt')) == 2
    assert 'Creek' not in ElementTree.tostring(gpx, encoding='unicode')


def test_coincident_class_seven_samples_and_source_counts(workspace):
    _, owner = workspace
    data = fixture()
    site = data['sites'][0]
    duplicate = dict(site['points'][-1], pulse_id='different-pulse', source_id='new-source', acquisition_id='unverified')
    site['points'].append(duplicate)
    imported = owner.get(import_batch(owner, data) + '/sites/Cluster').json()
    assert imported['points'][-1] == duplicate
    assert imported['support'] == {'returns': 2, 'depth': 3.8, 'pulses': 2, 'sources': 1, 'acquisitions': None}
    assert any('class 7' in warning for warning in imported['warnings'])
    assert any('Coincident' in warning for warning in imported['warnings'])


@pytest.mark.parametrize('field,value', [
    ('horizontal_unit', 'degrees'), ('vertical_unit', 'unknown'), ('source_crs', 'unknown'), ('reference_surface', ''),
])
def test_bad_reference_metadata_rejects_entire_batch(workspace, field, value):
    _, owner = workspace
    data = fixture()
    data['source'][field] = value
    assert owner.post(ROOT, json=data).status_code == 422
    assert owner.get(ROOT).json()['batches'] == []


def test_low_role_does_not_contradict_reference_offset(workspace):
    _, owner = workspace
    data = fixture()
    data['sites'][0]['points'][-1]['dz'] = 0.1
    assert owner.post(ROOT, json=data).status_code == 422
    assert owner.get(ROOT).json()['batches'] == []


def test_validation_limits_and_path_safe_ids(workspace):
    _, owner = workspace
    data = fixture()
    for changes in ({'id': '..'}, {'letter': []}, {'lat': 100}, {'source_x': 20}, {'points': []}):
        invalid = copy.deepcopy(data)
        invalid['sites'][0].update(changes)
        assert owner.post(ROOT, json=invalid).status_code == 422
    assert owner.post(ROOT, content=b' ' * (512 * 1024 + 1)).status_code == 413
    assert owner.get(ROOT).json()['batches'] == []
