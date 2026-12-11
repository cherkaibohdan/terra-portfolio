"""Waypoint connections survive storage without accepting dangling map links."""
import copy
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import create_app
from store import geometry, place_document


def network():
    return {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [0.01, 0.01]},
         'properties': {'id': 'entry-a', 'role': 'entrance', 'name': 'Entrance'}},
        {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [0.02, 0.02]},
         'properties': {'id': 'bend', 'role': 'waypoint', 'name': 'Bend'}},
        {'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [0.03, 0.01]},
         'properties': {'id': 'exit-b', 'role': 'exit', 'name': 'Exit'}},
        {'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': [[0.01, 0.01], [0.02, 0.02]]},
         'properties': {'from': 'entry-a', 'to': 'bend', 'name': 'First segment'}},
        {'type': 'Feature', 'geometry': {'type': 'LineString', 'coordinates': [[0.02, 0.02], [0.03, 0.01]]},
         'properties': {'from': 'bend', 'to': 'exit-b', 'name': 'Second segment'}},
    ]}


def test_network_round_trip_and_order_independence():
    data = network()
    original = copy.deepcopy(data)
    clean = geometry(data)
    assert data == original
    assert geometry(clean) == clean
    assert [f['properties']['role'] for f in clean['features'][:3]] == ['entrance', 'waypoint', 'exit']
    data['features'].reverse()
    assert geometry(data)['features'][0]['properties']['to'] == 'exit-b'


@pytest.mark.parametrize('change', [
    lambda f: f[0]['properties'].update(id=''),
    lambda f: f[0]['properties'].update(id='x' * 65),
    lambda f: f[0]['properties'].update(id='<bad>'),
    lambda f: f[1]['properties'].update(id='entry-a'),
    lambda f: f[0]['properties'].update(role='safe exit'),
    lambda f: f[0]['properties'].update(role=[]),
    lambda f: f[3]['properties'].update(to='missing'),
    lambda f: f[3]['properties'].update(to='entry-a'),
    lambda f: f[3]['properties'].pop('to'),
    lambda f: f[3]['geometry']['coordinates'].__setitem__(0, [0, 0]),
    lambda f: f[0]['properties'].update({'from': 'entry-a', 'to': 'bend'}),
])
def test_invalid_network_is_rejected(change):
    data = network()
    change(data['features'])
    with pytest.raises(ValueError):
        geometry(data)


def test_legacy_geometry_without_waypoint_ids_still_loads():
    data = network()
    for feature in data['features']:
        feature['properties'] = {'name': feature['properties']['name']}
    clean = geometry(data)
    assert len(clean['features']) == 5
    assert clean['features'][0]['properties']['role'] == 'entrance'
    assert 'from' not in clean['features'][3]['properties']


def test_demo_starter_is_explicitly_fictional_and_has_no_publication_permission():
    sample = json.loads((Path(__file__).parent / 'static/example-place.json').read_text())
    clean = place_document(sample)
    assert 'fictional' in clean['name'].lower()
    assert clean['source_url'] == clean['permission'] == ''
    assert clean['lat'] == clean['lng'] == 0
    assert [f['properties']['role'] for f in clean['geometry']['features']] == ['entrance', 'waypoint', 'exit']


def test_connected_map_persists_and_invalid_update_keeps_previous_record(tmp_path):
    origin = 'http://testserver'
    app = create_app(tmp_path, origin)
    client = TestClient(app, headers={'Origin': origin})
    result = client.post('/api/register', json={
        'name': 'Local fixture', 'email': 'waypoints@example.invalid', 'password': 'local-fixture-password',
    })
    assert result.status_code == 200
    client.headers['X-CSRF-Token'] = result.json()['csrf']
    document = {'name': 'Fictional connected map', 'type': 'Tunnel', 'access': 'Unknown',
                'lat': 0.01, 'lng': 0.01, 'geometry': network()}
    response = client.post('/api/places', json=document)
    assert response.status_code == 200, response.text
    ident = response.json()['id']
    saved = client.get('/api/places/' + ident).json()['place']
    broken = copy.deepcopy(saved)
    broken['geometry']['features'][1]['properties']['id'] = 'renamed-id'
    assert client.put('/api/places/' + ident, json=broken).status_code == 422
    restarted = create_app(tmp_path, origin)
    user = restarted.state.store.session(client.cookies.get('terra_session'))
    persisted = restarted.state.store.get_place(ident, user)
    assert persisted['version'] == saved['version']
    assert persisted['geometry'] == saved['geometry']
    assert TestClient(restarted).get('/api/places/' + ident).status_code == 404
