"""Private review of small, precomputed airborne point-evidence batches."""
import hashlib
import json
import math
import re
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

from cavemap.leads.exchange import candidates_to_gpx
from store import coordinate, text

MAX_BATCHES = 20
MAX_SITES = 80
MAX_POINTS = 240
LETTERS = {None, 'A', 'B', 'C', 'S', '?'}
REVIEWS = {'new', 'keep', 'reject', 'defer'}
OUTCOMES = {'unknown', 'cave_confirmed', 'no_cave_observed', 'inconclusive'}
STAGES = {'raw', 'dem_raw', 'c_scan', 'clump', 'reference'}
UNITS = {'m', 'ft', 'us_survey_ft'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_evidence_batches(
    id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    digest TEXT NOT NULL, source TEXT NOT NULL, created REAL NOT NULL, UNIQUE(owner,digest)
);
CREATE TABLE IF NOT EXISTS raw_evidence_sites(
    batch_id TEXT NOT NULL REFERENCES raw_evidence_batches(id) ON DELETE CASCADE,
    site_id TEXT NOT NULL, rank INTEGER NOT NULL, evidence TEXT NOT NULL,
    review TEXT NOT NULL DEFAULT 'new', outcome TEXT NOT NULL DEFAULT 'unknown',
    note TEXT NOT NULL DEFAULT '', priority INTEGER, version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(batch_id,site_id)
);
"""


def choice(value, allowed, label):
    if (value is not None and not isinstance(value, str)) or value not in allowed:
        raise ValueError(f'Invalid {label}')
    return value


def identifier(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value):
        raise ValueError(f'{label} must start with a letter or digit and use at most 80 letters, digits, dots, dashes or underscores')
    return value


def number(value, label, limit):
    if type(value) not in (int, float) or abs(value) > limit or not math.isfinite(value):
        raise ValueError(f'Invalid {label}')
    return float(value)


def positive_int(value, label, limit):
    if type(value) is not int or not 1 <= value <= limit:
        raise ValueError(f'Invalid {label}')
    return value


def record(value, allowed, label):
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError(f'Invalid fields in {label}')
    return value


def parse_batch(payload):
    record(payload, {'schema_version', 'source', 'sites'}, 'batch')
    if type(payload.get('schema_version')) is not int or payload['schema_version'] != 1:
        raise ValueError('Use Terra raw evidence schema version 1')
    source = record(payload.get('source'), {
        'dataset', 'run_id', 'processor', 'kind', 'source_crs', 'horizontal_unit', 'vertical_unit',
        'vertical_datum', 'reference_surface', 'tile_ids', 'acquired_on',
    }, 'source')
    crs = source.get('source_crs')
    if not isinstance(crs, str) or not re.fullmatch(r'EPSG:[1-9][0-9]{2,6}', crs):
        raise ValueError('Supply an EPSG code for the original source CRS')
    tiles = source.get('tile_ids', [])
    if not isinstance(tiles, list) or len(tiles) > 80:
        raise ValueError('Supply at most 80 source tile IDs')
    origin = {
        'dataset': text(source.get('dataset'), 120, True),
        'run_id': identifier(source.get('run_id'), 'Run ID'),
        'processor': text(source.get('processor'), 120, True),
        'kind': choice(source.get('kind'), {'precomputed', 'synthetic'}, 'source kind'),
        'source_crs': crs,
        'horizontal_unit': choice(source.get('horizontal_unit'), UNITS, 'horizontal unit'),
        'vertical_unit': choice(source.get('vertical_unit'), UNITS, 'vertical unit'),
        'vertical_datum': text(source.get('vertical_datum'), 120, True),
        'reference_surface': text(source.get('reference_surface'), 160, True),
        'tile_ids': list(dict.fromkeys(text(tile, 120, True) for tile in tiles)),
        'acquired_on': text(source.get('acquired_on', ''), 40),
    }
    sites = payload.get('sites')
    if not isinstance(sites, list) or not 1 <= len(sites) <= MAX_SITES:
        raise ValueError(f'Import 1–{MAX_SITES} sites per batch')
    cleaned = [parse_site(site) for site in sites]
    if len({site['id'] for site in cleaned}) != len(cleaned):
        raise ValueError('Site IDs must be unique within a batch')
    return origin, cleaned


def parse_site(site):
    record(site, {'id', 'lat', 'lon', 'source_x', 'source_y', 'stage', 'letter', 'source_label',
                  'points', 'warnings', 'score', 'score_meaning'}, 'site')
    ident = identifier(site.get('id'), 'Site ID')
    stage = choice(site.get('stage'), STAGES, f'stage for {ident}')
    letter = choice(site.get('letter'), LETTERS, f'evidence category for {ident}')
    warnings = site.get('warnings', [])
    if not isinstance(warnings, list) or len(warnings) > 12:
        raise ValueError(f'Site {ident} can have at most 12 warnings')
    warnings = [text(warning, 180, True) for warning in warnings]
    points = site.get('points', [])
    if not isinstance(points, list) or len(points) > MAX_POINTS:
        raise ValueError(f'Site {ident} can have at most {MAX_POINTS} point samples')
    if not points and stage != 'reference':
        raise ValueError(f'Site {ident} needs at least one evidence point')
    points = [parse_point(point) for point in points]
    if len({(p['east'], p['north'], p['dz']) for p in points}) != len(points):
        warnings.append('Coincident samples are shown, but count only once toward support.')
    if any(p['classification'] == 7 for p in points):
        warnings.append('Contains class 7 returns (low noise). Inspect the original data before interpreting them.')
    if letter == 'B':
        warnings.append('Single deep return. Noise remains plausible.')
    if letter == 'S':
        warnings.append('Creek feature. Excluded from the field list.')
    if letter == '?':
        warnings.append('Uncertain evidence. Excluded from the field list.')
    if points and not any(p['role'] == 'ground' for p in points):
        warnings.append('No ground-context samples in this crop.')
    if ('source_x' in site) != ('source_y' in site):
        raise ValueError(f'Site {ident} needs both original coordinates or neither')
    score = site.get('score')
    score_meaning = text(site.get('score_meaning', ''), 160, score is not None)
    if score is not None:
        score = number(score, 'source score', 1e9)
    return {
        'id': ident,
        'lat': coordinate(site.get('lat'), 90),
        'lon': coordinate(site.get('lon'), 180),
        'source_x': number(site['source_x'], 'source x', 1e9) if 'source_x' in site else None,
        'source_y': number(site['source_y'], 'source y', 1e9) if 'source_y' in site else None,
        'stage': stage,
        'letter': letter,
        'source_label': text(site.get('source_label', ''), 300),
        'score': score,
        'score_meaning': score_meaning,
        'points': points,
        'warnings': warnings,
    }


def parse_point(point):
    record(point, {'east', 'north', 'dz', 'classification', 'role', 'pulse_id', 'source_id',
                   'acquisition_id'}, 'point')
    classification = point.get('classification')
    if classification is not None and (type(classification) is not int or not 0 <= classification <= 255):
        raise ValueError('Point classification must be an integer from 0–255')
    role = choice(point.get('role'), {'ground', 'low', 'other'}, 'point role')
    dz = number(point.get('dz'), 'reference-relative vertical offset', 2000)
    if role == 'low' and dz >= 0:
        raise ValueError('Low samples must have a negative reference-relative vertical offset')
    return {
        'east': number(point.get('east'), 'east offset', 1000),
        'north': number(point.get('north'), 'north offset', 1000),
        'dz': dz,
        'classification': classification,
        'role': role,
        'pulse_id': text(point.get('pulse_id', ''), 100),
        'source_id': text(point.get('source_id', ''), 100),
        'acquisition_id': text(point.get('acquisition_id', ''), 100),
    }


def support(points):
    low_by_position = {}
    for point in points:
        if point['role'] == 'low' and point['dz'] < 0:
            offsets = (point['east'], point['north'], point['dz'])
            low_by_position.setdefault(offsets, point)
    low = list(low_by_position.values())
    return {
        'returns': len(low),
        'depth': max((-point['dz'] for point in low), default=None),
        'pulses': len({point['pulse_id'] for point in low if point['pulse_id']}) or None,
        'sources': len({point['source_id'] for point in low if point['source_id']}) or None,
        'acquisitions': len({point['acquisition_id'] for point in low if point['acquisition_id']}) or None,
    }


def site_json(row, include_points=False):
    site = json.loads(row['evidence'])
    site['support'] = support(site['points'])
    if not include_points:
        del site['points']
    site.update({key: row[key] for key in ('rank', 'review', 'outcome', 'note', 'priority', 'version')})
    return site


def register_raw_evidence(app, store, user, body, rate):
    with store.connect() as db:
        db.executescript(SCHEMA)

    def own(db, batch_id, request):
        current = user(request, True)
        row = db.execute('SELECT * FROM raw_evidence_batches WHERE id=? AND owner=?',
                         (batch_id, current['id'])).fetchone()
        if row is None:
            raise HTTPException(404, 'Evidence batch not found')
        return row

    def batch_json(row):
        return {'id': row['id'], 'source': json.loads(row['source']), 'created': row['created']}

    @app.get('/api/raw-evidence/batches')
    def list_batches(request: Request):
        current = user(request, True)
        with store.connect() as db:
            rows = db.execute('SELECT * FROM raw_evidence_batches WHERE owner=? ORDER BY created DESC',
                              (current['id'],)).fetchall()
        return {'batches': [batch_json(row) for row in rows]}

    @app.post('/api/raw-evidence/batches')
    async def import_batch(request: Request):
        current = user(request, True)
        rate.check(('raw-evidence-import', current['id']), 20, 3600)
        payload = await body(request)
        source, sites = parse_batch(payload)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT * FROM raw_evidence_batches WHERE owner=? AND digest=?',
                                  (current['id'], digest)).fetchone()
            if previous is not None:
                return {'batch': batch_json(previous), 'reused': True}
            count = db.execute('SELECT COUNT(*) FROM raw_evidence_batches WHERE owner=?',
                               (current['id'],)).fetchone()[0]
            if count >= MAX_BATCHES:
                raise HTTPException(409, f'Remove an old batch before importing more than {MAX_BATCHES}')
            batch_id = secrets.token_hex(12)
            db.execute('INSERT INTO raw_evidence_batches VALUES(?,?,?,?,?)',
                       (batch_id, current['id'], digest, json.dumps(source), time.time()))
            db.executemany('INSERT INTO raw_evidence_sites(batch_id,site_id,rank,evidence) VALUES(?,?,?,?)',
                           [(batch_id, site['id'], rank, json.dumps(site)) for rank, site in enumerate(sites, 1)])
            return {'batch': batch_json(own(db, batch_id, request)), 'reused': False}

    @app.get('/api/raw-evidence/batches/{batch_id}')
    def get_batch(batch_id: str, request: Request):
        with store.connect() as db:
            batch = own(db, batch_id, request)
            rows = db.execute('SELECT * FROM raw_evidence_sites WHERE batch_id=? ORDER BY rank', (batch_id,)).fetchall()
        return {'batch': batch_json(batch), 'sites': [site_json(row) for row in rows]}

    @app.get('/api/raw-evidence/batches/{batch_id}/sites/{site_id}')
    def get_site(batch_id: str, site_id: str, request: Request):
        with store.connect() as db:
            own(db, batch_id, request)
            row = db.execute('SELECT * FROM raw_evidence_sites WHERE batch_id=? AND site_id=?',
                             (batch_id, site_id)).fetchone()
        if row is None:
            raise HTTPException(404, 'Evidence site not found')
        return site_json(row, include_points=True)

    @app.put('/api/raw-evidence/batches/{batch_id}/sites/{site_id}')
    async def review_site(batch_id: str, site_id: str, request: Request):
        user(request, True)
        payload = record(await body(request), {'review', 'outcome', 'note', 'priority', 'version'}, 'review')
        review = choice(payload.get('review'), REVIEWS, 'review')
        outcome = choice(payload.get('outcome'), OUTCOMES, 'field outcome')
        note = text(payload.get('note', ''), 1500)
        priority = payload.get('priority')
        if priority is not None:
            priority = positive_int(priority, 'priority', 5)
        version = positive_int(payload.get('version'), 'review version', 2**53 - 1)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            batch = own(db, batch_id, request)
            row = db.execute('SELECT * FROM raw_evidence_sites WHERE batch_id=? AND site_id=?',
                             (batch_id, site_id)).fetchone()
            if row is None:
                raise HTTPException(404, 'Evidence site not found')
            if row['version'] != version:
                raise HTTPException(409, 'Review changed in another tab. Reopen this site before saving.')
            if outcome != 'unknown' and json.loads(batch['source'])['kind'] == 'synthetic':
                raise ValueError('Synthetic sites cannot have a field outcome')
            if outcome != 'unknown' and not note:
                raise ValueError('Add field notes before recording an observed outcome')
            db.execute('UPDATE raw_evidence_sites SET review=?,outcome=?,note=?,priority=?,version=version+1 WHERE batch_id=? AND site_id=?',
                       (review, outcome, note, priority, batch_id, site_id))
            saved = db.execute('SELECT * FROM raw_evidence_sites WHERE batch_id=? AND site_id=?',
                               (batch_id, site_id)).fetchone()
        return site_json(saved, include_points=True)

    @app.delete('/api/raw-evidence/batches/{batch_id}')
    def remove_batch(batch_id: str, request: Request):
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            own(db, batch_id, request)
            db.execute('DELETE FROM raw_evidence_batches WHERE id=?', (batch_id,))
        return {'ok': True}

    @app.get('/api/raw-evidence/batches/{batch_id}/export.{extension}')
    def export_batch(batch_id: str, extension: str, request: Request):
        with store.connect() as db:
            batch = batch_json(own(db, batch_id, request))
            if batch['source']['kind'] == 'synthetic':
                raise HTTPException(409, 'Synthetic fixtures are kept out of field exports')
            rows = db.execute("SELECT * FROM raw_evidence_sites WHERE batch_id=? AND review='keep' "
                              'ORDER BY priority IS NULL,priority DESC,rank', (batch_id,)).fetchall()
        sites = [site_json(row) for row in rows]
        sites = [site for site in sites if site['stage'] != 'reference' and site['letter'] in {'A', 'B', 'C'}]
        if extension not in {'gpx', 'geojson'}:
            raise HTTPException(404, 'Unknown export format')
        headers = {'Content-Disposition': f'attachment; filename="terra-evidence-{batch_id[:8]}.{extension}"'}
        if extension == 'gpx':
            entries = [{'id': site['rank'], 'local_id': site['rank'], 'lat': site['lat'], 'lon': site['lon'],
                        'priority': site['priority'], 'status': site['review'],
                        'notes': f"Imported {site['letter']} evidence ({site['id']}). Field outcome: {site['outcome']}."}
                       for site in sites]
            return Response(candidates_to_gpx(entries, 'Private raw-return evidence', creator='Terra raw evidence',
                                              description='Precomputed experimental leads for field review. Field outcomes are user recorded.'),
                            media_type='application/gpx+xml', headers=headers)
        features = [{'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [site['lon'], site['lat']]},
                     'properties': {'site_id': site['id'], 'letter': site['letter'], 'priority': site['priority'],
                                    'stage': site['stage'], 'outcome': site['outcome'], 'run_id': batch['source']['run_id'],
                                    'origin': 'precomputed_import'}} for site in sites]
        return JSONResponse({'type': 'FeatureCollection', 'features': features},
                            media_type='application/geo+json', headers=headers)
