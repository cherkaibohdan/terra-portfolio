"""Owner edits preserve source evidence, version safety and contributor records."""
import json

from fastapi.testclient import TestClient

from api import create_app
from test_observations import (ROOT, approve, create_observation, create_site, public_area,
                               setup, site_payload, submit, upload)
from test_server import ORIGIN


def document(client, path):
    return client.get(path).json()['site']


def test_private_circle_edit_preserves_sources_and_persists(setup):
    app, owner, reader, _, anonymous = setup
    path = create_site(owner)
    previous = document(owner, path)
    assert previous['version'] == 1 and previous['access'] == 'Unknown'
    changed = {**previous, 'name': 'Corrected map label', 'radius_m': 1800, 'access': 'Permit'}
    reply = owner.put(path, json=changed)
    assert reply.status_code == 200, reply.text
    result = reply.json()['site']
    assert result['version'] == 2 and result['access'] == 'Permit'
    assert result['sources'] == previous['sources'] and result['status'] == 'private'
    assert anonymous.get(path).status_code == reader.get(path).status_code == 404
    restarted = TestClient(create_app(app.state.store.directory, ORIGIN, observations_enabled=True))
    restarted.cookies.update(owner.cookies)
    assert document(restarted, path)['name'] == 'Corrected map label'


def test_circle_edit_rejects_stale_version_invalid_sources_and_other_accounts(setup):
    _, owner, reader, _, _ = setup
    path = create_site(owner)
    original = document(owner, path)
    assert reader.put(path, json=original).status_code == 404
    assert owner.put(path, json={**original, 'version': True}).status_code == 422
    assert owner.put(path, json={**original, 'access': 'Probably open'}).status_code == 422
    bad = {**original, 'sources': [{'title': 'Bad link', 'url': 'javascript:alert(1)'}]}
    assert owner.put(path, json=bad).status_code == 422
    assert owner.put(path, json={**original, 'name': 'First tab update'}).status_code == 200
    assert owner.put(path, json={**original, 'name': 'Stale second tab'}).status_code == 409
    assert document(owner, path)['name'] == 'First tab update'


def test_public_and_pending_circles_need_explicit_withdrawal_before_edit(setup):
    _, owner, _, reviewer, anonymous = setup
    path = create_site(owner)
    original = document(owner, path)
    assert submit(owner, path).status_code == 200
    pending = document(owner, path)
    assert pending['version'] > original['version']
    assert owner.put(path, json=pending).status_code == 409
    assert approve(reviewer, path).status_code == 200
    public = document(owner, path)
    assert public['version'] > pending['version']
    assert owner.put(path, json=public).status_code == 409
    assert anonymous.get(path).status_code == 200
    assert owner.post(path + '/withdraw', json={}).status_code == 200
    assert anonymous.get(path).status_code == 404
    assert owner.put(path, json=public).status_code == 409
    private = document(owner, path)
    assert owner.put(path, json={**private, 'summary': 'Corrected privately'}).status_code == 200
    assert anonymous.get(path).status_code == 404


def test_edit_keeps_contributors_observations_and_original_files(setup):
    _, owner, reader, reviewer, anonymous = setup
    path = public_area(owner, reviewer)
    observation = create_observation(reader, path)
    attachment = upload(reader, observation)
    assert owner.post(path + '/withdraw', json={}).status_code == 200
    original = document(owner, path)
    replies = [owner.put(path, json={**original, **change}) for change in
               ({'lat': 10, 'lon': 10}, {'lat': original['lat'] + .000001}, {'radius_m': 25}, {'radius_m': 1500})]
    assert all(reply.status_code == 409 for reply in replies)
    assert len({reply.json()['detail'] for reply in replies}) == 1, 'No geometry-dependent private-location oracle'
    assert owner.put(path, json={**original, 'summary': 'Corrected source notes', 'access': 'Closed'}).status_code == 200
    own = reader.get('/api/evidence-observations/mine').json()['observations']
    assert len(own) == 1 and own[0]['id'] == observation.rsplit('/', 1)[1]
    assert reader.get(attachment).content == b'synthetic document'
    assert anonymous.get(attachment).status_code == 404
    assert len(reader.get('/api/export').json()['observations']) == 1


def test_owner_only_area_can_expand_but_keeps_own_existing_observation_and_file(setup):
    _, owner, _, _, _ = setup
    path = create_site(owner)
    observation = create_observation(owner, path)
    attachment = upload(owner, observation)
    original = document(owner, path)
    assert owner.put(path, json={**original, 'radius_m': 25}).status_code == 409
    reply = owner.put(path, json={**original, 'radius_m': 1500})
    assert reply.status_code == 200, reply.text
    assert reply.json()['site']['version'] == original['version'] + 1
    assert owner.get(attachment).content == b'synthetic document'


def test_existing_database_migrates_circle_versions_without_losing_sources(setup):
    app, owner, _, _, _ = setup
    path = create_site(owner)
    with app.state.store.connect() as db:
        db.execute('ALTER TABLE evidence_sites DROP COLUMN version')
        row = db.execute('SELECT document FROM evidence_sites').fetchone()
        legacy = json.loads(row['document'])
        legacy.pop('access', None)
        db.execute('UPDATE evidence_sites SET document=?', (json.dumps(legacy),))
    restarted = TestClient(create_app(app.state.store.directory, ORIGIN, observations_enabled=True))
    restarted.cookies.update(owner.cookies)
    actual = document(restarted, path)
    assert actual['version'] == 1 and actual['access'] == 'Unknown'
    assert actual['sources'] == site_payload()['sources']
