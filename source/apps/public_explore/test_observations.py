"""Acceptance tests for private observation records and explicit publication."""
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from api import create_app
from observations import distance_m
from test_server import ORIGIN, promote, register

ROOT = '/api/evidence-sites'


def signed_in(app, name):
    client = TestClient(app, headers={'Origin': ORIGIN})
    actor = register(client, f'{name}@example.test')
    return client, actor['id']


def site_payload(**changes):
    return {
        'name': 'Visitor test reach', 'kind': 'Cave', 'lat': 0.1034, 'lon': 0.1045,
        'radius_m': 1100, 'sensitive': False, 'uncertainty_method': 'Read the published overview map',
        'summary': 'An example public visitor area.',
        'sources': [{'title': 'Example overview', 'url': 'https://example.test/park.pdf', 'kind': 'government',
                     'excerpt': 'Private field extraction text', 'locator': 'page 2', 'source_id': 'fixture-1'}],
        **changes,
    }


def visit(**changes):
    return {'lat': 0.1062, 'lon': 0.1117, 'radius_m': 80, 'kind': 'visited',
            'orientation': 'vertical', 'rope_notes': 'Reporter: one 20 metre section',
            'trip_notes': 'Discrepancy with the overview map.', **changes}


def create_site(client, **changes):
    reply = client.post(ROOT, json=site_payload(**changes))
    assert reply.status_code == 200, reply.text
    return ROOT + '/' + reply.json()['site']['id']


def submit(owner, path, **values):
    return owner.post(path + '/submit', json=values)


def approve(reviewer, path, **values):
    return reviewer.post(path + '/moderate', json={'confirmed': True, 'decision': 'approve', **values})


@pytest.fixture
def setup(tmp_path):
    app = create_app(tmp_path, ORIGIN, observations_enabled=True)
    owner, _ = signed_in(app, 'owner')
    reader, _ = signed_in(app, 'reader')
    reviewer, reviewer_id = signed_in(app, 'reviewer')
    promote(app, reviewer_id)
    return app, owner, reader, reviewer, TestClient(app)


def public_area(owner, reviewer):
    path = create_site(owner)
    assert submit(owner, path).status_code == 200
    assert approve(reviewer, path).status_code == 200
    return path


def test_compact_inventory_pages_keep_all_public_rows_and_private_boundaries(setup):
    app, owner, reader, reviewer, guest = setup
    private_path = create_site(owner, name='Owner private location')
    pending_path = create_site(owner, name='Owner pending location')
    assert submit(owner, pending_path).status_code == 200
    with app.state.store.connect() as db:
        author = db.execute('SELECT owner FROM evidence_sites LIMIT 1').fetchone()[0]
        document = json.dumps(site_payload(name='Public source inventory', access='Unknown'))
        db.executemany('INSERT INTO evidence_sites(id,owner,document,status,created) VALUES(?,?,?,?,?)',
                       [(f'{number:024x}', author, document, 'public', 1) for number in range(2201)])
    ids = []
    offset = 0
    for expected in (1000, 1000, 201):
        response = guest.get(ROOT, params={'compact': True, 'offset': offset})
        assert response.status_code == 200
        page = response.json()
        assert len(page['sites']) == expected
        for area in page['sites']:
            assert 'sources' not in area and 'uncertainty_method' not in area
            assert not area['owner'] and area['status'] == 'public'
            assert area['access'] == 'Unknown'
        ids.extend(area['id'] for area in page['sites'])
        offset = page['next_offset']
    assert offset is None and len(set(ids)) == 2201
    assert len(guest.get(ROOT).json()['sites']) == 200
    assert guest.get(private_path).status_code == 404
    assert guest.get(pending_path).status_code == 404
    detail = guest.get(ROOT + '/' + ids[0]).json()['site']
    assert detail['sources'][0]['url'] == 'https://example.test/park.pdf'
    assert detail['sources'][0]['excerpt'] == ''
    owner_rows = owner.get(ROOT, params={'compact': True}).json()['sites']
    assert {private_path.rsplit('/', 1)[1], pending_path.rsplit('/', 1)[1]} <= {row['id'] for row in owner_rows}
    reader_rows = reader.get(ROOT, params={'compact': True}).json()['sites']
    assert all(row['status'] == 'public' for row in reader_rows)
    review_rows = reviewer.get(ROOT, params={'compact': True}).json()['sites']
    assert pending_path.rsplit('/', 1)[1] in {row['id'] for row in review_rows}
    assert private_path.rsplit('/', 1)[1] not in {row['id'] for row in review_rows}


def create_observation(owner, path, **changes):
    response = owner.post(path + '/observations', json=visit(**changes))
    assert response.status_code == 200, response.text
    return path + '/observations/' + response.json()['observation']['id']


def upload(owner, path):
    response = owner.post(path + '/files', content=b'synthetic document',
                          headers={'X-File-Name': 'synthetic-report.txt'})
    assert response.status_code == 200, response.text
    return '/api/evidence-files/' + response.json()['id']


def test_feature_is_off_in_existing_deployment(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    client = TestClient(app)
    assert client.get(ROOT).status_code == 404
    assert client.get('/observations.html').status_code == 404
    assert 'observations_available' not in client.get('/api/session').json()


def test_publication_requires_provenance_radius_and_another_reviewer(setup):
    app, owner, reader, reviewer, anonymous = setup
    for overrides in ({'sensitive': True}, {'sources': []}, {'radius_m': 25}):
        assert submit(owner, create_site(owner, **overrides)).status_code == 422
    assert owner.post(ROOT, json=site_payload(sources=[{'url': 'javascript:fake()', 'title': 'Bad'}])).status_code == 422
    path = create_site(owner)
    assert anonymous.get(path).status_code == 404
    assert reviewer.get(path).status_code == 404
    assert submit(owner, path).status_code == 200
    assert anonymous.get(path).status_code == 404
    assert reviewer.get(path).json()['site']['sources'][0]['excerpt']
    assert approve(reader, path).status_code == 403
    promote(app, owner.get('/api/session').json()['user']['id'])
    assert approve(owner, path).status_code == 403
    assert approve(reviewer, path, confirmed=False).status_code == 422
    assert approve(reviewer, path).status_code == 200
    public = anonymous.get(path).json()['site']
    assert public['status'] == 'public' and public['radius_m'] == 1100
    assert public['sources'][0]['locator'] == 'page 2'
    assert public['sources'][0]['excerpt'] == ''
    snap = path + '/sources/0/snapshot'
    assert owner.get(snap).status_code == 200
    assert 'Private field extraction text' in owner.get(snap).text
    assert reader.get(snap).status_code == 404


def test_private_observations_and_coordinates_have_distinct_visibility(setup):
    _, owner, reader, reviewer, anonymous = setup
    path = public_area(owner, reviewer)
    assert reader.post(path + '/observations', json=visit(lat=None)).status_code == 422
    assert reader.post(path + '/observations', json=visit(lon=1)).status_code == 422
    assert reader.post(path + '/observations', json=visit(kind='unverified', radius_m=0)).status_code == 422
    observation = create_observation(reader, path)
    file_url = upload(reader, observation)
    assert reader.get(file_url).text == 'synthetic document'
    assert owner.get(file_url).status_code == 404
    assert reviewer.get(file_url).status_code == 404
    assert owner.get(path).json()['observations'] == []
    assert submit(reader, observation).status_code == 200
    assert reviewer.get(file_url).status_code == 200
    assert approve(reviewer, observation, include_files=True).status_code == 422
    assert approve(reviewer, observation).status_code == 200
    public = anonymous.get(path).json()['observations'][0]
    private = reader.get(path).json()['observations'][0]
    assert private['lat'] == visit()['lat'] and private['lon'] == visit()['lon']
    assert public['approximate'] and public['lon'] != private['lon']
    assert public['radius_m'] >= distance_m(public, private) + private['radius_m']
    assert public['files'] == []
    assert anonymous.get(file_url).status_code == 404
    assert reader.get(file_url).status_code == 200


def test_file_publication_needs_owner_opt_in_and_moderation_and_persists(setup):
    app, owner, reader, reviewer, anonymous = setup
    area = public_area(owner, reviewer)
    observation = create_observation(reader, area)
    document_url = upload(reader, observation)
    original = io.BytesIO()
    exif = Image.Exif()
    exif[270] = 'Private GPS marker'
    Image.new('RGB', (24, 24), '#21655a').save(original, 'JPEG', exif=exif)
    reply = reader.post(observation + '/files', content=original.getvalue(),
                        headers={'X-File-Name': 'private-coordinates.jpg'})
    assert reply.status_code == 200, reply.text
    file_url = '/api/evidence-files/' + reply.json()['id']
    assert submit(reader, observation, include_files=True).status_code == 200
    assert reader.post(observation + '/files', content=b'late', headers={'X-File-Name':'late.txt'}).status_code == 409
    assert anonymous.get(file_url).status_code == 404
    assert approve(reviewer, observation, include_files=True).status_code == 200
    restarted = TestClient(create_app(app.state.store.directory, ORIGIN, observations_enabled=True))
    response = restarted.get(file_url)
    assert response.status_code == 200 and response.headers['content-disposition'].startswith('attachment;')
    assert response.headers['cache-control'] == 'no-store'
    assert not Image.open(io.BytesIO(response.content)).getexif()
    assert 'private-coordinates' not in response.headers['content-disposition']
    assert reader.get(file_url).content == original.getvalue()
    assert restarted.get(document_url).status_code == 404
    public = restarted.get(area).json()['observations'][0]
    assert public['files'][0]['shared'] is True
    assert public['kind'] == 'visited'
    assert public['orientation'] == 'vertical'
    assert len(restarted.get(ROOT).json()['sites']) == 1
    assert reader.post(observation + '/withdraw', json={}).status_code == 200
    assert restarted.get(file_url).status_code == 404
    assert restarted.get(area).json()['observations'] == []
    assert reader.get(file_url).status_code == 200


def test_private_area_and_attack_string_remain_plain_data(setup):
    _, owner, reader, reviewer, _ = setup
    area = create_site(owner, name='<img src=x onerror=alert(1)>')
    observation = create_observation(owner, area, kind='not_found')
    assert submit(owner, observation).status_code == 409
    assert reader.get(area).status_code == 404
    assert reviewer.get(area).status_code == 404
    assert owner.get(area).json()['site']['name'] == '<img src=x onerror=alert(1)>'


def test_withdrawn_public_parent_preserves_other_author_own_records(setup):
    _, owner, reader, reviewer, anonymous = setup
    area = public_area(owner, reviewer)
    observation = create_observation(reader, area)
    file_url = upload(reader, observation)
    assert submit(reader, observation).status_code == 200
    assert approve(reviewer, observation).status_code == 200
    assert owner.post(area + '/withdraw', json={}).status_code == 200
    assert reader.get(area).status_code == anonymous.get(area).status_code == 404
    records = reader.get('/api/evidence-observations/mine').json()['observations']
    assert records[0]['trip_notes'] == visit()['trip_notes']
    assert records[0]['status'] == 'private'
    assert reader.get(file_url).status_code == 200


def test_circle_estimates_require_account_and_retain_source(setup):
    _, owner, _, _, anonymous = setup
    source = {'source_url': 'https://example.test/trail-map', 'source_title': 'Trail map'}
    spec = {'kind': 'distance', 'lat': 30, 'lon': -90, 'anchor_role': 'visitor center',
            'distance_value': '1/2', 'distance_unit': 'mi', 'margin_m': 45, **source}
    assert anonymous.post('/api/evidence-circle', json=spec, headers={'Origin': ORIGIN}).status_code == 401
    estimate = owner.post('/api/evidence-circle', json=spec)
    assert estimate.status_code == 200
    assert estimate.json()['radius_m'] == 850
    assert estimate.json()['source_url'] == source['source_url']
    missing = owner.post('/api/evidence-circle', json={**spec, 'source_url': ''})
    assert missing.status_code == 422
    map_payload = {
        'kind': 'map', **source,
        'controls': [{'x': x, 'y': y, 'lat': 0.1 - y * 0.00002, 'lon': 0.1 + x * 0.00002}
                     for x, y in [(0, 0), (100, 0), (0, 100), (100, 100)]],
        'pin': {'x': 50, 'y': 50, 'uncertainty_px': 20}, 'control_accuracy_m': 25,
    }
    fitted = owner.post('/api/evidence-circle', json=map_payload)
    assert fitted.status_code == 200 and 70 <= fitted.json()['radius_m'] <= 75
    assert fitted.json()['source_title'] == source['source_title']
    assert owner.get(ROOT).json()['sites'] == []


def test_account_export_preserves_new_owned_records_even_with_features_disabled(tmp_path):
    app = create_app(tmp_path, ORIGIN, observations_enabled=True, raw_evidence_enabled=True)
    owner, _ = signed_in(app, 'export-owner')
    reader, _ = signed_in(app, 'export-reader')
    own_area = create_site(owner)
    own_observation = create_observation(owner, own_area)
    own_file = upload(owner, own_observation)
    create_site(reader, summary='Other account private source')
    raw = json.loads((Path(__file__).parent / 'raw_evidence_static/raw-evidence.json').read_text(encoding='utf8'))
    batch = owner.post('/api/raw-evidence/batches', json=raw).json()['batch']
    assert reader.post('/api/raw-evidence/batches', json=raw).status_code == 200
    updated = owner.put('/api/raw-evidence/batches/' + batch['id'] + '/sites/Cluster',
                        json={'version': 1, 'review': 'defer', 'outcome': 'unknown',
                              'note': 'Review after class', 'priority': 2})
    assert updated.status_code == 200, updated.text
    # Turning a preview off must preserve the user's recovery path.
    restarted = TestClient(create_app(tmp_path, ORIGIN))
    restarted.cookies.update(owner.cookies)
    exported = restarted.get('/api/export')
    assert exported.status_code == 200
    result = exported.json()
    assert len(result['search_areas']) == len(result['observations']) == len(result['observation_files']) == 1
    assert result['search_areas'][0]['sources'][0]['excerpt'] == 'Private field extraction text'
    assert result['observations'][0]['trip_notes'] == visit()['trip_notes']
    assert result['observations'][0]['site_id'] == own_area.rsplit('/', 1)[1]
    assert result['observation_files'][0]['id'] == own_file.rsplit('/', 1)[1]
    assert len(result['raw_evidence_batches']) == 1
    assert result['raw_evidence_batches'][0]['id'] == batch['id']
    cluster = next(site for site in result['raw_evidence_batches'][0]['sites'] if site['id'] == 'Cluster')
    assert (cluster['note'], cluster['priority'], cluster['review']) == ('Review after class', 2, 'defer')
    assert cluster['points']
    assert 'Other account private source' not in exported.text


def test_delete_private_drafts_removes_files_and_enforces_owner(setup):
    app, owner, reader, _, anonymous = setup
    area = create_site(owner)
    observation = create_observation(owner, area)
    attachment = upload(owner, observation)
    file_id = attachment.rsplit('/', 1)[1]
    assert reader.delete(observation).status_code == 404
    assert owner.delete(observation).status_code == 200
    assert owner.get(attachment).status_code == 404
    assert not (app.state.store.files / file_id).exists()
    create_observation(owner, area)
    assert owner.delete(area).status_code == 200
    assert owner.get(area).status_code == anonymous.get(area).status_code == 404


def test_delete_withdrawn_area_preserves_other_contributors_data(setup):
    _, owner, reader, reviewer, anonymous = setup
    area = public_area(owner, reviewer)
    observation = create_observation(reader, area)
    attachment = upload(reader, observation)
    assert owner.delete(area).status_code == 409
    assert owner.post(area + '/withdraw', json={}).status_code == 200
    assert owner.delete(area).status_code == 409
    assert reader.get(attachment).status_code == 200
    assert anonymous.get(attachment).status_code == 404
    exported = reader.get('/api/export').json()
    assert len(exported['observations']) == len(exported['observation_files']) == 1
    assert exported['search_areas'] == []
    assert exported['observations'][0]['trip_notes'] == visit()['trip_notes']


def test_street_map_assets_match_page_security_and_provider_identification(setup):
    _, owner, _, _, anonymous = setup
    old_page = anonymous.get('/observations.html', follow_redirects=False)
    assert old_page.status_code == 307 and old_page.headers['location'] == '/#/'
    page = anonymous.get('/')
    assert page.status_code == 200
    assert 'https://tile.openstreetmap.org' in page.headers['content-security-policy']
    assert page.headers['referrer-policy'] == 'strict-origin-when-cross-origin'
    script = anonymous.get('/app.js').text
    assert 'https://tile.openstreetmap.org/{z}/{x}/{y}.png' in script
    assert 'source_areas.js' in page.text
    assert 'discover.js' not in page.text and 'href="/observations.html"' not in page.text
