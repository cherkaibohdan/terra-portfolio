"""The class launcher must not adopt deployment data or expose exercise roles."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api import create_app
from run_sales_demo import PURPOSE, prepare

ORIGIN = 'http://127.0.0.1:8814'


def client(app, host='127.0.0.1', origin=ORIGIN):
    return TestClient(app, base_url=ORIGIN, client=(host, 12345),
                      headers={'Origin': origin}, raise_server_exceptions=False)


def test_launcher_refuses_existing_unmarked_data_before_creating_anything(tmp_path):
    existing = tmp_path / 'existing'
    existing.mkdir()
    sentinel = existing / 'store.sqlite'
    sentinel.write_bytes(b'preserve this existing store')
    with pytest.raises(ValueError, match='empty exercise data folder'):
        prepare(existing)
    assert sentinel.read_bytes() == b'preserve this existing store'
    assert list(existing.iterdir()) == [sentinel]


def test_launcher_ignores_inherited_deployment_and_mail_settings(tmp_path, monkeypatch):
    deployed = tmp_path / 'deployed'
    monkeypatch.setenv('TERRA_DATA', str(deployed))
    monkeypatch.setenv('TERRA_ORIGIN', 'https://example.test')
    monkeypatch.setenv('TERRA_SMTP_HOST', 'smtp.example.test')
    monkeypatch.setenv('TERRA_MAIL_FROM', 'operator@example.test')
    # prepare clears only the process-local environment. monkeypatch restores it.
    app = prepare(tmp_path / 'exercise')
    assert not deployed.exists()
    assert app.state.send_reset is None
    assert client(app).get('/api/sales/config').json()['demo'] is True
    assert json.loads((tmp_path / 'exercise/sales-exercise.json').read_text())['purpose'] == PURPOSE


def test_role_switch_requires_loopback_origin_and_a_known_fixture(tmp_path):
    app = prepare(tmp_path / 'exercise')
    url = '/api/sales-demo/session'
    assert client(app, host='198.51.100.5').post(url, json={'role': 'demo-operator'}).status_code == 403
    assert client(app, origin='https://unrelated.example').post(url, json={'role': 'demo-operator'}).status_code == 403
    c = client(app)
    for invalid in ('admin', {}, None, ['demo-operator']):
        assert c.post(url, json={'role': invalid}).status_code == 422
    switched = c.post(url, json={'role': 'demo-operator'})
    assert switched.status_code == 200
    assert c.get('/api/session').json()['user']['role'] == 'admin'
    assert c.post('/api/sales/inquiries', json={'use_case': 'Missing CSRF', 'request_key': 'key'}).status_code == 403
    # Default website and explicitly enabled free extension have no role bypass.
    for name, enabled in [('default', False), ('free', True)]:
        plain = create_app(tmp_path / name, ORIGIN, sales_enabled=enabled)
        assert client(plain).post(url, json={'role': 'demo-operator'}).status_code != 200


def test_restart_keeps_records_and_fixture_identity(tmp_path):
    folder = tmp_path / 'exercise'
    app = prepare(folder)
    c = client(app)
    r = c.post('/api/sales-demo/session', json={'role': 'demo-customer'})
    c.headers['X-CSRF-Token'] = r.json()['csrf']
    r = c.post('/api/sales/inquiries', json={'use_case': 'Private notes for public park visits', 'request_key': 'restart'})
    assert r.status_code == 200, r.text
    ident = r.json()['id']
    restarted = prepare(folder)
    again = client(restarted)
    again.cookies.update(c.cookies)
    assert again.get('/api/session').json()['user']['id'] == 'demo-customer'
    assert again.get('/api/sales/deals').json()['deals'][0]['id'] == ident
    with restarted.state.store.connect() as db:
        assert db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 3


def test_default_app_does_not_add_sales_tables(tmp_path):
    app = create_app(tmp_path, ORIGIN)
    assert client(app).get('/api/sales/config').status_code == 404
    with app.state.store.connect() as db:
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'sales_%'").fetchall()


def test_public_forwarded_host_cannot_serve_demo_or_issue_an_operator_session(tmp_path):
    app = prepare(tmp_path / 'exercise')
    c = client(app)
    c.headers['Host'] = 'public.trycloudflare.com'
    assert c.post('/api/sales-demo/session', json={'role': 'demo-operator'}).status_code == 403
    assert c.get('/api/sales/config').status_code == 403


def test_sales_assets_exist_only_in_explicit_preview(tmp_path):
    default = client(create_app(tmp_path / 'default', ORIGIN))
    enabled = client(create_app(tmp_path / 'enabled', ORIGIN, sales_enabled=True))
    for path in ('/sales.html', '/sales.css', '/sales.js'):
        assert default.get(path).status_code == 404
        assert enabled.get(path).status_code == 200
