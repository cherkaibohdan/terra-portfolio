"""One-time owner invitation integration and transaction checks."""

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import create_app
from bootstrap import INVALID_INVITE, create_owner_invite
from store import password_matches, token_hash


ORIGIN = 'http://testserver'
EMAIL = 'owner@example.com'
PASSWORD = 'private-owner-password'


@pytest.fixture
def setup(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    client = TestClient(app, headers={'Origin': ORIGIN})
    assert '/api/setup-owner' in {route.path for route in app.routes}, 'Register bootstrap in create_app'
    return app, client


def details(token, **changes):
    return {'token': token, 'email': EMAIL, 'name': 'Owner', 'password': PASSWORD, **changes}


def consume(client, token, **changes):
    return client.post('/api/setup-owner', json=details(token, **changes))


def account_rows(store):
    with store.connect() as db:
        return [dict(row) for row in db.execute('SELECT * FROM users')]


def test_local_invites_are_hashed_normalized_and_replace_prior_invite(setup):
    app, client = setup
    first = create_owner_invite(app.state.store, ' Owner@Example.COM ')
    second = create_owner_invite(app.state.store, EMAIL)
    assert len(first) >= 43 and first != second
    with app.state.store.connect() as db:
        rows = [dict(row) for row in db.execute('SELECT * FROM owner_invites ORDER BY rowid')]
    assert rows[0]['hash'] == token_hash(first)
    assert rows[0]['email'] == EMAIL and rows[0]['used'] is not None
    assert rows[1]['used'] is None
    assert first not in str(rows) and second not in str(rows)
    assert consume(client, first).status_code == 400
    assert consume(client, second).status_code == 200


@pytest.mark.parametrize('email', ['missing-at', '', 'a@b', 'x y@example.com', None])
def test_local_operator_rejects_bad_email_without_adding_invite(setup, email):
    app, _ = setup
    with pytest.raises(ValueError):
        create_owner_invite(app.state.store, email)
    with app.state.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM owner_invites').fetchone()[0] == 0


def test_owner_created_and_session_issued_only_after_commit(setup, monkeypatch):
    app, client = setup
    store = app.state.store
    token = create_owner_invite(store, EMAIL)
    make_session = store.new_session

    def committed_session(ident):
        # A separate connection sees the committed promotion and consumed link.
        with store.connect() as db:
            assert db.execute('SELECT role FROM users WHERE id=?', (ident,)).fetchone()['role'] == 'admin'
            assert db.execute('SELECT used FROM owner_invites WHERE hash=?', (token_hash(token),)).fetchone()['used'] is not None
        return make_session(ident)

    monkeypatch.setattr(store, 'new_session', committed_session)
    response = consume(client, token, email=' OWNER@EXAMPLE.COM ')
    assert response.status_code == 200, response.text
    assert 'HttpOnly' in response.headers['set-cookie']
    assert response.json()['csrf']
    session = client.get('/api/session').json()['user']
    assert session['email'] == EMAIL and session['role'] == 'admin'
    account = account_rows(store)[0]
    assert account['password'] != PASSWORD and password_matches(PASSWORD, account['password'])


@pytest.mark.parametrize('token', ['', 'a' * 201, 'not-the-secret', None])
def test_missing_invalid_and_oversized_tokens_share_generic_error(setup, token):
    app, client = setup
    create_owner_invite(app.state.store, EMAIL)
    response = consume(client, token)
    assert response.status_code == 400
    assert response.json()['detail'] == INVALID_INVITE
    assert account_rows(app.state.store) == []
    assert client.get('/api/session').json()['user'] is None


def test_wrong_email_preserves_invite_and_creates_no_account(setup):
    app, client = setup
    token = create_owner_invite(app.state.store, EMAIL)
    response = consume(client, token, email='someone-else@example.com')
    assert response.status_code == 400 and response.json()['detail'] == INVALID_INVITE
    assert account_rows(app.state.store) == []
    assert consume(client, token).status_code == 200


def test_expired_invite_creates_no_account(setup):
    app, client = setup
    token = create_owner_invite(app.state.store, EMAIL)
    with app.state.store.connect() as db:
        db.execute('UPDATE owner_invites SET expires=? WHERE hash=?', (time.time() - 1, token_hash(token)))
    response = consume(client, token)
    assert response.status_code == 400 and response.json()['detail'] == INVALID_INVITE
    assert account_rows(app.state.store) == []


def test_invite_cannot_be_replayed(setup):
    app, first = setup
    token = create_owner_invite(app.state.store, EMAIL)
    assert consume(first, token).status_code == 200
    with TestClient(app, headers={'Origin': ORIGIN}) as second:
        response = consume(second, token)
        assert response.status_code == 400 and response.json()['detail'] == INVALID_INVITE
        assert second.get('/api/session').json()['user'] is None
    with app.state.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='owner-setup'").fetchone()[0] == 1


def test_simultaneous_consumers_only_create_one_owner_session(setup):
    app, _ = setup
    token = create_owner_invite(app.state.store, EMAIL)
    start = Barrier(2)

    def attempt(_):
        with TestClient(app, headers={'Origin': ORIGIN}) as client:
            start.wait(timeout=10)
            return consume(client, token).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = list(executor.map(attempt, range(2)))
    assert sorted(statuses) == [200, 400]
    with app.state.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0] == 1


def test_existing_account_requires_current_password_and_preserves_details(setup):
    app, client = setup
    original = client.post('/api/register', json={
        'email': EMAIL, 'name': 'Original name', 'password': PASSWORD,
    })
    assert original.status_code == 200
    before = account_rows(app.state.store)[0]
    token = create_owner_invite(app.state.store, EMAIL)
    wrong = consume(client, token, password='different-password')
    assert wrong.status_code == 400 and wrong.json()['detail'] == INVALID_INVITE
    assert account_rows(app.state.store)[0] == before
    assert consume(client, token, name='Replacement name').status_code == 200
    after = account_rows(app.state.store)[0]
    assert after == {**before, 'role': 'admin'}


def test_regular_registration_cannot_create_owner_without_invite(setup):
    app, client = setup
    response = client.post('/api/register', json={
        'email': EMAIL, 'name': 'Ordinary user', 'password': PASSWORD, 'role': 'admin',
    })
    assert response.status_code == 200
    assert client.get('/api/session').json()['user']['role'] == 'user'
    assert consume(client, 'invented-secret').status_code == 400
    assert account_rows(app.state.store)[0]['role'] == 'user'


def test_owner_setup_rejects_cross_origin_without_consuming_invite(setup):
    app, client = setup
    token = create_owner_invite(app.state.store, EMAIL)
    response = client.post('/api/setup-owner', json=details(token), headers={'Origin': 'https://other.example'})
    assert response.status_code == 403
    assert consume(client, token).status_code == 200


def test_owner_setup_has_ip_limit_and_bounded_json(setup):
    app, client = setup
    token = create_owner_invite(app.state.store, EMAIL)
    too_large = client.post('/api/setup-owner', content=b'{' + b' ' * (512 * 1024))
    assert too_large.status_code == 413
    for _ in range(4):
        assert consume(client, 'invalid').status_code == 400
    assert consume(client, token).status_code == 429
    assert account_rows(app.state.store) == []


def test_invalid_password_does_not_consume_setup_link(setup):
    app, client = setup
    token = create_owner_invite(app.state.store, EMAIL)
    assert consume(client, token, password='short').status_code == 422
    assert account_rows(app.state.store) == []
    assert consume(client, token).status_code == 200
