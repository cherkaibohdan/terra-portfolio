"""Account recovery/removal: real ownership relationships, persisted private files."""
import json
import secrets
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from api import create_app
from account import DELETED_OWNER
from store import token_hash
from test_server import ORIGIN, register, create, publish, promote
from test_observations import create_site, create_observation, upload, public_area

PASSWORD = 'long-test-password'


def client(app, name):
    result = TestClient(app, headers={'Origin': ORIGIN})
    actor = register(result, name + '@example.test')
    return result, actor['id']


def code(owner):
    response = owner.post('/api/account/recovery-code', json={'current': PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()['code']


def remove(owner, **changes):
    return owner.request('DELETE', '/api/account', json={'confirmed': True, 'current': PASSWORD, **changes})


def test_code_requires_password_and_csrf_and_is_stored_as_a_hash(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, identifier = client(app, 'recoverable')
    assert owner.get('/api/session').json()['recovery_code_available']
    assert not owner.get('/api/session').json()['recovery_code_configured']
    assert owner.post('/api/account/recovery-code', json={'current': PASSWORD}, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
    assert owner.post('/api/account/recovery-code', json={'current': 'incorrect-password'}).status_code == 401
    raw = code(owner)
    assert len(raw) >= 40
    with app.state.store.connect() as db:
        stored = dict(db.execute('SELECT * FROM account_recovery WHERE user_id=?', (identifier,)).fetchone())
    assert stored['hash'] == token_hash(raw) and raw not in json.dumps(stored)
    assert owner.get('/api/session').json()['recovery_code_configured']
    anonymous = TestClient(app)
    status = anonymous.get('/api/session').json()
    assert not status['recovery_code_configured'] and raw not in json.dumps(status)


def test_recovery_survives_restart_consumes_code_and_revokes_old_sessions(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, identifier = client(app, 'restart')
    raw = code(owner)
    with app.state.store.connect() as db:
        db.execute('INSERT INTO reset_tokens VALUES(?,?,?)', (token_hash('old-email-token'), identifier, time.time() + 600))
    restarted = create_app(tmp_path, ORIGIN)
    recoverer = TestClient(restarted, headers={'Origin': ORIGIN})
    payload = {'email': 'restart@example.test', 'code': raw, 'password': 'new-recovered-password'}
    response = recoverer.post('/api/recover-account', json=payload)
    assert response.status_code == 200, response.text
    assert recoverer.get('/api/session').json()['user']['id'] == identifier
    assert owner.get('/api/export').status_code == 401
    assert recoverer.post('/api/recover-account', json=payload).status_code == 400
    with restarted.state.store.connect() as db:
        assert not db.execute('SELECT 1 FROM account_recovery').fetchone()
        assert not db.execute('SELECT 1 FROM reset_tokens').fetchone()
        assert db.execute('SELECT COUNT(*) FROM sessions WHERE user_id=?', (identifier,)).fetchone()[0] == 1
    assert recoverer.post('/api/login', json={'email': payload['email'], 'password': PASSWORD}).status_code == 401
    assert recoverer.post('/api/login', json={'email': payload['email'], 'password': payload['password']}).status_code == 200


def test_replacing_code_invalidates_previous_code_and_unknown_account_matches_failure(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, _ = client(app, 'replace')
    old, new = code(owner), code(owner)
    recoverer = TestClient(app, headers={'Origin': ORIGIN})
    payload = {'email': 'replace@example.test', 'code': old, 'password': 'new-recovered-password'}
    wrong = recoverer.post('/api/recover-account', json=payload)
    missing = recoverer.post('/api/recover-account', json={**payload, 'email': 'absent@example.test'})
    assert wrong.status_code == missing.status_code == 400 and wrong.json() == missing.json()
    assert recoverer.post('/api/recover-account', json={**payload, 'code': new}, headers={'Origin': 'https://other.test'}).status_code == 403
    assert recoverer.post('/api/recover-account', json={**payload, 'code': new}).status_code == 200


def test_recovery_attempts_are_rate_limited_without_account_enumeration(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    anonymous = TestClient(app, headers={'Origin': ORIGIN})
    payload = {'email': 'absent@example.test', 'code': 'incorrect-code', 'password': 'new-recovered-password'}
    assert [anonymous.post('/api/recover-account', json=payload).status_code for _ in range(9)] == [400] * 8 + [429]


def test_email_reset_consumes_existing_recovery_code(tmp_path):
    sent = []
    app = create_app(tmp_path, ORIGIN, mailer=lambda email, token: sent.append((email, token)))
    owner, _ = client(app, 'email-reset')
    raw = code(owner)
    public = TestClient(app, headers={'Origin': ORIGIN})
    assert public.post('/api/forgot-password', json={'email': 'email-reset@example.test'}).status_code == 200
    assert public.post('/api/reset-password', json={'token': sent[0][1], 'password': 'new-email-password'}).status_code == 200
    assert public.post('/api/recover-account', json={'email': sent[0][0], 'code': raw, 'password': 'another-new-password'}).status_code == 400


def test_ordinary_password_change_preserves_saved_recovery_code(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, _ = client(app, 'password-change')
    raw = code(owner)
    assert owner.post('/api/password', json={'current': PASSWORD, 'password': 'new-settings-password'}).status_code == 200
    assert owner.get('/api/session').json()['recovery_code_configured']
    public = TestClient(app, headers={'Origin': ORIGIN})
    assert public.post('/api/recover-account', json={'email': 'password-change@example.test', 'code': raw, 'password': 'another-new-password'}).status_code == 200
    assert not public.get('/api/session').json()['recovery_code_configured']


def test_strangers_at_other_addresses_cannot_exhaust_an_accounts_recovery_limit(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, _ = client(app, 'unblocked')
    raw = code(owner)
    stranger = TestClient(app, headers={'Origin': ORIGIN}, client=('stranger', 50000))
    payload = {'email': 'unblocked@example.test', 'code': 'wrong-code', 'password': 'another-new-password'}
    for _ in range(8):
        assert stranger.post('/api/recover-account', json=payload).status_code == 400
    assert stranger.post('/api/recover-account', json=payload).status_code == 429
    genuine = TestClient(app, headers={'Origin': ORIGIN}, client=('genuine', 50000))
    assert genuine.post('/api/recover-account', json={**payload, 'code': raw}).status_code == 200


def test_delete_requires_confirmation_password_and_csrf(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, identifier = client(app, 'confirm')
    assert remove(owner, confirmed=False).status_code == 422
    assert remove(owner, current='incorrect-password').status_code == 401
    assert owner.request('DELETE', '/api/account', json={'confirmed': True, 'current': PASSWORD}, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
    assert TestClient(app, headers={'Origin': ORIGIN}).request('DELETE', '/api/account', json={'confirmed': True, 'current': PASSWORD}).status_code == 401
    assert owner.get('/api/session').json()['user']['id'] == identifier


def test_delete_removes_private_data_and_file_bytes_even_when_previews_are_disabled(tmp_path):
    enabled = create_app(tmp_path, ORIGIN, observations_enabled=True, raw_evidence_enabled=True)
    owner, identifier = client(enabled, 'remove')
    place = create(owner)
    note = owner.post('/api/places/' + place['id'] + '/notes', json={'body': 'Private note', 'shared': False})
    assert note.status_code == 200
    attachment = owner.post('/api/places/' + place['id'] + '/files', content=b'private original', headers={'X-File-Name': 'private.txt'}).json()['id']
    site = create_site(owner)
    observation = create_observation(owner, site)
    evidence_file = upload(owner, observation).rsplit('/', 1)[1]
    (enabled.state.store.files / (evidence_file + '-public.jpg')).write_bytes(b'old derivative')
    raw = json.loads((Path(__file__).parent / 'raw_evidence_static/raw-evidence.json').read_text())
    assert owner.post('/api/raw-evidence/batches', json=raw).status_code == 200
    code(owner)
    search_id = secrets.token_hex(12)
    with enabled.state.store.connect() as db:
        db.execute('INSERT INTO lead_searches(id,owner,name,west,south,east,north,status,created) VALUES(?,?,?,?,?,?,?,?,?)',
                   (search_id, identifier, 'Private search', -1, -1, 1, 1, 'done', time.time()))
    folder = enabled.state.store.directory / 'leads'
    folder.mkdir(exist_ok=True)
    (folder / (search_id + '.npz')).write_bytes(b'private grid')
    # Deletion must still remove retained preview records after those features are disabled.
    app = create_app(tmp_path, ORIGIN)
    current = TestClient(app, headers={'Origin': ORIGIN})
    current.cookies.update(owner.cookies)
    current.headers['X-CSRF-Token'] = current.get('/api/session').json()['csrf']
    assert remove(current).status_code == 200
    assert current.get('/api/session').json()['user'] is None
    assert owner.get('/api/export').status_code == 401
    for path in (app.state.store.files / attachment, app.state.store.files / evidence_file,
                 app.state.store.files / (evidence_file + '-public.jpg'), folder / (search_id + '.npz')):
        assert not path.exists()
    with app.state.store.connect() as db:
        for table in ('users', 'notes', 'files', 'evidence_sites', 'evidence_observations', 'evidence_files',
                      'raw_evidence_batches', 'raw_evidence_sites', 'sessions', 'account_recovery', 'lead_searches'):
            assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0, table
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_deletion_preserves_other_contributors_and_anonymizes_published_parents(tmp_path):
    app = create_app(tmp_path, ORIGIN, observations_enabled=True)
    owner, identifier = client(app, 'author')
    reader, reader_id = client(app, 'other')
    reviewer, reviewer_id = client(app, 'review')
    promote(app, reviewer_id)
    place = create(owner)
    publish(app, owner, place['id'])
    for target in (place['id'],):
        assert reader.post('/api/places/' + target + '/notes', json={'body': 'Keep my note', 'shared': False}).status_code == 200
    file_id = reader.post('/api/places/' + place['id'] + '/files', content=b'keep my bytes', headers={'X-File-Name': 'mine.txt'}).json()['id']
    site = public_area(owner, reviewer)
    observation = create_observation(reader, site)
    evidence_file = upload(reader, observation)
    private_site = public_area(owner, reviewer)
    retained_observation = create_observation(reader, private_site)
    retained_file = upload(reader, retained_observation)
    assert owner.post(private_site + '/withdraw', json={}).status_code == 200
    assert remove(owner).status_code == 200
    assert reader.get('/api/files/' + file_id).content == b'keep my bytes'
    assert reader.get(evidence_file).status_code == reader.get(retained_file).status_code == 200
    export = reader.get('/api/export').json()
    assert len(export['notes']) == 1 and len(export['observations']) == len(export['observation_files']) == 2
    public = reader.get(site).json()['site']
    assert public['status'] == 'public' and all(not item['excerpt'] for item in public['sources'])
    assert reader.get('/api/places/' + place['id']).json()['place']['owner_id'] is None
    with app.state.store.connect() as db:
        assert not db.execute('SELECT 1 FROM users WHERE id=?', (identifier,)).fetchone()
        tombstone = dict(db.execute('SELECT * FROM users WHERE id=?', (DELETED_OWNER,)).fetchone())
        assert tombstone['role'] == 'deleted' and tombstone['password'] == 'disabled'
        hidden = json.loads(db.execute('SELECT document FROM evidence_sites WHERE id=?', (private_site.rsplit('/', 1)[1],)).fetchone()[0])
        assert hidden['name'] == 'Deleted search area' and 'lat' not in hidden and 'lon' not in hidden
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_deleting_reviewer_does_not_remove_other_users_published_data(tmp_path):
    app = create_app(tmp_path, ORIGIN, observations_enabled=True)
    owner, _ = client(app, 'source-author')
    reviewer, reviewer_id = client(app, 'moderator')
    promote(app, reviewer_id)
    site = public_area(owner, reviewer)
    assert remove(reviewer).status_code == 200
    assert TestClient(app).get(site).status_code == 200
    with app.state.store.connect() as db:
        assert db.execute('SELECT reviewed_by FROM evidence_sites').fetchone()[0] is None
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_deletion_does_not_follow_malformed_legacy_file_ids(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    owner, identifier = client(app, 'legacy')
    place = create(owner)
    with app.state.store.connect() as db:
        db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?)', ('../terra.sqlite3', place['id'], identifier, 'bad old metadata', 1, 0, time.time()))
    assert remove(owner).status_code == 200
    assert app.state.store.path.is_file() and owner.get('/api/health').status_code == 200


def test_delete_handles_optional_sales_children_without_removing_another_customer(tmp_path):
    app = create_app(tmp_path, ORIGIN, sales_enabled=True)
    owner, identifier = client(app, 'sales-remove')
    other, other_id = client(app, 'sales-keep')
    now = time.time()
    with app.state.store.connect() as db:
        db.execute("INSERT INTO campaigns VALUES('test-campaign','test-delete',1,'{}',NULL,?,?)", (now, now))
        for customer, suffix in [(identifier, 'remove'), (other_id, 'keep')]:
            lead_id, deal_id = 'lead-' + suffix, 'deal-' + suffix
            db.execute('INSERT INTO leads(id,campaign_id,campaign_version,name,email,contact_consent,use_case,feedback,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (lead_id, 'test-campaign', 1, suffix, suffix + '@example.test', 0, 'Class sample', '', now, now))
            db.execute('INSERT INTO lead_history(lead_id,action,actor,snapshot,created) VALUES(?,?,?,?,?)',
                       (lead_id, 'create', customer, '{}', now))
            db.execute('INSERT INTO sales_deals(id,lead_id,customer_id,state,created,updated) VALUES(?,?,?,?,?,?)',
                       (deal_id, lead_id, customer, 'inquiry', now, now))
            db.execute('INSERT INTO sales_tickets(id,deal_id,message,created) VALUES(?,?,?,?)',
                       ('ticket-' + suffix, deal_id, 'Keep support scoped to the customer', now))
            db.execute('INSERT INTO sales_events(deal_id,actor,action,detail,created) VALUES(?,?,?,?,?)',
                       (deal_id, identifier, 'test', 'Customer setup', now))
            db.execute('INSERT INTO sales_attempts(deal_id,request_key,outcome) VALUES(?,?,?)', (deal_id, 'key', 'test'))
            db.execute('INSERT INTO sales_receipts VALUES(?,?,?)', (deal_id, 'note-' + suffix, now))
    assert remove(owner).status_code == 200
    with app.state.store.connect() as db:
        assert [row[0] for row in db.execute('SELECT id FROM sales_deals')] == ['deal-keep']
        assert [row[0] for row in db.execute('SELECT id FROM leads')] == ['lead-keep']
        for table in ('sales_events', 'sales_attempts', 'sales_receipts', 'sales_tickets'):
            assert db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 1
        assert db.execute('SELECT actor FROM sales_events').fetchone()[0] == 'deleted-account'
        assert other.get('/api/session').json()['user']['id'] == other_id
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
