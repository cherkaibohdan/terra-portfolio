"""Reviewed visual assets follow the same version as the offer, without auto-publishing."""
import hashlib
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from test_marketing import setup, new, edit, publish, client, interest
from prepare_oct20 import prepare, SLUG


def test_visual_preview_is_private_and_version_bound(setup):
    app, admin = setup
    campaign = new(admin)
    path = f'/api/studio/campaigns/{campaign["id"]}/visual?version=1'
    assert client(app).get(path).status_code == 401
    response = admin.get(path)
    assert response.status_code == 200 and response.headers['content-type'].startswith('image/svg+xml')
    assert response.text == campaign['draft_materials']['visual_ad']['svg']
    edit(admin, campaign, offer='Private trip notebook')
    assert admin.get(path).status_code == 409
    assert client(app).get('/api/acquire/club-beta/ad.svg').status_code == 404


def test_review_export_requires_confirmation_current_version_and_role(setup):
    app, admin = setup
    campaign = new(admin)
    path = f'/api/studio/campaigns/{campaign["id"]}/review-export'
    assert client(app).post(path, json={'version': 1, 'confirmed': True}).status_code == 401
    assert admin.post(path, json={'version': 1}).status_code == 422
    revised = edit(admin, campaign, offer='Revised free beta')
    assert admin.post(path, json={'version': 1, 'confirmed': True}).status_code == 409
    assert admin.post(path + '?format=bad', json={'version': 2, 'confirmed': True}).status_code == 422


def test_changed_offer_review_exports_matching_image_and_copy_without_publishing(setup):
    app, admin = setup
    campaign = publish(admin, new(admin))
    old_image = client(app).get('/api/acquire/club-beta/ad.svg').content
    revised = edit(admin, campaign, offer='Private trip notebook — free beta', message='Keep trip notes and files private.')
    path = f'/api/studio/campaigns/{campaign["id"]}/review-export'
    response = admin.post(path, json={'version': 2, 'confirmed': True})
    assert response.status_code == 200 and response.headers['content-type'] == 'application/zip'
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert set(bundle.namelist()) == {'campaign.json', 'ad.svg', 'copy.txt', 'experiment.json', 'results.json', 'README.txt'}
        frozen = json.loads(bundle.read('campaign.json'))
        image = bundle.read('ad.svg')
        assert frozen['version'] == 2 and frozen['publication_action'] == 'none; export does not publish'
        assert frozen['brief']['offer'] == revised['draft']['offer']
        assert image.decode() == frozen['materials']['visual_ad']['svg']
        assert hashlib.sha256(image).hexdigest() == frozen['materials']['visual_ad']['sha256']
        assert revised['draft']['offer'] in bundle.read('copy.txt').decode()
        assert json.loads(bundle.read('experiment.json'))['audience'] == revised['draft']['segment']
        result = json.loads(bundle.read('results.json'))
        assert result['real'] == {'responses': 0, 'qualified': 0}
        assert result['delivered_invitations'] is None and result['qualified_response_rate'] is None
    assert old_image != image
    assert client(app).get('/api/acquire/club-beta').json()['version'] == 1
    assert client(app).get('/api/acquire/club-beta/ad.svg').content == old_image
    reviewed = admin.get(f'/api/studio/campaigns/{campaign["id"]}').json()
    assert reviewed['history'][0]['action'] == 'review-export'
    assert reviewed['history'][0]['snapshot']['materials']['visual_ad']['sha256'] == frozen['materials']['visual_ad']['sha256']
    svg = admin.post(path + '?format=svg', json={'version': 2, 'confirmed': True})
    assert svg.content == image


def test_published_image_is_frozen_and_removed_on_unpublish(setup, monkeypatch):
    app, admin = setup
    campaign = publish(admin, new(admin))
    path = '/api/acquire/club-beta/ad.svg'
    original = client(app).get(path).content
    assert client(app).get('/api/acquire/club-beta').json()['ad_url'] == path
    import marketing
    old = marketing.visual_ad
    monkeypatch.setattr(marketing, 'visual_ad', lambda b, u: {**old(b, u), 'svg': '<svg xmlns="http://www.w3.org/2000/svg"/>'})
    publish(admin, campaign)  # An already reviewed version is idempotent.
    assert client(app).get(path).content == original
    assert admin.get(f'/api/studio/campaigns/{campaign["id"]}/export').json()['materials']['visual_ad']['svg'].encode() == original
    admin.post(f'/api/studio/campaigns/{campaign["id"]}/unpublish', json={'version': 1})
    assert client(app).get(path).status_code == 404


def test_legacy_published_campaign_gets_no_unreviewed_public_image(setup):
    app, admin = setup
    campaign = publish(admin, new(admin))
    with app.state.store.connect() as db:
        row = db.execute('SELECT published FROM campaigns WHERE id=?', (campaign['id'],)).fetchone()
        legacy = json.loads(row['published'])
        legacy['materials'].pop('visual_ad')
        db.execute('UPDATE campaigns SET published=? WHERE id=?', (json.dumps(legacy), campaign['id']))
    assert client(app).get('/api/acquire/club-beta').json()['ad_url'] is None
    assert client(app).get('/api/acquire/club-beta/ad.svg').status_code == 404
    publish(admin, campaign)
    assert client(app).get('/api/acquire/club-beta/ad.svg').status_code == 404
    assert admin.get(f'/api/studio/campaigns/{campaign["id"]}/visual?state=published&version=1').status_code == 404


def test_acquisition_preparation_is_unpublished_idempotent_and_preserves_edits(setup):
    app, admin = setup
    ident = prepare(app.state.store, 'http://testserver')
    draft = admin.get('/api/studio/campaigns/' + ident).json()
    assert draft['published'] is None and draft['slug'] == SLUG
    changed = edit(admin, draft, message='Operator edit retained')
    assert prepare(app.state.store, 'http://testserver') == ident
    assert admin.get('/api/studio/campaigns/' + ident).json()['draft']['message'] == 'Operator edit retained'
    prior = admin.get(f'/api/studio/campaigns/{ident}/visual?state=history&version=1')
    assert prior.status_code == 200
    assert prior.text == draft['history'][0]['snapshot']['materials']['visual_ad']['svg']
    assert client(app).get(f'/api/studio/campaigns/{ident}/visual?state=history&version=1').status_code == 401
    assert client(app).get('/api/acquire/' + SLUG).status_code == 404
    with app.state.store.connect() as db:
        assert db.execute('SELECT count(*) FROM leads').fetchone()[0] == 0


def test_exported_results_separate_real_test_and_offer_versions(setup):
    app, admin = setup
    campaign = publish(admin, new(admin))
    assert interest(client(app), use_case='An upcoming permitted caving trip').status_code == 200
    assert interest(admin, use_case='Class test only').status_code == 200
    for lead in admin.get('/api/studio/leads').json()['leads']:
        assert admin.patch('/api/studio/leads/' + lead['id'], json={'version': lead['version'], 'status': 'qualified', 'notes': 'Synthetic unit-test qualification'}).status_code == 200
    path = f'/api/studio/campaigns/{campaign["id"]}/review-export'
    first = admin.post(path, json={'version': 1, 'confirmed': True})
    with zipfile.ZipFile(io.BytesIO(first.content)) as bundle:
        observed = json.loads(bundle.read('results.json'))
        assert observed['real'] == observed['test'] == {'responses': 1, 'qualified': 1}
        assert observed['qualified_response_rate'] is None
    edit(admin, campaign, offer='New free-beta offer')
    second = admin.post(path, json={'version': 2, 'confirmed': True})
    with zipfile.ZipFile(io.BytesIO(second.content)) as bundle:
        observed = json.loads(bundle.read('results.json'))
        assert observed['real'] == observed['test'] == {'responses': 0, 'qualified': 0}
