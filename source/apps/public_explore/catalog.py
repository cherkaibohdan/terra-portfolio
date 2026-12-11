"""Open-data catalog of underground places (caves, mines, tunnels, catacombs, bunkers).

The catalog lives in its own rebuildable SQLite file (<store>/catalog.sqlite3) so a
large import never touches the account database. Every row keeps provenance:
source, source record URL/ID, license, attribution and retrieval date. A catalog
row becomes a normal owner-less public place only when a signed-in user adopts it,
so the existing save/note/upload endpoints work on it.
"""
import hashlib
import json
import math
import re
import sqlite3
import time
import unicodedata
import urllib.parse
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request

from store import ACCESS, TYPES, place_document

MAX_ITEMS = 1500
FEATURED_LIMIT = 60
SEARCH_LIMIT = 50
GRID_ZOOMS = range(0, 10)         # precomputed cluster grids for zoom 0..9
CELLS_PER_TILE = 4                # cluster cell = 1/4 of a 256 px tile (64 px)
MAX_CELLS_ACROSS = 64
DEDUPE_M = 100.0
RULES = 'Being on this map does not mean entry is legal or safe. Check ownership, access rules and conditions before visiting.'

# Lower number wins when two sources describe the same place.
SOURCES = {
    'wikidata': {'title': 'Wikidata', 'priority': 0, 'license': 'CC0 1.0',
                 'license_url': 'https://creativecommons.org/publicdomain/zero/1.0/',
                 'attribution': 'Wikidata (CC0)', 'homepage': 'https://www.wikidata.org/'},
    'nps': {'title': 'U.S. National Park Service', 'priority': 1, 'license': 'Public domain (U.S. Government work)',
            'license_url': 'https://www.nps.gov/aboutus/disclaimer.htm',
            'attribution': 'U.S. National Park Service', 'homepage': 'https://www.nps.gov/'},
    'brgm': {'title': 'BRGM BD Cavités (Géorisques)', 'priority': 2, 'license': 'Licence Ouverte / Etalab 2.0',
             'license_url': 'https://www.etalab.gouv.fr/licence-ouverte-open-licence/',
             'attribution': 'BRGM – BD Cavités, Géorisques (Licence Ouverte 2.0)', 'homepage': 'https://www.georisques.gouv.fr/'},
    'osm': {'title': 'OpenStreetMap', 'priority': 3, 'license': 'ODbL 1.0',
            'license_url': 'https://www.openstreetmap.org/copyright',
            'attribution': '© OpenStreetMap contributors (ODbL)', 'homepage': 'https://www.openstreetmap.org/'},
    'mrds': {'title': 'USGS Mineral Resources Data System (MRDS)', 'priority': 4, 'license': 'Public domain (USGS)',
             'license_url': 'https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits',
             'attribution': 'U.S. Geological Survey, Mineral Resources Data System', 'homepage': 'https://mrdata.usgs.gov/mrds/'},
    'usmin': {'title': 'USGS USMIN prospect- and mine-related features', 'priority': 5, 'license': 'Public domain (USGS)',
              'license_url': 'https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits',
              'attribution': 'U.S. Geological Survey, USMIN Mineral Deposit Database (topographic map mine features)',
              'homepage': 'https://www.usgs.gov/centers/gggsc/science/usmin-mineral-deposit-database'},
    'nrcan': {'title': 'Natural Resources Canada – National Inventory of Orphaned and Abandoned Mines', 'priority': 6,
              'license': 'Open Government Licence – Canada', 'license_url': 'https://open.canada.ca/en/open-government-licence-canada',
              'attribution': 'Contains information licensed under the Open Government Licence – Canada (NRCan Orphaned and Abandoned Mines)',
              'homepage': 'https://natural-resources.canada.ca/'},
    'vic': {'title': 'Victoria (Australia) Historical Mining Activity – shafts', 'priority': 7, 'license': 'CC BY 4.0',
            'license_url': 'https://creativecommons.org/licenses/by/4.0/',
            'attribution': '© State of Victoria (Department of Energy, Environment and Climate Action), CC BY 4.0',
            'homepage': 'https://discover.data.vic.gov.au/'},
    'gsi': {'title': 'Geological Survey Ireland – Karst Landforms (caves)', 'priority': 8, 'license': 'CC BY 4.0',
            'license_url': 'https://creativecommons.org/licenses/by/4.0/',
            'attribution': 'Geological Survey Ireland, Karst Landforms database, CC BY 4.0', 'homepage': 'https://www.gsi.ie/'},
}

SCHEMA = '''
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS catalog(
  rid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '', type TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT '', lat REAL NOT NULL, lng REAL NOT NULL, country TEXT NOT NULL DEFAULT '',
  region TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '', access TEXT NOT NULL DEFAULT 'Unknown',
  source TEXT NOT NULL, source_url TEXT NOT NULL DEFAULT '', license TEXT NOT NULL, attribution TEXT NOT NULL,
  retrieved TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '{}', place_id TEXT, dup_of TEXT, run TEXT);
CREATE VIEW IF NOT EXISTS catalog_underground AS
SELECT * FROM catalog WHERE dup_of IS NULL AND (
  (type='Cave' AND kind NOT IN ('rock-cut architecture','rock shelter','half cave'))
  OR type IN ('Lava tube','Tunnel','Storm drain','Catacomb')
  OR kind IN ('sinkhole','doline','hypogeum','souterrain','deep bunker','air shaft','mine shaft','blind shaft',
              'show mine','surface and underground mine','civil underground works','military underground works')
  OR kind GLOB 'underground *' OR kind='adit' OR kind GLOB 'adit (*)'
  OR kind='mineshaft' OR kind GLOB 'mineshaft (*)'
);
CREATE INDEX IF NOT EXISTS catalog_source ON catalog(source, run);
CREATE VIRTUAL TABLE IF NOT EXISTS catalog_rtree USING rtree(rid, min_lng, max_lng, min_lat, max_lat);
CREATE VIRTUAL TABLE IF NOT EXISTS catalog_fts USING fts5(name, content='catalog', content_rowid='rid', tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS catalog_grid(zoom INTEGER NOT NULL, gx INTEGER NOT NULL, gy INTEGER NOT NULL, type TEXT NOT NULL,
  count INTEGER NOT NULL, lat_sum REAL NOT NULL, lng_sum REAL NOT NULL, PRIMARY KEY(zoom, gx, gy, type)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS catalog_featured(rid INTEGER PRIMARY KEY, score REAL NOT NULL, image TEXT NOT NULL DEFAULT '',
  wiki TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS catalog_featured_score ON catalog_featured(score);
CREATE TABLE IF NOT EXISTS catalog_sources(source TEXT PRIMARY KEY, retrieved TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0,
  by_type TEXT NOT NULL DEFAULT '{}', note TEXT NOT NULL DEFAULT '');
'''

COLUMNS = ('id', 'name', 'type', 'kind', 'lat', 'lng', 'country', 'region', 'description', 'access',
           'source', 'source_url', 'license', 'attribution', 'retrieved', 'extra')


def catalog_path(directory):
    return Path(directory) / 'catalog.sqlite3'


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db: yield db
    finally: db.close()


def init(path):
    with connect(path) as db:
        db.executescript(SCHEMA)
        # Upgrade derived counts in existing installs without reimporting the source data.
        if db.execute('PRAGMA user_version').fetchone()[0] == 0:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('PRAGMA user_version').fetchone()[0] == 0:
                build_map_counts(db)
                db.execute('PRAGMA user_version=1')


def clean_record(rec):
    """Validate a parsed record; returns a tuple for upsert or None if unusable."""
    try:
        lat, lng = float(rec['lat']), float(rec['lng'])
    except (KeyError, TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    if rec.get('type') not in TYPES: return None
    meta = SOURCES[rec['source']]
    def s(key, limit):
        v = rec.get(key) or ''
        v = ''.join(c for c in str(v) if c in '\n\t' or (ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF)).strip()
        return v[:limit]
    access = rec.get('access') or 'Unknown'
    if access not in ACCESS: access = 'Unknown'
    extra = {k: v for k, v in (rec.get('extra') or {}).items() if v not in (None, '', [], {})}
    return (s('id', 200), s('name', 160), rec['type'], s('kind', 80), round(lat, 7), round(lng, 7), s('country', 80),
            s('region', 120), s('description', 1000), access, rec['source'], s('source_url', 1000),
            rec.get('license') or meta['license'], rec.get('attribution') or meta['attribution'],
            s('retrieved', 40), json.dumps(extra, ensure_ascii=False, separators=(',', ':')))


def upsert(db, records, run):
    """Idempotent upsert keyed on the source record id; keeps place_id/dup_of."""
    rows = [r + (run,) for r in (clean_record(x) for x in records) if r and r[0]]
    db.executemany(f'''INSERT INTO catalog({",".join(COLUMNS)},run) VALUES({",".join("?" * (len(COLUMNS) + 1))})
        ON CONFLICT(id) DO UPDATE SET {",".join(f"{c}=excluded.{c}" for c in COLUMNS[1:])},run=excluded.run''', rows)
    return len(rows)


def prune(db, source, run):
    """Remove rows a full re-import no longer contains (adopted rows are kept)."""
    return db.execute('DELETE FROM catalog WHERE source=? AND (run IS NULL OR run!=?) AND place_id IS NULL', (source, run)).rowcount


_STOP = {'the', 'cave', 'caves', 'cavern', 'mine', 'mines', 'tunnel', 'grotte', 'grotta', 'cueva', 'gruta', 'höhle', 'hohle',
         'jaskinia', 'jeskyne', 'jama', 'pecina', 'of', 'de', 'la', 'le', 'du', 'des', 'del', 'di', 'y', 'and', 'et'}


def norm_name(name):
    s = unicodedata.normalize('NFKD', name or '').encode('ascii', 'ignore').decode().lower()
    words = [w for w in re.findall(r'[a-z0-9]+', s) if w not in _STOP]
    return ' '.join(words)


def similar(a, b):
    if not a or not b: return False
    return a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a))


def dedupe(db, log=print):
    """Mark named cross-source duplicates within 100 m; the higher-priority source wins."""
    db.execute('UPDATE catalog SET dup_of=NULL WHERE dup_of IS NOT NULL')
    winners = {}
    order = sorted(SOURCES, key=lambda k: SOURCES[k]['priority'])
    dlat = DEDUPE_M / 111_320.0
    marked = 0
    for i, src in enumerate(order[:-1]):
        lower = order[i + 1:]
        # Keep the bounded spatial lookup first; a source-index-first plan scans
        # most of the catalogue once for every named place on large imports.
        q = f"SELECT c.rid, c.id, c.name, c.source, c.lat, c.lng FROM catalog_rtree r CROSS JOIN catalog c ON c.rid=r.rid WHERE r.min_lng<=? AND r.max_lng>=? AND r.min_lat<=? AND r.max_lat>=? AND c.source IN ({','.join('?' * len(lower))}) AND c.name!='' AND c.dup_of IS NULL"
        for row in db.execute("SELECT id, name, lat, lng FROM catalog WHERE source=? AND name!='' AND dup_of IS NULL", (src,)).fetchall():
            a = norm_name(row['name'])
            if not a: continue
            dlng = dlat / max(0.01, math.cos(math.radians(row['lat'])))
            for c in db.execute(q, (row['lng'] + dlng, row['lng'] - dlng, row['lat'] + dlat, row['lat'] - dlat, *lower)).fetchall():
                if distance_m(row['lat'], row['lng'], c['lat'], c['lng']) <= DEDUPE_M and similar(a, norm_name(c['name'])):
                    db.execute('UPDATE catalog SET dup_of=? WHERE rid=?', (row['id'], c['rid']))
                    winners.setdefault(row['id'], []).append(c['id'])
                    marked += 1
    for wid, ids in winners.items():
        extra = json.loads(db.execute('SELECT extra FROM catalog WHERE id=?', (wid,)).fetchone()[0] or '{}')
        extra['same_as'] = sorted(set(extra.get('same_as', []) + ids))
        db.execute('UPDATE catalog SET extra=? WHERE id=?', (json.dumps(extra, ensure_ascii=False, separators=(',', ':')), wid))
    log(f'dedupe: {marked} duplicates merged into {len(winners)} records')
    return marked


def distance_m(lat1, lng1, lat2, lng2):
    x = math.radians(lng2 - lng1) * math.cos(math.radians((lat1 + lat2) / 2))
    return 6_371_000 * math.hypot(x, math.radians(lat2 - lat1))


def cell_deg(zoom):
    return 360.0 / (2 ** zoom) / CELLS_PER_TILE


def media(extra):
    """(Commons file name, Wikipedia article URL) from a record's extra JSON, or ''."""
    tags = extra.get('osm_tags') or {}
    image = extra.get('commons_image') or ''
    if not image:
        for v in (tags.get('wikimedia_commons'), tags.get('image')):
            m = re.search(r'(?:^|commons\.wikimedia\.org/wiki/)File:([^?#]+)$', (v or '').strip())
            if m: image = urllib.parse.unquote(m.group(1)).replace('_', ' '); break
    wiki = extra.get('wikipedia') or ''
    m = None if wiki.startswith('http') else re.fullmatch(r'([a-z][a-z-]{1,11}):(.+)', wiki)
    if m: wiki = f"https://{m.group(1)}.wikipedia.org/wiki/{urllib.parse.quote(m.group(2).strip().replace(' ', '_'))}"
    if not re.match(r'https://[a-z-]+\.wikipedia\.org/wiki/.', wiki): wiki = ''
    return image[:300], wiki[:500]


LOCAL_BASE = 0.5       # below every place with a photo, article or tour (lowest of those scores 2)
LOCAL_ZOOM = 9         # below this zoom, Highlights only show places with a photo, article or tour
FEATURE_TYPE = {'Lava tube': 1.5, 'Catacomb': 1.5, 'Heritage site': 1.5, 'Cave': 1.0, 'Tunnel': 0.5, 'Other': 0.0, 'Mine': -1.0}


def feature_score(row, image, wiki):
    """Rank for the Highlights layer: places a visitor can picture and read about. None = not featured."""
    tour = row['access'] == 'Tour'
    if not row['name']: return None
    if not (image or wiki or tour):
        # Named non-mine places with nothing to show still make good local picks once zoomed in.
        return None if row['type'] == 'Mine' else LOCAL_BASE + 0.25 * FEATURE_TYPE.get(row['type'], 0)
    score = 4 * bool(image) + 3 * bool(wiki) + 3 * tour + 0.5 * bool(row['description'])
    score += FEATURE_TYPE.get(row['type'], 0) + (1.0 if tour and row['type'] == 'Mine' else 0)
    return score


def build_featured(db):
    db.execute('DELETE FROM catalog_featured')
    rows = db.execute("""SELECT rid, name, type, access, description, extra FROM catalog
        WHERE dup_of IS NULL AND name<>''""")
    out = []
    for r in rows:
        image, wiki = media(json.loads(r['extra'] or '{}'))
        score = feature_score(r, image, wiki)
        if score is not None: out.append((r['rid'], score, image, wiki))
    db.executemany('INSERT INTO catalog_featured(rid, score, image, wiki) VALUES(?,?,?,?)', out)
    return len(out)


def build_map_counts(db, notes=None):
    db.execute('DELETE FROM catalog_grid')
    for z in GRID_ZOOMS:
        c = cell_deg(z)
        db.execute('''INSERT INTO catalog_grid SELECT ?, CAST((lng+180)/? AS INTEGER), CAST((lat+90)/? AS INTEGER), type,
                      COUNT(*), SUM(lat), SUM(lng) FROM catalog_underground GROUP BY 2, 3, type''', (z, c, c))
    for src in SOURCES:
        rows = db.execute('SELECT type, COUNT(*) n, MAX(retrieved) r FROM catalog_underground WHERE source=? GROUP BY type', (src,)).fetchall()
        total = sum(r['n'] for r in rows)
        dup = db.execute('SELECT COUNT(*) FROM catalog WHERE source=? AND dup_of IS NOT NULL', (src,)).fetchone()[0]
        if not total and not dup:
            db.execute('DELETE FROM catalog_sources WHERE source=?', (src,)); continue
        note = (notes or {}).get(src)
        db.execute('''INSERT INTO catalog_sources(source,retrieved,count,by_type,note) VALUES(?,?,?,?,?)
            ON CONFLICT(source) DO UPDATE SET retrieved=excluded.retrieved,count=excluded.count,by_type=excluded.by_type,
            note=COALESCE(?,catalog_sources.note)''',
            (src, max((r['r'] or '') for r in rows) if rows else '', total, json.dumps({r['type']: r['n'] for r in rows} | ({'duplicates_merged': dup} if dup else {})), note or '', note))


def apply_reviewed_access(db):
    # Fort Leonard Wood Garrison Policy 42 applies to these two existing records.
    # Match source IDs, since the same cave names recur elsewhere in Missouri.
    policy = 'https://home.army.mil/wood/download_file/force/a0aa8b70-c32c-4883-ade2-01e121003e27/771#page=1'
    note = 'Fort Leonard Wood prohibits recreational access under Garrison Policy 42.'
    db.execute('''WITH affected AS (
        SELECT id, dup_of FROM catalog WHERE id IN (?, ?)
    ) UPDATE catalog SET access='Closed',
        extra=json_set(COALESCE(NULLIF(extra,''),'{}'),'$.access_url',?),
        description=CASE WHEN instr(COALESCE(description,''),?)>0 THEN description
                         ELSE trim(COALESCE(description,'') || ' ' || ?) END
        WHERE id IN (SELECT id FROM affected UNION SELECT dup_of FROM affected)''',
        ('osm:node/8349784316', 'osm:node/8325257519', policy, note, note))


def finalize(path, log=print, notes=None):
    """Rebuild spatial index, dedupe, search index, cluster grids and source counts."""
    with connect(path) as db:
        t = time.time()
        db.execute('DELETE FROM catalog_rtree')
        db.execute('INSERT INTO catalog_rtree SELECT rid, lng, lng, lat, lat FROM catalog')
        dedupe(db, log)
        apply_reviewed_access(db)
        db.execute('DELETE FROM catalog_rtree')
        db.execute('INSERT INTO catalog_rtree SELECT rid, lng, lng, lat, lat FROM catalog WHERE dup_of IS NULL')
        db.execute("INSERT INTO catalog_fts(catalog_fts) VALUES('rebuild')")
        log(f'featured: {build_featured(db)}')
        build_map_counts(db, notes)
        log(f'finalize: {time.time() - t:.1f}s')
    with connect(path) as db: db.execute('PRAGMA optimize')


# ---------------------------------------------------------------- API

def parse_bbox(value):
    parts = (value or '').split(',')
    if len(parts) != 4: raise HTTPException(422, 'bbox must be west,south,east,north')
    try: w, s, e, n = (float(p) for p in parts)
    except ValueError: raise HTTPException(422, 'bbox must be four numbers')
    if not all(math.isfinite(v) for v in (w, s, e, n)) or max(abs(w), abs(e)) > 540 or max(abs(s), abs(n)) > 90:
        raise HTTPException(422, 'bbox is out of range')
    w, e = max(-180.0, w), min(180.0, e)
    if not (w < e and s < n): raise HTTPException(422, 'bbox needs west < east and south < north')
    return w, s, e, n


def parse_types(value):
    if not value: return sorted(TYPES)
    types = [t.strip() for t in value.split(',') if t.strip()]
    if len(types) > len(TYPES) or any(t not in TYPES for t in types): raise HTTPException(422, 'Unknown place type')
    return types


def item(row):
    return {'id': row['id'], 'name': row['name'] or (row['kind'] or row['type']).capitalize(), 'type': row['type'], 'kind': row['kind'],
            'lat': row['lat'], 'lng': row['lng'], 'access': row['access'], 'source': row['source'], 'place_id': row['place_id'],
            'region': ', '.join(x for x in (row['region'], row['country']) if x),
            'source_url': row['source_url'] if row['source_url'].startswith(('http://', 'https://')) else ''}


def adopted_place_id(catalog_id):
    return 'cat_' + hashlib.sha256(catalog_id.encode()).hexdigest()[:24]


def register_catalog(app, store, user, body, rate):
    path = catalog_path(store.directory)
    init(path)
    app.state.catalog_path = path
    item_cols = 'c.id, c.name, c.type, c.kind, c.lat, c.lng, c.access, c.source, c.place_id, c.region, c.country, c.source_url'

    def client(request):
        return request.client.host if request.client else ''

    def search(db, q, types):
        # The index splits "Pluto's" into "pluto" + "s"; drop query apostrophes so
        # "Plutos" and "Pluto's" both search for plutos* or the bare stem pluto.
        words = re.findall(r'\w+', re.sub(r"['’‘`´ʼ]", '', q), re.UNICODE)[:8]
        if not words: return []
        tq = ','.join('?' * len(types))
        match = ' AND '.join(f'("{w}"* OR "{w[:-1]}")' if len(w) > 3 and w.lower().endswith('s') else f'"{w}"*'
                         for w in (w.replace('"', '') for w in words))
        try:
            rows = db.execute(f'''SELECT {item_cols} FROM catalog_fts f JOIN catalog_underground c ON c.rid=f.rowid
                WHERE catalog_fts MATCH ? AND c.type IN ({tq}) ORDER BY bm25(catalog_fts) LIMIT ?''',
                (match, *types, SEARCH_LIMIT * 6)).fetchall()
            # Names that start with the query first, then better-described sources
            # (Wikidata, NPS) ahead of bulk mine inventories, then text relevance.
            plain = lambda s: re.sub(r"['’‘`´ʼ]", '', s or '').lower()
            lead = plain(q)
            ranked = sorted(enumerate(rows), key=lambda ir: (not plain(ir[1]['name']).startswith(lead),
                            SOURCES.get(ir[1]['source'], {}).get('priority', 99), ir[0]))
            return [r for _, r in ranked][:SEARCH_LIMIT]
        except sqlite3.OperationalError:
            return db.execute(f"SELECT {item_cols} FROM catalog_underground c WHERE c.name LIKE ? AND c.type IN ({tq}) LIMIT ?",
                              ('%' + q + '%', *types, SEARCH_LIMIT)).fetchall()

    @app.get('/api/catalog-overview')
    def overview_points(request: Request, types: str = '', access: str = ''):
        rate.check(('catalog', client(request)), 240)
        kinds = parse_types(types)
        placeholders = ','.join('?' * len(kinds))
        with connect(path) as db:
            # SQLite's MIN selects the coordinates of the same representative record.
            rows = db.execute(f'''SELECT lat, lng, COUNT(*) n, MIN(rid) FROM catalog_underground
                WHERE type IN ({placeholders}) AND (?='' OR access=?)
                GROUP BY CAST((lng+180)/? AS INTEGER), CAST((lat+90)/? AS INTEGER), type, access''',
                (*kinds, access, access, cell_deg(12), cell_deg(12))).fetchall()
        return {'points': [[r['lat'], r['lng'], r['n']] for r in rows]}

    @app.get('/api/catalog')
    def catalog(request: Request, bbox: str = '', zoom: str = '', types: str = '', q: str = '',
                overview: bool = False, access: str = ''):
        rate.check(('catalog', client(request)), 240)
        kinds = parse_types(types)
        tq = ','.join('?' * len(kinds))
        if q:
            if len(q) > 100: raise HTTPException(422, 'Search text is too long')
            with connect(path) as db: rows = search(db, q.strip(), kinds)
            return {'items': [item(r) for r in rows], 'total': len(rows), 'query': q.strip()}
        w, s, e, n = parse_bbox(bbox)
        try: z = int(zoom) if zoom else None
        except ValueError: raise HTTPException(422, 'zoom must be an integer')
        if z is None: z = max(0, min(22, int(math.log2(360.0 / (e - w))) + 2))
        if not 0 <= z <= 22: raise HTTPException(422, 'zoom must be 0-22')
        if overview and z < 10:
            step = cell_deg(z)
            x0, x1 = int((w+180)//step), int((e+180)//step)
            y0, y1 = int((s+90)//step), int((n+90)//step)
            with connect(path) as db:
                if z in GRID_ZOOMS and not access:
                    rows = db.execute(f'''SELECT gx, gy, SUM(count) n FROM catalog_grid WHERE zoom=?
                        AND gx BETWEEN ? AND ? AND gy BETWEEN ? AND ? AND type IN ({tq})
                        GROUP BY gx, gy''', (z, x0, x1, y0, y1, *kinds)).fetchall()
                else:
                    rows = db.execute(f'''SELECT CAST((c.lng+180)/? AS INTEGER) gx,
                        CAST((c.lat+90)/? AS INTEGER) gy, COUNT(*) n FROM catalog_rtree r
                        JOIN catalog_underground c ON c.rid=r.rid WHERE r.min_lng<=? AND r.max_lng>=?
                        AND r.min_lat<=? AND r.max_lat>=? AND c.type IN ({tq}) AND (?='' OR c.access=?)
                        GROUP BY gx, gy HAVING gx BETWEEN ? AND ? AND gy BETWEEN ? AND ?''',
                        (step, step, (x1+1)*step-180, x0*step-180, (y1+1)*step-90, y0*step-90,
                         *kinds, access, access, x0, x1, y0, y1)).fetchall()
            clusters = [{'lat': (r['gy']+.5)*step-90, 'lng': (r['gx']+.5)*step-180, 'count': r['n']} for r in rows]
            return {'clusters': clusters, 'total': sum(c['count'] for c in clusters), 'zoom': z, 'accessFiltered': True}
        while z > 0 and (e - w) / cell_deg(z) > MAX_CELLS_ACROSS: z -= 1
        box = (e, w, n, s)
        with connect(path) as db:
            if z in GRID_ZOOMS:
                c = cell_deg(z)
                rows = db.execute(f'''SELECT gx, gy, SUM(count) n, SUM(lat_sum) la, SUM(lng_sum) lo FROM catalog_grid
                    WHERE zoom=? AND gx BETWEEN ? AND ? AND gy BETWEEN ? AND ? AND type IN ({tq}) GROUP BY gx, gy''',
                    (z, int((w + 180) // c), int((e + 180) // c), int((s + 90) // c), int((n + 90) // c), *kinds)).fetchall()
                clusters = [{'lat': r['la'] / r['n'], 'lng': r['lo'] / r['n'], 'count': r['n']} for r in rows]
                clusters = [k for k in clusters if w <= k['lng'] <= e and s <= k['lat'] <= n]
                total = sum(k['count'] for k in clusters)
            else:
                total = db.execute(f'''SELECT COUNT(*) FROM (SELECT 1 FROM catalog_rtree r JOIN catalog_underground c ON c.rid=r.rid
                    WHERE r.min_lng<=? AND r.max_lng>=? AND r.min_lat<=? AND r.max_lat>=? AND c.type IN ({tq}) LIMIT ?)''',
                    (*box, *kinds, MAX_ITEMS + 1)).fetchone()[0]
                clusters = None
                if total > MAX_ITEMS:
                    c = cell_deg(z)
                    rows = db.execute(f'''SELECT COUNT(*) n, AVG(c.lat) la, AVG(c.lng) lo FROM catalog_rtree r JOIN catalog_underground c ON c.rid=r.rid
                        WHERE r.min_lng<=? AND r.max_lng>=? AND r.min_lat<=? AND r.max_lat>=? AND c.type IN ({tq})
                        GROUP BY CAST((c.lng+180)/? AS INTEGER), CAST((c.lat+90)/? AS INTEGER)''', (*box, *kinds, c, c)).fetchall()
                    clusters = [{'lat': r['la'], 'lng': r['lo'], 'count': r['n']} for r in rows]
                    total = sum(k['count'] for k in clusters)
            if clusters is not None and total > MAX_ITEMS:
                return {'clusters': clusters, 'total': total, 'zoom': z}
            rows = db.execute(f'''SELECT {item_cols} FROM catalog_rtree r JOIN catalog_underground c ON c.rid=r.rid
                WHERE r.min_lng<=? AND r.max_lng>=? AND r.min_lat<=? AND r.max_lat>=? AND c.type IN ({tq}) LIMIT ?''',
                (*box, *kinds, MAX_ITEMS)).fetchall()
        return {'items': [item(r) for r in rows], 'total': len(rows), 'zoom': z}

    @app.get('/api/catalog/featured')
    def featured(request: Request, bbox: str = '', zoom: str = '', types: str = '', limit: int = 40):
        """Best-documented places in view, at most one per map cell so they spread across the view."""
        rate.check(('catalog', client(request)), 240)
        kinds = parse_types(types)
        w, s, e, n = parse_bbox(bbox)
        try: z = int(zoom) if zoom else max(0, min(22, int(math.log2(360.0 / (e - w))) + 2))
        except ValueError: raise HTTPException(422, 'zoom must be an integer')
        if not 0 <= z <= 22: raise HTTPException(422, 'zoom must be 0-22')
        limit = max(1, min(FEATURED_LIMIT, limit))
        c = 360.0 / (2 ** z) / 2   # half a tile: photo pins need room
        tq = ','.join('?' * len(kinds))
        with connect(path) as db:
            rows = db.execute(f'''SELECT {item_cols}, c.description, f.score, f.image, f.wiki FROM catalog_featured f
                JOIN catalog_underground c ON c.rid=f.rid WHERE f.score >= ? AND c.lng BETWEEN ? AND ? AND c.lat BETWEEN ? AND ? AND c.type IN ({tq})
                ORDER BY f.score DESC, c.rid''', (0 if z >= LOCAL_ZOOM else 2, w, e, s, n, *kinds)).fetchall()
        best, seen = [], set()
        for r in rows:
            cell = (int((r['lng'] + 180) // c), int((r['lat'] + 90) // c))
            if cell in seen: continue
            seen.add(cell); best.append(r)
            if len(best) >= limit: break
        return {'items': [item(r) | {'image': r['image'], 'wiki': r['wiki'], 'description': r['description'][:200]} for r in best],
                'total': len(rows)}

    @app.get('/api/catalog/sources')
    def sources(request: Request):
        rate.check(('catalog', client(request)), 240)
        with connect(path) as db:
            rows = {r['source']: r for r in db.execute('SELECT * FROM catalog_sources')}
        result = []
        for key in sorted(SOURCES, key=lambda k: SOURCES[k]['priority']):
            if key not in rows: continue
            meta, row = SOURCES[key], rows[key]
            by_type = json.loads(row['by_type'] or '{}')
            dups = by_type.pop('duplicates_merged', 0)
            result.append({'source': key, 'title': meta['title'], 'license': meta['license'], 'license_url': meta['license_url'],
                           'attribution': meta['attribution'], 'homepage': meta['homepage'], 'count': row['count'],
                           'by_type': by_type, 'duplicates_merged': dups, 'retrieved': row['retrieved'], 'note': row['note']})
        return {'sources': result, 'total': sum(s['count'] for s in result),
                'disclaimer': 'Imported open data. ' + RULES}

    def record(db, catalog_id):
        if len(catalog_id) > 200: raise HTTPException(404, 'Catalog record not found')
        row = db.execute('SELECT * FROM catalog WHERE id=?', (catalog_id,)).fetchone()
        if not row: raise HTTPException(404, 'Catalog record not found')
        return row

    def full(row):
        meta = SOURCES.get(row['source'], {})
        result = {k: row[k] for k in COLUMNS if k != 'extra'}
        result.update(extra=json.loads(row['extra'] or '{}'), place_id=row['place_id'], duplicate_of=row['dup_of'],
                      source_title=meta.get('title', row['source']), license_url=meta.get('license_url', ''), rules=RULES)
        if not result['name']: result['name'] = (row['kind'] or row['type']).capitalize()
        result['image'], result['wiki'] = media(result['extra'])
        return result

    @app.post('/api/catalog/{catalog_id:path}/adopt')
    def adopt(catalog_id: str, request: Request):
        current = user(request, True)
        rate.check(('adopt', current['id']), 60)
        with connect(path) as cdb: row = record(cdb, catalog_id)
        meta = SOURCES.get(row['source'], {})
        doc = place_document({
            'name': row['name'] or (row['kind'] or row['type']).capitalize(), 'type': row['type'], 'access': row['access'],
            'lat': row['lat'], 'lng': row['lng'], 'region': ', '.join(x for x in (row['region'], row['country']) if x)[:160],
            'description': row['description'], 'source_url': row['source_url'] if row['source_url'].startswith(('http://', 'https://')) else '',
            'rules': RULES, 'permission': f"Imported from {meta.get('title', row['source'])} under {row['license']}. {row['attribution']}",
            'precision': 'exact', 'sensitive': False})
        ident = adopted_place_id(row['id'])
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT status FROM places WHERE id=?', (ident,)).fetchone()
            if existing and existing['status'] != 'public':
                raise HTTPException(409, 'This catalog place was removed from the public map')
            if not existing:
                db.execute('INSERT INTO places(id,owner,status,document,updated) VALUES(?,NULL,?,?,?)', (ident, 'public', json.dumps(doc), time.time()))
                store.audit(db, current, 'adopt', ident)
        with connect(path) as cdb: cdb.execute('UPDATE catalog SET place_id=? WHERE id=?', (ident, row['id']))
        return {'place_id': ident, 'created': not existing}

    @app.get('/api/catalog/{catalog_id:path}')
    def detail(catalog_id: str, request: Request):
        rate.check(('catalog', client(request)), 240)
        with connect(path) as db: return {'record': full(record(db, catalog_id))}
