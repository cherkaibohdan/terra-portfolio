"""Discover: private LiDAR lead searches for signed-in users.

A search downloads public USGS 3DEP bare-earth elevation for a small box, finds
closed terrain depressions (cavemap.leads) and ranks them with the shipped
sinkhole model. Results are leads for field checking, never confirmed caves, and
nothing here is ever public: every row is scoped to its owner.
"""
import json
import math
import secrets
import sys
import threading
import time
import traceback
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import Response

from store import place_document, text

HERE = Path(__file__).resolve().parent
# Repo checkout: <root>/src/cavemap; container image: /app/src/cavemap.
for _candidate in (HERE / 'src', *(p / 'src' for p in HERE.parents)):
    if (_candidate / 'cavemap' / 'leads').is_dir():
        if str(_candidate) not in sys.path: sys.path.insert(0, str(_candidate))
        break

try:
    from cavemap.leads.geo import BBox
    from cavemap.leads.dem import DemUnavailable, fetch_dem_tiled, hillshade_png, load_dem, save_dem
    from cavemap.leads.depressions import DetectionParams, depression_depth, detect_depressions
    from cavemap.leads.context import candidate_context, fetch_context
    from cavemap.leads.ranking import explain, load_model, score_rows, terrain_stats, to_score
    from cavemap.leads.exchange import candidates_to_gpx
    UNAVAILABLE = None
except ImportError as exc:  # numpy/scipy/scikit-image or the package itself missing
    UNAVAILABLE = f'Lead finder is not installed on this server ({exc.name or exc}).'

CELL_M = 3.0
MAX_SIDE_M = 4000.0
MAX_AREA_M2 = 9_000_000.0
BUFFER_M = 60.0          # detection margin so dips on the box edge keep their spill point
MAX_LEADS = 300
STALE_S = 600.0
MAX_SEARCHES = 50
MAX_RUNNING = 2  # server-wide concurrent searches
STATUSES = {'new', 'keep', 'reject', 'cave', 'no_cave'}
DISCLAIMER = 'Detected from public USGS 3DEP elevation; a lead for field checking, not a confirmed cave.'

# 'leads' is already the marketing inquiry table, hence lidar_leads.
SCHEMA = '''
CREATE TABLE IF NOT EXISTS lead_searches(id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, west REAL NOT NULL, south REAL NOT NULL, east REAL NOT NULL, north REAL NOT NULL, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', created REAL NOT NULL, finished REAL, cell_m REAL, notices TEXT NOT NULL DEFAULT '[]', grid_bounds TEXT, count INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS lidar_leads(id TEXT PRIMARY KEY, search_id TEXT NOT NULL REFERENCES lead_searches(id) ON DELETE CASCADE, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, rank INTEGER NOT NULL, lon REAL NOT NULL, lat REAL NOT NULL, depth_m REAL, area_m2 REAL, width_m REAL, compactness REAL, likely_water INTEGER NOT NULL DEFAULT 0, road_m REAL, water_mapped INTEGER, algo_score REAL, model_score REAL, floor_elev_m REAL, why TEXT NOT NULL DEFAULT '{"for":[],"against":[]}', outline TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new', note TEXT NOT NULL DEFAULT '', place_id TEXT, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS lead_search_owner ON lead_searches(owner, created);
CREATE INDEX IF NOT EXISTS lidar_lead_search ON lidar_leads(search_id);
'''


def box_size_m(west, south, east, north):
    mid = math.radians((south + north) / 2)
    return (east - west) * 111_320.0 * math.cos(mid), (north - south) * 110_574.0


def validate_box(payload):
    values = []
    for key in ('west', 'south', 'east', 'north'):
        v = payload.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise HTTPException(422, f'{key} must be a number')
        values.append(float(v))
    west, south, east, north = values
    if not (-180 <= west < east <= 180) or not (-90 <= south < north <= 90):
        raise HTTPException(422, 'Draw a box with west < east and south < north')
    width, height = box_size_m(west, south, east, north)
    if width > MAX_SIDE_M or height > MAX_SIDE_M:
        raise HTTPException(422, f'Each side can be at most 4 km (this box is {width/1000:.1f} × {height/1000:.1f} km)')
    if width * height > MAX_AREA_M2:
        raise HTTPException(422, f'The area can be at most 9 km² (this box is {width*height/1e6:.1f} km²)')
    return west, south, east, north


def run_search(store, search_id, box):
    """Background job: elevation, detection, context, ranking. Saves only if the search still runs."""
    west, south, east, north = box
    notices = []
    folder = store.directory / 'leads'
    grid_file = folder / f'{search_id}.npz'
    pending_grid = folder / f'{search_id}.pending.npz'
    try:
        bbox = BBox(west, south, east, north).buffered(BUFFER_M)
        grid, tile_notes = fetch_dem_tiled(bbox, cell_m=CELL_M, tile_pixels=600)
        notices.extend(n for n in tile_notes if not n.startswith('Fetched '))
        with store.connect() as db:
            if not db.execute("SELECT 1 FROM lead_searches WHERE id=? AND status='running'", (search_id,)).fetchone():
                return
        found = [c.to_dict() for c in detect_depressions(grid, None, DetectionParams())]
        found = [c for c in found if west <= c['lon'] <= east and south <= c['lat'] <= north]
        try:
            context = fetch_context(bbox)
            if context.get('errors'):
                notices.append('Some road or water layers could not be loaded; those lead details may be missing.')
        except Exception as exc:  # context only refines the ranking
            context = None
            notices.append(f'Road and water maps were unavailable ({type(exc).__name__}); ranking used terrain only.')
        rows = []
        for i, c in enumerate(found):
            row = {**c, 'id': i, 'origin': 'detector'}
            row.update(candidate_context(c['lon'], c['lat'], context))
            rows.append(row)
        scores, reasons = {}, {}
        model = load_model()
        if model is None:
            notices.append('The sinkhole model is not installed; leads are ordered by the shape score only.')
        elif rows:
            terrain = {}
            if len(model['features']) > 13:
                depth = depression_depth(grid.elev)
                terrain = {r['id']: s for r, s in zip(rows, terrain_stats(grid, depth, [(r['lon'], r['lat']) for r in rows]))}
            for scored in score_rows(rows, model, terrain):
                scores[scored['id']] = to_score(scored['logit'])
                why = explain(model, scored['x'])
                reasons[scored['id']] = {k: [e['text'] for e in why.get(k, [])] for k in ('for', 'against')}
        rows.sort(key=lambda r: (-(scores.get(r['id'], -1.0)), -float(r.get('score') or 0)))
        if len(rows) > MAX_LEADS:
            notices.append(f'Found {len(rows)} dips; kept the top {MAX_LEADS} by model score.')
            rows = rows[:MAX_LEADS]
        b = grid.bbox
        now = time.time()
        folder.mkdir(exist_ok=True)
        save_dem(grid, pending_grid)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT owner,status FROM lead_searches WHERE id=?', (search_id,)).fetchone()
            if not current or current['status'] != 'running':
                return  # deleted or timed out meanwhile
            pending_grid.replace(grid_file)
            for n, r in enumerate(rows, 1):
                water = r.get('water_mapped')
                db.execute('INSERT INTO lidar_leads(id,search_id,owner,rank,lon,lat,depth_m,area_m2,width_m,compactness,likely_water,road_m,water_mapped,algo_score,model_score,floor_elev_m,why,outline,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (secrets.token_hex(8), search_id, current['owner'], n, float(r['lon']), float(r['lat']), r.get('depth_m'), r.get('area_m2'), r.get('width_m'), r.get('compactness'),
                            int(bool(r.get('likely_water'))), r.get('road_m'), None if water is None else int(bool(water)), r.get('score'), scores.get(r['id']), r.get('floor_elev_m'),
                            json.dumps(reasons.get(r['id'], {'for': [], 'against': []})), json.dumps([[float(x), float(y)] for x, y in r.get('outline') or []]), now))
            db.execute("UPDATE lead_searches SET status='done',finished=?,cell_m=?,notices=?,grid_bounds=?,count=? WHERE id=?",
                       (now, round(float(grid.cell_m), 2), json.dumps(notices), json.dumps([b.west, b.south, b.east, b.north]), len(rows), search_id))
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        if 'DemUnavailable' in globals() and isinstance(exc, DemUnavailable):
            message = 'The USGS elevation service did not answer. Try again in a few minutes.'
        else:
            message = f'Search failed ({type(exc).__name__}).'
        with store.connect() as db:
            db.execute("UPDATE lead_searches SET status='failed',error=?,finished=?,notices=? WHERE id=? AND status='running'",
                       (message, time.time(), json.dumps(notices), search_id))
        for suffix in ('.npz', '.png'):
            (store.directory / 'leads' / f'{search_id}{suffix}').unlink(missing_ok=True)
    finally:
        pending_grid.unlink(missing_ok=True)


def register_leads(app, store, user, body, rate, raw_evidence_enabled=False):
    with store.connect() as db: db.executescript(SCHEMA)
    # Tests replace this with a synchronous call.
    app.state.leads_start = lambda job: threading.Thread(target=job, daemon=True).start()
    folder = store.directory / 'leads'

    def owner(request):
        current = user(request, True)
        if UNAVAILABLE: raise HTTPException(503, UNAVAILABLE)
        return current

    def expire(db):
        db.execute("UPDATE lead_searches SET status='failed',error='Search took too long. Start a new scan to retry.',finished=? WHERE status='running' AND created<?",
                   (time.time(), time.time() - STALE_S))

    def search_row(db, search_id, current):
        expire(db)
        row = db.execute('SELECT * FROM lead_searches WHERE id=? AND owner=?', (search_id, current['id'])).fetchone()
        if not row: raise HTTPException(404, 'Search not found')
        return row

    def lead_row(db, lead_id, current):
        row = db.execute('SELECT * FROM lidar_leads WHERE id=? AND owner=?', (lead_id, current['id'])).fetchone()
        if not row: raise HTTPException(404, 'Lead not found')
        return row

    def search_json(row, detail=False):
        result = {'id': row['id'], 'name': row['name'], 'bbox': [row['west'], row['south'], row['east'], row['north']],
                  'status': row['status'], 'error': row['error'] or None, 'created': row['created'], 'count': row['count'],
                  'cell_m': row['cell_m'], 'notices': json.loads(row['notices'] or '[]')}
        if detail: result['grid_bounds'] = json.loads(row['grid_bounds']) if row['grid_bounds'] else None
        return result

    def lead_json(row):
        water = row['water_mapped']
        return {'id': row['id'], 'lon': row['lon'], 'lat': row['lat'], 'depth_m': row['depth_m'], 'area_m2': row['area_m2'],
                'width_m': row['width_m'], 'compactness': row['compactness'], 'likely_water': bool(row['likely_water']),
                'road_m': row['road_m'], 'water_mapped': None if water is None else bool(water), 'algo_score': row['algo_score'],
                'model_score': row['model_score'], 'why': json.loads(row['why']), 'outline': json.loads(row['outline']),
                'status': row['status'], 'note': row['note'], 'place_id': row['place_id']}

    @app.get('/api/leads/status')
    def lead_status(request: Request):
        user(request, True)
        status = {'available': False, 'reason': UNAVAILABLE} if UNAVAILABLE else {'available': True}
        if raw_evidence_enabled:
            status['raw_evidence'] = True
        return status

    @app.post('/api/leads/searches', status_code=202)
    async def create_search(request: Request):
        current = owner(request); payload = await body(request)
        box = validate_box(payload)
        name = payload.get('name') or ''
        try: name = text(name, 120)
        except ValueError: raise HTTPException(422, 'Name can be at most 120 characters')
        if not name:
            lon, lat = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            name = f'Area near {lat:.3f}, {lon:.3f}'
        ident = secrets.token_hex(12)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            expire(db)
            if db.execute("SELECT 1 FROM lead_searches WHERE owner=? AND status='running'", (current['id'],)).fetchone():
                raise HTTPException(409, 'A search is already running. Wait for it to finish.')
            # Each search holds an elevation grid in memory; keep a small server safe.
            if db.execute("SELECT COUNT(*) FROM lead_searches WHERE status='running'").fetchone()[0] >= MAX_RUNNING:
                raise HTTPException(503, 'The lead finder is busy with other searches. Try again in a minute.')
            if db.execute('SELECT COUNT(*) FROM lead_searches WHERE owner=?', (current['id'],)).fetchone()[0] >= MAX_SEARCHES:
                raise HTTPException(409, f'Maximum {MAX_SEARCHES} saved searches. Delete an old one first.')
            rate.check(('leads', current['id']), 6, 3600)
            db.execute("INSERT INTO lead_searches(id,owner,name,west,south,east,north,status,created) VALUES(?,?,?,?,?,?,?,'running',?)",
                       (ident, current['id'], name, *box, time.time()))
        app.state.leads_start(lambda: run_search(store, ident, box))
        return {'id': ident, 'status': 'running'}

    @app.get('/api/leads/searches')
    def list_searches(request: Request):
        current = owner(request)
        with store.connect() as db:
            expire(db)
            rows = db.execute('SELECT * FROM lead_searches WHERE owner=? ORDER BY created DESC', (current['id'],)).fetchall()
        return {'searches': [search_json(r) for r in rows]}

    @app.get('/api/leads/searches/{search_id}')
    def get_search(search_id: str, request: Request):
        current = owner(request)
        with store.connect() as db:
            row = search_row(db, search_id, current)
            leads = db.execute('SELECT * FROM lidar_leads WHERE search_id=? ORDER BY model_score IS NULL, model_score DESC, algo_score DESC', (search_id,)).fetchall()
        return {'search': search_json(row, True), 'leads': [lead_json(r) for r in leads]}

    @app.get('/api/leads/searches/{search_id}/hillshade.png')
    def hillshade(search_id: str, request: Request):
        current = owner(request)
        with store.connect() as db: search_row(db, search_id, current)
        dem, png = folder / f'{search_id}.npz', folder / f'{search_id}.png'
        if not dem.is_file(): raise HTTPException(404, 'No elevation grid for this search')
        if not png.is_file():
            tmp = png.with_suffix('.tmp')
            tmp.write_bytes(hillshade_png(load_dem(dem)))
            tmp.replace(png)
        return Response(png.read_bytes(), media_type='image/png')

    @app.get('/api/leads/searches/{search_id}/export.gpx')
    def export_gpx(search_id: str, request: Request, status: str = 'all'):
        current = owner(request)
        if status != 'all' and status not in STATUSES: raise HTTPException(422, 'Unknown status filter')
        with store.connect() as db:
            row = search_row(db, search_id, current)
            leads = db.execute('SELECT * FROM lidar_leads WHERE search_id=? AND (?=\'all\' OR status=?) ORDER BY rank', (search_id, status, status)).fetchall()
        rows = [{'id': r['rank'], 'local_id': r['rank'], 'lat': r['lat'], 'lon': r['lon'], 'status': r['status'], 'notes': r['note'],
                 'score': r['algo_score'], 'depth_m': r['depth_m'], 'area_m2': r['area_m2'], 'width_m': r['width_m'],
                 'floor_elev_m': r['floor_elev_m']} for r in leads]
        gpx = candidates_to_gpx(rows, row['name'], creator='Terra Discover')
        return Response(gpx, media_type='application/gpx+xml',
                        headers={'Content-Disposition': f'attachment; filename="terra-leads-{search_id[:8]}.gpx"'})

    @app.delete('/api/leads/searches/{search_id}')
    def delete_search(search_id: str, request: Request):
        current = owner(request)
        with store.connect() as db:
            search_row(db, search_id, current)
            db.execute('DELETE FROM lidar_leads WHERE search_id=?', (search_id,))
            db.execute('DELETE FROM lead_searches WHERE id=?', (search_id,))
        for suffix in ('.npz', '.png'): (folder / f'{search_id}{suffix}').unlink(missing_ok=True)
        return {'ok': True}

    @app.put('/api/leads/{lead_id}')
    async def update_lead(lead_id: str, request: Request):
        current = owner(request); payload = await body(request)
        with store.connect() as db:
            row = lead_row(db, lead_id, current)
            status = payload.get('status', row['status'])
            if status not in STATUSES: raise HTTPException(422, 'Status must be new, keep, reject, cave or no_cave')
            note = payload.get('note', row['note'])
            try: note = text(note if note is not None else '', 1000)
            except ValueError: raise HTTPException(422, 'Note can be at most 1000 characters')
            db.execute('UPDATE lidar_leads SET status=?,note=?,updated=? WHERE id=?', (status, note, time.time(), lead_id))
            row = lead_row(db, lead_id, current)
        return lead_json(row)

    @app.post('/api/leads/{lead_id}/place')
    def lead_place(lead_id: str, request: Request):
        current = owner(request)
        with store.connect() as db: row = lead_row(db, lead_id, current)
        if row['place_id']:
            existing = store.get_place(row['place_id'], current)
            if existing: return {'place': existing}
        parts = []
        if row['depth_m'] is not None: parts.append(f"{row['depth_m']:.1f} m deep")
        if row['area_m2'] is not None: parts.append(f"{row['area_m2']:,.0f} m² closed depression")
        if row['model_score'] is not None: parts.append(f"sinkhole-likeness {row['model_score']:.0f}/100 (not a cave probability)")
        description = f"LiDAR lead: {', '.join(parts) or 'closed depression'}. {DISCLAIMER}"
        if row['note']: description += f"\n\nNote: {row['note']}"
        doc = place_document({'name': f'Lead {lead_id[:6]}', 'type': 'Cave', 'access': 'Unknown', 'sensitive': True,
                              'precision': 'exact', 'lat': row['lat'], 'lng': row['lon'], 'description': description[:5000]})
        ident = secrets.token_hex(12)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT COUNT(*) FROM places WHERE owner=?', (current['id'],)).fetchone()[0] >= 500:
                raise HTTPException(409, 'Maximum 500 places per account')
            db.execute('INSERT INTO places(id,owner,status,document,updated) VALUES(?,?,?,?,?)', (ident, current['id'], 'private', json.dumps(doc), time.time()))
            store.audit(db, current, 'create', ident)
            db.execute('UPDATE lidar_leads SET place_id=?,updated=? WHERE id=?', (ident, time.time(), lead_id))
        return {'place': store.get_place(ident, current)}
