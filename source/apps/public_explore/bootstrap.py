"""Local-operator invitations for one-time owner setup.

There is intentionally no HTTP endpoint for creating invitations. The raw secret
is returned only to the local operator; only its digest is stored in SQLite.
"""

import math
import re
import secrets
import time

from fastapi import HTTPException, Request

from store import password_hash, password_matches, text, token_hash


INVALID_INVITE = 'Setup link is invalid or expired, or the account details do not match'


def _email(value):
    email = text(value, 254, True).lower()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        raise ValueError('Enter a valid email address')
    return email


def _ensure_owner_invites(store):
    with store.connect() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS owner_invites(
            hash TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            expires REAL NOT NULL,
            used REAL
        )''')
        db.execute('CREATE INDEX IF NOT EXISTS owner_invite_email ON owner_invites(email)')


def create_owner_invite(store, email, ttl=86400):
    """Create a secret owner invitation. Call only from a local operator command."""
    email = _email(email)
    if (isinstance(ttl, bool) or not isinstance(ttl, (int, float))
            or not math.isfinite(ttl) or ttl <= 0):
        raise ValueError('Invitation lifetime must be positive')
    _ensure_owner_invites(store)
    token = secrets.token_urlsafe(32)
    now = time.time()
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('UPDATE owner_invites SET used=? WHERE email=? AND used IS NULL', (now, email))
        db.execute('INSERT INTO owner_invites(hash,email,expires,used) VALUES(?,?,?,NULL)',
                   (token_hash(token), email, now + ttl))
    return token


def register_bootstrap(app, store, body, rate, origin, session_response):
    """Install consumption only; normal origin checks must also cover this route."""
    _ensure_owner_invites(store)

    @app.post('/api/setup-owner')
    async def setup_owner(request: Request):
        if request.headers.get('origin') != origin:
            raise HTTPException(403, 'Origin rejected')
        rate.check(('setup-owner', request.client.host if request.client else ''), 5, 300)
        payload = await body(request)
        try:
            email = _email(payload.get('email'))
            token = text(payload.get('token'), 200, True)
        except ValueError:
            raise HTTPException(400, INVALID_INVITE)
        name = text(payload.get('name'), 80, True)
        # Validate and hash before taking SQLite's write lock. An existing
        # account is verified separately, and its name/password stay intact.
        hashed = password_hash(payload.get('password'))
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            now = time.time()
            invite = db.execute('''SELECT hash FROM owner_invites
                WHERE hash=? AND email=? AND used IS NULL AND expires>?''',
                (token_hash(token), email, now)).fetchone()
            if not invite:
                raise HTTPException(400, INVALID_INVITE)
            account = db.execute('SELECT id,password FROM users WHERE email=?', (email,)).fetchone()
            if account:
                if not password_matches(payload.get('password'), account['password']):
                    raise HTTPException(400, INVALID_INVITE)
                ident = account['id']
                db.execute("UPDATE users SET role='admin' WHERE id=?", (ident,))
            else:
                ident = secrets.token_hex(16)
                db.execute('''INSERT INTO users(id,email,name,password,role,created)
                    VALUES(?,?,?,?,?,?)''', (ident, email, name, hashed, 'admin', now))
            # The write lock keeps simultaneous consumers from both succeeding.
            db.execute('UPDATE owner_invites SET used=? WHERE hash=? AND used IS NULL',
                       (now, invite['hash']))
            db.execute('INSERT INTO audit(actor,action,place_id,created) VALUES(?,?,NULL,?)',
                       (ident, 'owner-setup', now))
        # Never issue a session for an uncommitted promotion or creation.
        return session_response(ident)
