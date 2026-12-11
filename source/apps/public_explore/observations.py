"""Source-backed search areas and location-linked community observations."""
import json
import math
from pathlib import Path
import secrets
import time
from urllib.parse import quote, unquote

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from store import ACCESS, coordinate, text, url

SITE_KINDS = {'Cave', 'Tunnel', 'Mine', 'Lava tube', 'Catacomb', 'Storm drain', 'Heritage site', 'Other'}
SOURCE_KINDS = {'government', 'academic', 'organization', 'forum', 'other'}
OBSERVATION_KINDS = {'unverified', 'visited', 'not_found'}
ORIENTATIONS = {'unknown', 'vertical', 'horizontal', 'mixed'}
MIN_PUBLIC_RADIUS = 250
PHOTO_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_sites(
    id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    document TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'private',
    created REAL NOT NULL, reviewed_by TEXT REFERENCES users(id), version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS evidence_sites_owner ON evidence_sites(owner);
CREATE TABLE IF NOT EXISTS evidence_observations(
    id TEXT PRIMARY KEY, site_id TEXT NOT NULL REFERENCES evidence_sites(id) ON DELETE CASCADE,
    owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, document TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'private', created REAL NOT NULL, files_requested INTEGER NOT NULL DEFAULT 0,
    reviewed_by TEXT REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS evidence_observations_site ON evidence_observations(site_id);
CREATE TABLE IF NOT EXISTS evidence_files(
    id TEXT PRIMARY KEY, observation_id TEXT NOT NULL REFERENCES evidence_observations(id) ON DELETE CASCADE,
    owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL,
    size INTEGER NOT NULL, shared INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS evidence_files_observation ON evidence_files(observation_id);
"""


def enum(value, allowed, label):
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f'Invalid {label}')
    return value


def boolean(value, label):
    if type(value) is not bool:
        raise ValueError(f'{label} must be true or false')
    return value


def location(data, minimum_radius=0):
    radius = data.get('radius_m')
    if type(radius) not in (int, float) or not minimum_radius <= radius <= 50000:
        raise ValueError(f'Enter a radius between {minimum_radius} and 50,000 metres')
    return {'lat': coordinate(data.get('lat'), 90), 'lon': coordinate(data.get('lon'), 180), 'radius_m': radius}


def distance_m(first, second):
    lat1, lat2 = (math.radians(p['lat']) for p in (first, second))
    longitude = math.radians(second['lon'] - first['lon'])
    a = math.sin((lat2 - lat1) / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(longitude / 2)**2
    return 12_742_000 * math.asin(math.sqrt(min(1, max(0, a))))


def parse_site(data):
    sources = data.get('sources', [])
    if not isinstance(sources, list) or len(sources) > 8:
        raise ValueError('Add up to eight sources')
    parsed = []
    for item in sources:
        if not isinstance(item, dict) or not (link := url(item.get('url', ''))):
            raise ValueError('Supply an HTTP or HTTPS source link')
        parsed.append({
            'title': text(item.get('title'), 140, True), 'url': link,
            'kind': enum(item.get('kind', 'other'), SOURCE_KINDS, 'source type'),
            'source_id': text(item.get('source_id', ''), 100),
            'locator': text(item.get('locator', ''), 240),
            'excerpt': text(item.get('excerpt', ''), 800),
        })
    return {
        **location(data, minimum_radius=1), 'name': text(data.get('name'), 140, True),
        'kind': enum(data.get('kind'), SITE_KINDS, 'site type'),
        'access': enum(data.get('access', 'Unknown'), ACCESS, 'access'),
        'uncertainty_method': text(data.get('uncertainty_method'), 800, True),
        'summary': text(data.get('summary', ''), 1800),
        'sensitive': boolean(data.get('sensitive', False), 'Sensitive flag'),
        'sources': parsed,
    }


def parse_observation(data):
    kind = enum(data.get('kind', 'unverified'), OBSERVATION_KINDS, 'observation type')
    return {
        **location(data, minimum_radius=1 if kind == 'unverified' else 0),
        'kind': kind, 'orientation': enum(data.get('orientation', 'unknown'), ORIENTATIONS, 'orientation'),
        'rope_notes': text(data.get('rope_notes', ''), 1000),
        'trip_notes': text(data.get('trip_notes', ''), 3000),
    }


def public_photo_path(store, file_id):
    return store.files / f'{file_id}-public.jpg'


def sanitized_photo(store, file_id):
    """Create a fresh JPEG from pixels only. The private original stays intact."""
    try:
        with Image.open(store.files / file_id, formats=['JPEG', 'PNG', 'WEBP']) as image:
            if image.width * image.height > 16_000_000:
                raise ValueError('Use photos of up to 16 megapixels for publication')
            rendered = ImageOps.exif_transpose(image).convert('RGB')
            rendered.thumbnail((2048, 2048))
            rendered.info.clear()
            destination = public_photo_path(store, file_id)
            try:
                with destination.open('xb') as output:
                    rendered.save(output, format='JPEG', quality=87)
            except FileExistsError:
                # An earlier interrupted attempt may have left an unpublished derivative.
                # The source is immutable, so regenerate the same public path.
                with destination.open('wb') as output:
                    rendered.save(output, format='JPEG', quality=87)
            return destination
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as error:
        public_photo_path(store, file_id).unlink(missing_ok=True)
        raise ValueError('An attachment could not be decoded as a public photo') from error


def public_photo_name(file_id):
    return f'terra-photo-{file_id[:8]}.jpg'


def register_observations(app, store, user, body, rate, max_file, user_quota, file_types):
    with store.connect() as db:
        db.executescript(SCHEMA)
        if 'version' not in {column['name'] for column in db.execute('PRAGMA table_info(evidence_sites)')}:
            db.execute('ALTER TABLE evidence_sites ADD COLUMN version INTEGER NOT NULL DEFAULT 1')

    def own(row, actor):
        return bool(actor and row['owner'] == actor['id'])

    def moderator(actor):
        return bool(actor and actor['role'] == 'admin')

    def visible(row, actor):
        return bool(row and (row['status'] == 'public' or own(row, actor)
                             or (row['status'] == 'pending' and moderator(actor))))

    def site_row(db, identifier, actor):
        row = db.execute('SELECT * FROM evidence_sites WHERE id=?', (identifier,)).fetchone()
        if not visible(row, actor):
            raise HTTPException(404, 'Search area not found')
        return row

    def observation_row(db, identifier, observation_id, actor):
        parent = site_row(db, identifier, actor)
        row = db.execute('SELECT * FROM evidence_observations WHERE site_id=? AND id=?',
                         (identifier, observation_id)).fetchone()
        if not visible(row, actor):
            raise HTTPException(404, 'Observation not found')
        return parent, row

    def site_document(row, actor):
        doc = json.loads(row['document'])
        doc.setdefault('access', 'Unknown')
        if not own(row, actor) and not (row['status'] == 'pending' and moderator(actor)):
            for source in doc['sources']:
                source['excerpt'] = ''
        return {**doc, 'id': row['id'], 'status': row['status'], 'owner': own(row, actor), 'version': row['version']}

    def observation_document(db, row, actor):
        doc = json.loads(row['document'])
        can_inspect = own(row, actor) or (row['status'] == 'pending' and moderator(actor))
        if not can_inspect:
            approximate = {key: round(doc[key], 2) for key in ('lat', 'lon')}
            radius = max(1000, math.ceil(doc['radius_m'] + distance_m(doc, approximate)))
            doc.update(approximate, radius_m=radius)
        file_rows = db.execute('SELECT id,name,shared FROM evidence_files WHERE observation_id=? ORDER BY rowid',
                               (row['id'],)).fetchall()
        files = [{'id': f['id'], 'name': f['name'] if can_inspect else public_photo_name(f['id']), 'shared': bool(f['shared'])}
                 for f in file_rows if f['shared'] or can_inspect]
        return {**doc, 'id': row['id'], 'status': row['status'], 'owner': own(row, actor),
                'approximate': not can_inspect, 'files_requested': bool(row['files_requested']) if can_inspect else False,
                'files': files}

    def require_owner(row, actor):
        if not own(row, actor):
            raise HTTPException(403, 'Only the owner can change this record')

    @app.post('/api/evidence-circle')
    async def evidence_circle(request: Request):
        actor = user(request, True)
        rate.check(('evidence-circle', actor['id']), 45, 3600)
        params = await body(request)
        title = text(params.get('source_title', ''), 140, True)
        source_link = url(params.get('source_url', ''))
        if not source_link:
            raise ValueError('Add the original source link before estimating a circle')
        kind = params.get('kind')
        if kind == 'map':
            from cavemap.leads.uncertainty_circle import circle
            result = await run_in_threadpool(circle, params)
        elif kind == 'distance':
            from cavemap.leads.distance_clues import distance_circle
            result = distance_circle(params)
        else:
            raise ValueError('Choose a map or a distance clue')
        return {**result, 'source_url': source_link, 'source_title': title}

    @app.get('/api/evidence-sites')
    def list_sites(request: Request, offset: int = 0, compact: bool = False):
        actor = user(request)
        if not 0 <= offset <= 100000:
            raise ValueError('Invalid search offset')
        limit = 1000 if compact else 200
        with store.connect() as db:
            rows = db.execute(
                "SELECT * FROM evidence_sites WHERE status='public' OR owner=? OR (? AND status='pending') "
                "ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'private' THEN 1 ELSE 2 END,created DESC,id LIMIT ? OFFSET ?",
                (actor['id'] if actor else None, moderator(actor), limit + 1, offset),
            ).fetchall()
        documents = [site_document(row, actor) for row in rows[:limit]]
        if compact:
            # Source documents and location methods are fetched on opening a
            # detail. The map only needs these fields, even for large batches.
            fields = ('id', 'name', 'kind', 'access', 'lat', 'lon', 'radius_m', 'summary', 'status', 'owner')
            documents = [{key: document[key] for key in fields if key in document} for document in documents]
        return {'sites': documents, 'next_offset': offset + limit if len(rows) > limit else None}

    @app.post('/api/evidence-sites')
    async def create_site(request: Request):
        actor = user(request, True)
        rate.check(('evidence-site-create', actor['id']), 25, 3600)
        document = parse_site(await body(request))
        identifier = secrets.token_hex(12)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM evidence_sites WHERE owner=?', (actor['id'],)).fetchone()[0] >= 300:
                raise HTTPException(409, 'This account has reached 300 search areas')
            db.execute('INSERT INTO evidence_sites(id,owner,document,created) VALUES(?,?,?,?)',
                       (identifier, actor['id'], json.dumps(document), time.time()))
            row = site_row(db, identifier, actor)
        return {'site': site_document(row, actor)}

    @app.get('/api/evidence-sites/{site_id}')
    def get_site(site_id: str, request: Request):
        actor = user(request)
        with store.connect() as db:
            row = site_row(db, site_id, actor)
            candidates = db.execute(
                "SELECT * FROM evidence_observations WHERE site_id=? "
                "AND (status='public' OR owner=? OR (? AND status='pending')) ORDER BY created,id",
                (site_id, actor['id'] if actor else None, moderator(actor)),
            ).fetchall()
            return {'site': site_document(row, actor),
                    'observations': [observation_document(db, observation, actor) for observation in candidates]}

    @app.put('/api/evidence-sites/{site_id}')
    async def edit_site(site_id: str, request: Request):
        actor = user(request, True)
        payload = await body(request)
        version = payload.get('version')
        if type(version) is not int or not 0 < version < 2**62:
            raise ValueError('Reload the area before editing')
        document = parse_site(payload)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = site_row(db, site_id, actor)
            require_owner(row, actor)
            if row['version'] != version:
                raise HTTPException(409, 'This area changed. Reload it before saving your edits.')
            if row['status'] != 'private':
                raise HTTPException(409, 'Make this area private before editing. Its public observations will also be withdrawn.')
            previous = json.loads(row['document'])
            bounds_changed = any(document[key] != previous[key] for key in ('lat', 'lon', 'radius_m'))
            if bounds_changed and db.execute('SELECT 1 FROM evidence_observations WHERE site_id=? AND owner!=? LIMIT 1',
                                             (site_id, actor['id'])).fetchone():
                # A geometry-dependent response must not reveal another person's
                # hidden observation location through repeated boundary guesses.
                raise HTTPException(409, 'This area has other contributors. Keep its centre and radius; create a separate area for different bounds.')
            observations = db.execute('SELECT document FROM evidence_observations WHERE site_id=? AND owner=?',
                                      (site_id, actor['id'])).fetchall()
            for observation in observations:
                existing = json.loads(observation['document'])
                if distance_m(document, existing) > document['radius_m'] + existing['radius_m']:
                    raise HTTPException(409, 'Keep the area overlapping its existing observations. Their locations and files are preserved.')
            db.execute('UPDATE evidence_sites SET document=?,version=version+1,reviewed_by=NULL WHERE id=?',
                       (json.dumps(document), site_id))
            return {'site': site_document(site_row(db, site_id, actor), actor)}

    def delete_private_files(files):
        for file in files:
            for path in (store.files / file['id'], public_photo_path(store, file['id'])):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    # Removed metadata makes a remaining copy inaccessible.
                    pass

    @app.delete('/api/evidence-sites/{site_id}')
    def delete_site(site_id: str, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = site_row(db, site_id, actor)
            require_owner(row, actor)
            if row['status'] != 'private':
                raise HTTPException(409, 'Withdraw this search area before deleting it')
            if db.execute('SELECT 1 FROM evidence_observations WHERE site_id=? AND owner!=? LIMIT 1',
                          (site_id, actor['id'])).fetchone():
                raise HTTPException(409, 'Keep this private area to preserve other contributors’ observations')
            files = db.execute('SELECT f.id FROM evidence_files f JOIN evidence_observations o '
                               'ON o.id=f.observation_id WHERE o.site_id=?', (site_id,)).fetchall()
            db.execute('DELETE FROM evidence_sites WHERE id=?', (site_id,))
        delete_private_files(files)
        return {'ok': True}

    @app.delete('/api/evidence-sites/{site_id}/observations/{observation_id}')
    def delete_observation(site_id: str, observation_id: str, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            _, row = observation_row(db, site_id, observation_id, actor)
            require_owner(row, actor)
            if row['status'] != 'private':
                raise HTTPException(409, 'Withdraw this observation before deleting it')
            files = db.execute('SELECT id FROM evidence_files WHERE observation_id=?', (observation_id,)).fetchall()
            db.execute('DELETE FROM evidence_observations WHERE id=?', (observation_id,))
        delete_private_files(files)
        return {'ok': True}

    @app.post('/api/evidence-sites/{site_id}/submit')
    def submit_site(site_id: str, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = site_row(db, site_id, actor)
            require_owner(row, actor)
            doc = json.loads(row['document'])
            if row['status'] != 'private':
                raise HTTPException(409, 'This search area is already submitted or public')
            if doc['sensitive'] or not doc['sources'] or doc['radius_m'] < MIN_PUBLIC_RADIUS:
                raise HTTPException(422, f'Public search areas need a shareable source, a radius of at least {MIN_PUBLIC_RADIUS} m and no sensitive location')
            db.execute("UPDATE evidence_sites SET status='pending',version=version+1 WHERE id=?", (site_id,))
            return {'site': site_document(site_row(db, site_id, actor), actor)}

    @app.get('/api/evidence-sites/{site_id}/sources/{index}/snapshot')
    def source_snapshot(site_id: str, index: int, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            row = site_row(db, site_id, actor)
            sources = site_document(row, actor)['sources']
        if not 0 <= index < len(sources) or not sources[index]['excerpt']:
            raise HTTPException(404, 'Saved extract not found')
        source = sources[index]
        lines = [source['title'], source['url'], source['locator'], source['source_id'], '', source['excerpt']]
        return PlainTextResponse('\n'.join(lines), headers={'Content-Disposition': 'attachment; filename="terra-source-extract.txt"'})

    @app.post('/api/evidence-sites/{site_id}/observations')
    async def create_observation(site_id: str, request: Request):
        actor = user(request, True)
        rate.check(('evidence-observation-create', actor['id']), 50, 3600)
        document = parse_observation(await body(request))
        observation_id = secrets.token_hex(12)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            parent = site_row(db, site_id, actor)
            if parent['status'] != 'public' and not own(parent, actor):
                raise HTTPException(403, 'Only the owner can add to a private search area')
            center = json.loads(parent['document'])
            if distance_m(center, document) > center['radius_m'] + document['radius_m']:
                raise ValueError('The observation must overlap the selected search area')
            if db.execute('SELECT COUNT(*) FROM evidence_observations WHERE site_id=?', (site_id,)).fetchone()[0] >= 250:
                raise HTTPException(409, 'This area has reached 250 observations')
            db.execute('INSERT INTO evidence_observations(id,site_id,owner,document,created) VALUES(?,?,?,?,?)',
                       (observation_id, site_id, actor['id'], json.dumps(document), time.time()))
            _, row = observation_row(db, site_id, observation_id, actor)
            return {'observation': observation_document(db, row, actor)}

    @app.post('/api/evidence-sites/{site_id}/observations/{observation_id}/submit')
    async def submit_observation(site_id: str, observation_id: str, request: Request):
        actor = user(request, True)
        payload = await body(request)
        include_files = boolean(payload.get('include_files', False), 'Publish attachments')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            parent, row = observation_row(db, site_id, observation_id, actor)
            require_owner(row, actor)
            if parent['status'] != 'public' or row['status'] != 'private':
                raise HTTPException(409, 'Submit private observations on an approved public search area')
            db.execute("UPDATE evidence_observations SET status='pending',files_requested=? WHERE id=?",
                       (include_files, observation_id))
            _, updated = observation_row(db, site_id, observation_id, actor)
            return {'observation': observation_document(db, updated, actor)}

    async def review(request, table, site_id, observation_id=None):
        actor = user(request, True)
        if not moderator(actor):
            raise HTTPException(403, 'Reviewer access required')
        payload = await body(request)
        decision = enum(payload.get('decision'), {'approve', 'return'}, 'review decision')
        include_files = boolean(payload.get('include_files', False), 'Publish attachments')
        if decision == 'approve' and payload.get('confirmed') is not True:
            raise ValueError('Confirm source rights, sensitivity and precision before publishing')
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if observation_id:
                parent, row = observation_row(db, site_id, observation_id, actor)
                if parent['status'] != 'public':
                    raise HTTPException(409, 'Publish the search area first')
            else:
                row = site_row(db, site_id, actor)
            if row['status'] != 'pending':
                raise HTTPException(409, 'This record has no open review')
            if own(row, actor):
                raise HTTPException(403, 'A different reviewer must approve or return this record')
            new_status = 'public' if decision == 'approve' else 'private'
            if observation_id and new_status == 'public' and include_files:
                if not row['files_requested']:
                    raise HTTPException(422, 'The owner did not request publication of attachments')
                files = db.execute('SELECT id,name FROM evidence_files WHERE observation_id=?', (row['id'],)).fetchall()
                image_ids = [file['id'] for file in files if Path(file['name']).suffix.lower() in PHOTO_SUFFIXES]
                copies = []
                try:
                    for file_id in image_ids:
                        copies.append(sanitized_photo(store, file_id))
                    db.executemany('UPDATE evidence_files SET shared=1 WHERE id=?', [(file_id,) for file_id in image_ids])
                except BaseException:
                    for copy in copies:
                        copy.unlink(missing_ok=True)
                    raise
            version_update = ',version=version+1' if table == 'evidence_sites' else ''
            db.execute(f'UPDATE {table} SET status=?,reviewed_by=?{version_update} WHERE id=?',
                       (new_status, actor['id'], row['id']))
        return {'status': new_status}

    @app.post('/api/evidence-sites/{site_id}/moderate')
    async def moderate_site(site_id: str, request: Request):
        return await review(request, 'evidence_sites', site_id)

    @app.post('/api/evidence-sites/{site_id}/observations/{observation_id}/moderate')
    async def moderate_observation(site_id: str, observation_id: str, request: Request):
        return await review(request, 'evidence_observations', site_id, observation_id)

    def withdraw(db, row, actor):
        if not own(row, actor) and not (row['status'] in {'pending', 'public'} and moderator(actor)):
            raise HTTPException(403, 'Only the owner or a reviewer can withdraw this record')
        if row['status'] not in {'pending', 'public'}:
            raise HTTPException(409, 'This record is already private')

    def clear_public_photos(db, observation_ids):
        for observation_id in observation_ids:
            files = db.execute('SELECT id FROM evidence_files WHERE observation_id=? AND shared=1',
                               (observation_id,)).fetchall()
            db.execute('UPDATE evidence_files SET shared=0 WHERE observation_id=?', (observation_id,))
            for file in files:
                try:
                    public_photo_path(store, file['id']).unlink(missing_ok=True)
                except OSError:
                    # The database access check hides the copy even if a reader
                    # still has the file open. A later approval regenerates it.
                    pass

    @app.post('/api/evidence-sites/{site_id}/withdraw')
    def withdraw_site(site_id: str, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = site_row(db, site_id, actor)
            withdraw(db, row, actor)
            observations = db.execute('SELECT id FROM evidence_observations WHERE site_id=?', (site_id,)).fetchall()
            clear_public_photos(db, [item['id'] for item in observations])
            db.execute("UPDATE evidence_observations SET status='private',files_requested=0 WHERE site_id=?", (site_id,))
            db.execute("UPDATE evidence_sites SET status='private',version=version+1 WHERE id=?", (site_id,))
        return {'status': 'private'}

    @app.post('/api/evidence-sites/{site_id}/observations/{observation_id}/withdraw')
    def withdraw_observation(site_id: str, observation_id: str, request: Request):
        actor = user(request, True)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            _, row = observation_row(db, site_id, observation_id, actor)
            withdraw(db, row, actor)
            clear_public_photos(db, [observation_id])
            db.execute("UPDATE evidence_observations SET status='private',files_requested=0 WHERE id=?", (observation_id,))
        return {'status': 'private'}

    @app.get('/api/evidence-observations/mine')
    def my_observations(request: Request):
        actor = user(request, True)
        with store.connect() as db:
            rows = db.execute('SELECT * FROM evidence_observations WHERE owner=? ORDER BY created DESC,id',
                              (actor['id'],)).fetchall()
            return {'observations': [{'site_id': row['site_id'], **observation_document(db, row, actor)} for row in rows]}

    @app.post('/api/evidence-sites/{site_id}/observations/{observation_id}/files')
    async def upload(site_id: str, observation_id: str, request: Request):
        actor = user(request, True)
        name = text(unquote(request.headers.get('x-file-name', '')), 140, True)
        if Path(name).suffix.lower() not in file_types or '/' in name or '\\' in name or any(ord(c) < 32 for c in name):
            raise ValueError('Choose a supported photo or document filename')
        with store.connect() as db:
            _, row = observation_row(db, site_id, observation_id, actor)
            require_owner(row, actor)
            if row['status'] != 'private':
                raise HTTPException(409, 'Add files before submitting an observation for review')
        file_id = secrets.token_hex(16)
        path = store.files / file_id
        size = 0
        try:
            with path.open('xb') as stream:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > max_file:
                        raise HTTPException(413, 'Maximum file size is 20 MB')
                    stream.write(chunk)
            if not size:
                raise ValueError('Empty file')
            with store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                _, row = observation_row(db, site_id, observation_id, actor)
                if row['status'] != 'private':
                    raise HTTPException(409, 'The observation was submitted while uploading')
                used = store.attachment_bytes(db, actor['id'])
                if used + size > user_quota:
                    raise HTTPException(413, 'Account file limit is 100 MB')
                if db.execute('SELECT COUNT(*) FROM evidence_files WHERE observation_id=?',
                              (observation_id,)).fetchone()[0] >= 12:
                    raise HTTPException(409, 'An observation can have up to twelve files')
                db.execute('INSERT INTO evidence_files(id,observation_id,owner,name,size) VALUES(?,?,?,?,?)',
                           (file_id, observation_id, actor['id'], name, size))
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return {'id': file_id, 'name': name}

    @app.get('/api/evidence-files/{file_id}')
    def download(file_id: str, request: Request):
        actor = user(request)
        with store.connect() as db:
            file = db.execute(
                'SELECT f.*,o.site_id,o.status FROM evidence_files f '
                'JOIN evidence_observations o ON o.id=f.observation_id WHERE f.id=?', (file_id,),
            ).fetchone()
            if file is None or not (own(file, actor) or (file['status'] == 'pending' and moderator(actor))
                                    or (file['status'] == 'public' and file['shared'])):
                raise HTTPException(404, 'File not found')
            inspect_original = own(file, actor) or (file['status'] == 'pending' and moderator(actor))
            if not own(file, actor):
                site_row(db, file['site_id'], actor)
        path = store.files / file_id if inspect_original else public_photo_path(store, file_id)
        name = file['name'] if inspect_original else public_photo_name(file_id)
        if not path.is_file():
            raise HTTPException(404, 'File not found')
        return FileResponse(path, media_type='application/octet-stream',
                            headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name)})
