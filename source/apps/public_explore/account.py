"""Small account recovery and removal flows; no external mail dependency."""
import json
import re
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from store import password_hash, password_matches, text, token_hash

DELETED_OWNER = '__deleted_account__'
RECOVERY_ERROR = 'Email or recovery code is incorrect'


def remove_account(store, identifier, expected_password):
    """Remove the account's data without cascading through other people's work."""
    paths = []
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute('SELECT email,password FROM users WHERE id=?', (identifier,)).fetchone()
        if not current or not secrets.compare_digest(current['password'], expected_password):
            raise HTTPException(401, 'Account changed. Sign in again before deleting it.')
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        file_ids = [row[0] for row in db.execute('SELECT id FROM files WHERE owner=?', (identifier,))]
        if 'evidence_files' in tables:
            file_ids += [row[0] for row in db.execute('SELECT id FROM evidence_files WHERE owner=?', (identifier,))]
        for file_id in file_ids:
            if re.fullmatch(r'[0-9a-f]{32}', file_id):
                paths.extend((store.files / file_id, store.files / (file_id + '-public.jpg')))

        # Remove authored notes/files even when they had been shared publicly.
        db.execute('DELETE FROM notes WHERE owner=?', (identifier,))
        db.execute('DELETE FROM files WHERE owner=?', (identifier,))
        for place in db.execute('SELECT id,status,document FROM places WHERE owner=?', (identifier,)).fetchall():
            others = db.execute('SELECT 1 FROM notes WHERE place_id=? UNION ALL SELECT 1 FROM files WHERE place_id=? LIMIT 1',
                                (place['id'], place['id'])).fetchone()
            if place['status'] == 'public':
                document = json.loads(place['document'])
                document['permission'] = ''
                db.execute("UPDATE places SET owner=NULL,document=?,review_note='',version=version+1,updated=? WHERE id=?",
                           (json.dumps(document), time.time(), place['id']))
            elif others:
                # This hidden placeholder retains others' journal/file references,
                # without keeping the deleted owner's private source or geometry.
                db.execute("UPDATE places SET owner=NULL,status='archived',document=?,review_note='',version=version+1,updated=? WHERE id=?",
                           (json.dumps({'name': 'Deleted place'}), time.time(), place['id']))
            else:
                db.execute('DELETE FROM places WHERE id=?', (place['id'],))

        if 'evidence_sites' in tables:
            db.execute('UPDATE evidence_sites SET reviewed_by=NULL WHERE reviewed_by=?', (identifier,))
            db.execute('UPDATE evidence_observations SET reviewed_by=NULL WHERE reviewed_by=?', (identifier,))
            db.execute('DELETE FROM evidence_files WHERE owner=?', (identifier,))
            db.execute('DELETE FROM evidence_observations WHERE owner=?', (identifier,))
            for site in db.execute('SELECT id,status,document FROM evidence_sites WHERE owner=?', (identifier,)).fetchall():
                others = db.execute('SELECT 1 FROM evidence_observations WHERE site_id=? LIMIT 1', (site['id'],)).fetchone()
                if site['status'] != 'public' and not others:
                    db.execute('DELETE FROM evidence_sites WHERE id=?', (site['id'],))
                    continue
                # The schema requires an owner. This non-login identity has no
                # password hash, recovery code or sessions and never represents a user.
                db.execute("INSERT OR IGNORE INTO users(id,email,name,password,role,created) VALUES(?,?,?,'disabled','deleted',?)",
                           (DELETED_OWNER, secrets.token_hex(24) + '@deleted.invalid', 'Deleted account', time.time()))
                if site['status'] == 'public':
                    document = json.loads(site['document'])
                    for source in document.get('sources', []):
                        source['excerpt'] = ''
                    status = 'public'
                else:
                    document = {'name': 'Deleted search area', 'kind': 'Other', 'sources': [], 'summary': '', 'sensitive': True}
                    status = 'private'
                db.execute('UPDATE evidence_sites SET owner=?,document=?,status=? WHERE id=?',
                           (DELETED_OWNER, json.dumps(document), status, site['id']))

        if 'lead_searches' in tables:
            for row in db.execute('SELECT id FROM lead_searches WHERE owner=?', (identifier,)):
                if re.fullmatch(r'[0-9a-f]{24}', row['id']):
                    paths.extend(store.directory / 'leads' / (row['id'] + suffix)
                                 for suffix in ('.npz', '.png', '.pending.npz'))
        # Private detector records, sessions, reset tokens, saves and recovery
        # hashes cascade with the user. Sales tables use explicit child deletes.
        if 'sales_deals' in tables:
            lead_ids = [row[0] for row in db.execute('SELECT lead_id FROM sales_deals WHERE customer_id=?', (identifier,))]
            for child in ('sales_receipts', 'sales_fulfillments', 'sales_attempts', 'sales_tickets', 'sales_events'):
                if child in tables:
                    db.execute(f'DELETE FROM {child} WHERE deal_id IN (SELECT id FROM sales_deals WHERE customer_id=?)', (identifier,))
            db.execute('DELETE FROM sales_deals WHERE customer_id=?', (identifier,))
            for lead_id in lead_ids:
                if not db.execute('SELECT 1 FROM sales_deals WHERE lead_id=?', (lead_id,)).fetchone():
                    db.execute('DELETE FROM lead_history WHERE lead_id=?', (lead_id,))
                    db.execute('DELETE FROM leads WHERE id=?', (lead_id,))
            db.execute("UPDATE sales_events SET actor='deleted-account' WHERE actor=?", (identifier,))
        for table in ('audit', 'campaign_history', 'lead_history'):
            if table in tables:
                db.execute(f'UPDATE {table} SET actor=NULL WHERE actor=?', (identifier,))
        if 'owner_invites' in tables:
            db.execute('DELETE FROM owner_invites WHERE email=?', (current['email'],))
        db.execute('DELETE FROM users WHERE id=?', (identifier,))

    for path in paths:
        # Storage names are generated IDs. Also constrain old databases' values
        # before removing file bytes; no data-store path can escape its root.
        if not path.resolve().is_relative_to(store.directory.resolve()):
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            # Removed metadata makes any held-open or failed-to-remove byte copy
            # inaccessible through Terra. Normal storage backups have their own retention.
            pass


def register_account_actions(app, store, user, body, rate, session_response):
    with store.connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS account_recovery(
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            hash TEXT NOT NULL UNIQUE, created REAL NOT NULL)''')

    def configured(identifier):
        with store.connect() as db:
            return bool(db.execute('SELECT 1 FROM account_recovery WHERE user_id=?', (identifier,)).fetchone())
    app.state.recovery_code_configured = configured

    def current_password(actor, payload):
        rate.check(('account-confirm', actor['id']), 8, 900)
        if not password_matches(payload.get('current'), actor['password']):
            raise HTTPException(401, 'Current password is incorrect')

    @app.post('/api/account/recovery-code')
    async def create_recovery_code(request: Request):
        actor = user(request, True)
        rate.check(('recovery-create-ip', request.client.host if request.client else ''), 8, 900)
        payload = await body(request)
        current_password(actor, payload)
        code = secrets.token_urlsafe(32)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            latest = db.execute('SELECT password FROM users WHERE id=?', (actor['id'],)).fetchone()
            if not latest or not secrets.compare_digest(latest['password'], actor['password']):
                raise HTTPException(401, 'Account changed. Sign in again.')
            db.execute('INSERT INTO account_recovery VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET hash=excluded.hash,created=excluded.created',
                       (actor['id'], token_hash(code), time.time()))
        return {'code': code}

    @app.post('/api/recover-account')
    async def recover_account(request: Request):
        rate.check(('recovery-use-ip', request.client.host if request.client else ''), 8, 900)
        payload = await body(request)
        email = text(payload.get('email'), 254, True).lower()
        # A stranger at another address must not lock a known account out.
        rate.check(('recovery-use-email', email, request.client.host if request.client else ''), 8, 900)
        code = text(payload.get('code'), 200, True)
        hashed = password_hash(payload.get('password'))
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT u.id FROM users u JOIN account_recovery r ON r.user_id=u.id WHERE u.email=? AND r.hash=? AND u.role!='deleted'",
                             (email, token_hash(code))).fetchone()
            if not row:
                raise HTTPException(400, RECOVERY_ERROR)
            identifier = row['id']
            db.execute('UPDATE users SET password=? WHERE id=?', (hashed, identifier))
            db.execute('DELETE FROM account_recovery WHERE user_id=?', (identifier,))
            db.execute('DELETE FROM reset_tokens WHERE user_id=?', (identifier,))
            db.execute('DELETE FROM sessions WHERE user_id=?', (identifier,))
        return session_response(identifier)

    @app.delete('/api/account')
    async def delete_account(request: Request):
        actor = user(request, True)
        payload = await body(request)
        if payload.get('confirmed') is not True:
            raise ValueError('Confirm account deletion')
        current_password(actor, payload)
        remove_account(store, actor['id'], actor['password'])
        response = JSONResponse({'ok': True})
        response.delete_cookie('terra_session', path='/')
        return response
