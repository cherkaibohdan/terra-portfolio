"""Persistent public-app records. This database never opens the private mapping stores."""
import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

# Type describes what a place is. It never implies access, publication or sensitivity.
TYPES = {'Cave', 'Lava tube', 'Tunnel', 'Storm drain', 'Catacomb', 'Mine', 'Heritage site', 'Other'}
ACCESS = {'Unknown', 'Tour', 'Trail', 'Viewpoint', 'Permit', 'Permission', 'Closed'}

def text(value, limit=2000, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError('Missing or invalid text')
    # Lone surrogates store fine but break every later JSON response containing them.
    if any(0xD800 <= ord(c) <= 0xDFFF or (ord(c) < 32 and c not in '\n\r\t') for c in value):
        raise ValueError('Text contains unsupported characters')
    return value.strip()

def url(value):
    value = text(value, 1000)
    if value:
        parsed = urlparse(value)
        if parsed.scheme not in {'https', 'http'} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Use an http or https link')
    return value

def coordinate(value, limit):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or abs(value) > limit or not math.isfinite(value):
        raise ValueError('Invalid map coordinates')
    return value

def geometry(value):
    if not isinstance(value, dict) or value.get('type') != 'FeatureCollection':
        raise ValueError('Use a GeoJSON FeatureCollection')
    features = value.get('features')
    if not isinstance(features, list) or len(features) > 200:
        raise ValueError('Maximum 200 mapped features')
    result, count = [], 0
    def point(p):
        nonlocal count
        count += 1
        if count > 10000 or not isinstance(p, list) or len(p) != 2:
            raise ValueError('Use at most 10,000 longitude/latitude pairs')
        return [coordinate(p[0], 180), coordinate(p[1], 90)]
    def line(points, minimum=2):
        if not isinstance(points, list) or len(points) < minimum:
            raise ValueError('Not enough geometry points')
        return [point(p) for p in points]
    for f in features:
        if not isinstance(f, dict) or f.get('type') != 'Feature' or not isinstance(f.get('geometry'), dict):
            raise ValueError('Invalid GeoJSON feature')
        g, props = f['geometry'], f.get('properties') or {}
        if not isinstance(props, dict):
            raise ValueError('Invalid geometry properties')
        kind, coords = g.get('type'), g.get('coordinates')
        if kind == 'Point':
            coords = point(coords)
        elif kind == 'LineString':
            coords = line(coords)
        elif kind == 'MultiLineString':
            if not isinstance(coords, list) or not coords: raise ValueError('Empty passage')
            coords = [line(c) for c in coords]
        elif kind == 'Polygon':
            if not isinstance(coords, list) or not coords: raise ValueError('Empty footprint')
            coords = [line(c, 4) for c in coords]
            if any(c[0] != c[-1] for c in coords): raise ValueError('Close polygon rings')
        else:
            raise ValueError('Supported geometry: Point, LineString, MultiLineString, Polygon')
        clean_props = {
            'kind':'entrance' if kind == 'Point' else 'passage',
            'name':text(props.get('name', ''), 120),
            'access':text(props.get('access', 'Unknown'), 120),
            'confidence':text(props.get('confidence', 'unverified'), 120),
            'source_url':url(props.get('source_url', '')),
        }
        if kind == 'Point':
            role = props.get('role', 'entrance')
            if not isinstance(role, str) or role not in {'entrance', 'exit', 'waypoint'}:
                raise ValueError('Choose an entrance, exit or waypoint')
            clean_props['role'] = role
            if 'id' in props:
                clean_props['id'] = waypoint_id(props['id'])
        if 'from' in props or 'to' in props:
            if kind != 'LineString' or 'from' not in props or 'to' not in props:
                raise ValueError('Connections need two waypoint references and a LineString')
            clean_props['from'] = waypoint_id(props['from'])
            clean_props['to'] = waypoint_id(props['to'])
        result.append({'type':'Feature', 'geometry':{'type':kind, 'coordinates':coords}, 'properties':clean_props})
    # Resolve references after reading every feature, so imported feature order is
    # irrelevant. Legacy points/passages without references remain valid GeoJSON.
    waypoints = {}
    for f in result:
        props = f['properties']
        if f['geometry']['type'] == 'Point' and 'id' in props:
            if props['id'] in waypoints:
                raise ValueError('Waypoint IDs must be unique')
            waypoints[props['id']] = f['geometry']['coordinates']
    for f in result:
        props = f['properties']
        if 'from' not in props:
            continue
        start, end = props['from'], props['to']
        if start == end or start not in waypoints or end not in waypoints:
            raise ValueError('Connect two different existing waypoints')
        coords = f['geometry']['coordinates']
        if coords[0] != waypoints[start] or coords[-1] != waypoints[end]:
            raise ValueError('Connection endpoints must match their waypoints')
    return {'type':'FeatureCollection', 'features':result}


def waypoint_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', value):
        raise ValueError('Invalid waypoint ID')
    return value

def place_document(value):
    if not isinstance(value, dict): raise ValueError('Invalid place')
    if not isinstance(value.get('type'), str) or not isinstance(value.get('access'), str) or value['type'] not in TYPES or value['access'] not in ACCESS: raise ValueError('Invalid type or access')
    if not isinstance(value.get('precision', 'exact'), str) or value.get('precision', 'exact') not in {'regional', 'exact'}: raise ValueError('Invalid location precision')
    if not isinstance(value.get('sensitive', False), bool): raise ValueError('Invalid sensitivity')
    return {
        'name':text(value.get('name'), 160, True), 'region':text(value.get('region', ''), 160),
        'type':value['type'], 'access':value['access'], 'lat':coordinate(value.get('lat'), 90), 'lng':coordinate(value.get('lng'), 180),
        'description':text(value.get('description', ''), 5000), 'rules':text(value.get('rules', ''), 3000),
        'source_url':url(value.get('source_url', '')), 'permit_url':url(value.get('permit_url', '')),
        'permission':text(value.get('permission', ''), 2000), 'sensitive':value.get('sensitive', False),
        'precision':value.get('precision', 'exact'), 'geometry':geometry(value.get('geometry', {'type':'FeatureCollection','features':[]})),
    }

def password_hash(password, salt=None):
    if not isinstance(password, str) or not 12 <= len(password) <= 200: raise ValueError('Password must be 12–200 characters')
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + ':' + digest

def password_matches(password, stored):
    try:
        return hmac.compare_digest(password_hash(password, stored.split(':')[0]), stored)
    except (ValueError, TypeError): return False

def token_hash(token): return hashlib.sha256(token.encode()).hexdigest()

class Store:
    def __init__(self, directory, seed=True):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.files = self.directory / 'files'
        self.files.mkdir(exist_ok=True)
        self.path = self.directory / 'terra.sqlite3'
        new_store = not self.path.exists()
        with self.connect() as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES(1);
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, csrf TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS reset_tokens(hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS places(id TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE, status TEXT NOT NULL, document TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, updated REAL NOT NULL, review_note TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, body TEXT NOT NULL, date TEXT NOT NULL DEFAULT '', shared INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, version INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, size INTEGER NOT NULL, shared INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS saves(user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE, PRIMARY KEY(user_id,place_id));
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT NOT NULL, place_id TEXT, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS app_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS note_places ON notes(place_id);
            CREATE INDEX IF NOT EXISTS file_places ON files(place_id);
            CREATE INDEX IF NOT EXISTS session_user ON sessions(user_id);
            ''')
            if 'version' not in {r['name'] for r in db.execute('PRAGMA table_info(notes)')}:
                db.execute('ALTER TABLE notes ADD COLUMN version INTEGER NOT NULL DEFAULT 1')
            db.execute('INSERT OR IGNORE INTO schema_version VALUES(2)')
            if seed and not db.execute("SELECT 1 FROM app_meta WHERE key='seed_v1'").fetchone():
                # Existing stores already received the original seeds. Respect any
                # removals made there instead of silently restoring them on restart.
                if new_store:
                    for p in json.loads((Path(__file__).parent / 'seed.json').read_text(encoding='utf-8')):
                        db.execute('INSERT INTO places(id,owner,status,document,updated) VALUES(?,NULL,?,?,?)', (p['id'], 'public', json.dumps(place_document(p)), time.time()))
                db.execute("INSERT INTO app_meta VALUES('seed_v1','loaded')")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db: yield db
        finally: db.close()

    def session(self, token):
        if not token: return None
        with self.connect() as db:
            row=db.execute("SELECT users.*, sessions.csrf FROM sessions JOIN users ON users.id=sessions.user_id WHERE hash=? AND expires>? AND users.role!='deleted'", (token_hash(token),time.time())).fetchone()
        return dict(row) if row else None

    @staticmethod
    def attachment_bytes(db, owner_id):
        used = db.execute('SELECT COALESCE(SUM(size),0) FROM files WHERE owner=?', (owner_id,)).fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evidence_files'").fetchone():
            used += db.execute('SELECT COALESCE(SUM(size),0) FROM evidence_files WHERE owner=?', (owner_id,)).fetchone()[0]
        return used

    def new_session(self, user_id):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (token_hash(token), user_id, csrf, time.time()+7*86400))
        return token, csrf

    @staticmethod
    def visible(row, user):
        return row and row['status'] != 'archived' and (row['status']=='public' or (user and (row['owner']==user['id'] or user['role']=='admin')))

    @staticmethod
    def serialize(row, user=None):
        result = {**json.loads(row['document']), 'id':row['id'], 'owner_id':row['owner'], 'status':row['status'], 'version':row['version'], 'updated':row['updated'], 'review_note':row['review_note']}
        # Free-text publication permission and reviewer notes are for the owner
        # and reviewers only; other viewers get the rest of the public record.
        if not (user and (row['owner']==user['id'] or user['role']=='admin')):
            result.pop('permission', None); result.pop('review_note', None)
        return result

    def get_place(self, place_id, user):
        with self.connect() as db: row=db.execute('SELECT * FROM places WHERE id=?',(place_id,)).fetchone()
        return self.serialize(row,user) if self.visible(row,user) else None

    def list_places(self, user):
        with self.connect() as db:
            if user and user['role']=='admin': rows=db.execute("SELECT * FROM places WHERE status!='archived' ORDER BY updated DESC").fetchall()
            else: rows=db.execute("SELECT * FROM places WHERE status!='archived' AND (status='public' OR owner=?) ORDER BY updated DESC",(user['id'] if user else '',)).fetchall()
        return [self.serialize(r,user) for r in rows]

    def audit(self, db, user, action, place_id):
        db.execute('INSERT INTO audit(actor,action,place_id,created) VALUES(?,?,?,?)',(user['id'],action,place_id,time.time()))

