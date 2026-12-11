"""Independent checks for credential revocation during overlapping requests."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import anyio
from fastapi.testclient import TestClient
import pytest

import api

ORIGIN = 'http://testserver'
PASSWORD = 'independent-review-password'


def register(app):
    client = TestClient(app, headers={'Origin': ORIGIN})
    reply = client.post('/api/register', json={
        'name': 'Review fixture', 'email': 'review-fixture@example.test', 'password': PASSWORD,
    })
    assert reply.status_code == 200, reply.text
    client.headers['X-CSRF-Token'] = reply.json()['csrf']
    return client


@pytest.mark.parametrize('revocation', ['recover', 'delete'])
def test_stale_password_request_cannot_restore_access_after_recovery_or_deletion(tmp_path, monkeypatch, revocation):
    pending, release = Event(), Event()
    original_body = api.body

    async def delayed_password_body(request):
        payload = await original_body(request)
        if request.url.path == '/api/password':
            # Model a body that finishes arriving after a separate request has
            # revoked the actor snapshot obtained before awaiting this body.
            pending.set()
            assert await anyio.to_thread.run_sync(lambda: release.wait(10))
        return payload

    monkeypatch.setattr(api, 'body', delayed_password_body)
    app = api.create_app(tmp_path, ORIGIN)
    stale = register(app)
    other = TestClient(app, headers={'Origin': ORIGIN})
    if revocation == 'recover':
        code = stale.post('/api/account/recovery-code', json={'current': PASSWORD}).json()['code']
    else:
        other.cookies.update(stale.cookies)
        other.headers['X-CSRF-Token'] = stale.headers['X-CSRF-Token']
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(stale.post, '/api/password', json={
            'current': PASSWORD, 'password': 'stale-request-new-password',
        })
        try:
            assert pending.wait(10), 'Password request did not reach the controlled body pause'
            if revocation == 'recover':
                response = other.post('/api/recover-account', json={
                    'email': 'review-fixture@example.test', 'code': code, 'password': 'recovered-new-password',
                })
            else:
                response = other.request('DELETE', '/api/account', json={'current': PASSWORD, 'confirmed': True})
            assert response.status_code == 200, response.text
        finally:
            release.set()
        changed = future.result(timeout=10)
    assert changed.status_code == 401, changed.text
    assert stale.get('/api/export').status_code == 401
    failed = other.post('/api/login', json={
        'email': 'review-fixture@example.test', 'password': 'stale-request-new-password',
    })
    assert failed.status_code == 401
    if revocation == 'recover':
        success = other.post('/api/login', json={
            'email': 'review-fixture@example.test', 'password': 'recovered-new-password',
        })
        assert success.status_code == 200, success.text
    with app.state.store.connect() as db:
        assert not db.execute('PRAGMA foreign_key_check').fetchall()


def test_ordinary_password_change_still_succeeds_and_preserves_saved_recovery_code(tmp_path):
    app = api.create_app(tmp_path, ORIGIN)
    owner = register(app)
    code = owner.post('/api/account/recovery-code', json={'current': PASSWORD}).json()['code']
    reply = owner.post('/api/password', json={'current': PASSWORD, 'password': 'ordinary-new-password'})
    assert reply.status_code == 200, reply.text
    assert owner.get('/api/session').json()['user']
    anonymous = TestClient(app, headers={'Origin': ORIGIN})
    assert anonymous.post('/api/login', json={'email': 'review-fixture@example.test', 'password': PASSWORD}).status_code == 401
    assert anonymous.post('/api/login', json={'email': 'review-fixture@example.test', 'password': 'ordinary-new-password'}).status_code == 200
    # Backup-code retention across an ordinary password change is intentional.
    assert anonymous.post('/api/recover-account', json={
        'email': 'review-fixture@example.test', 'code': code, 'password': 'another-new-password',
    }).status_code == 200
