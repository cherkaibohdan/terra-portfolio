"""Open-data catalog: parsers (no network), bbox/cluster switching, search, adopt."""
import io
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog
import catalog_import as ci
from api import create_app

ORIGIN = 'http://testserver'
DAY = '2026-10-20'


def register(c, email='alice@example.com'):
    r = c.post('/api/register', json={'email': email, 'name': email.split('@')[0], 'password': 'long-test-password'})
    assert r.status_code == 200, r.text
    c.headers['X-CSRF-Token'] = r.json()['csrf']


def rec(i, lat, lng, name='', typ='Mine', source='mrds', **kw):
    return {'id': f'{source}:{i}', 'name': name, 'type': typ, 'kind': kw.pop('kind', 'adit'), 'lat': lat, 'lng': lng,
            'source': source, 'retrieved': DAY, 'source_url': f'https://example.org/{i}', **kw}


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path, ORIGIN)


def load(app, records):
    path = app.state.catalog_path
    with catalog.connect(path) as db: catalog.upsert(db, records, 'run1')
    catalog.finalize(path, log=lambda *a: None)


# ------------------------------------------------------------ parsers

def test_reviewed_closure_survives_rebuild_and_duplicate_selection(app):
    # Synthetic coordinates; the rule follows source IDs even if another record wins dedupe.
    flags = dict(name='Miller Cave', typ='Cave', kind='cave', access='Unknown')
    load(app, [rec('node/8349784316', 1, 1, source='osm', **flags),
               rec('canonical', 1, 1, source='wikidata', description='Survey record.', **flags),
               rec('unrelated', 10, 10, source='wikidata', **flags)])
    catalog.finalize(app.state.catalog_path, log=lambda _: None)
    with catalog.connect(app.state.catalog_path) as db:
        affected = db.execute("select access,description,extra from catalog where id='wikidata:canonical'").fetchone()
        assert affected['access'] == 'Closed' and affected['description'].startswith('Survey record.')
        assert affected['description'].count('Garrison Policy 42') == 1
        assert json.loads(affected['extra'])['access_url'].endswith('#page=1')
        assert db.execute("select access from catalog where id='wikidata:unrelated'").fetchone()[0] == 'Unknown'

WD_CSV = '''item,coord,class,classLabel,desc,country,image,article,l_en,l_mul,l_fr,l_de,l_es,l_it,l_pt,l_pl,l_cs,l_ru,l_ja,l_zh
http://www.wikidata.org/entity/Q1,POINT(-86.1 37.18),http://www.wikidata.org/entity/Q2232001,show cave,cave system in Kentucky,United States of America,http://commons.wikimedia.org/wiki/Special:FilePath/Mammoth%20Cave.jpg,https://en.wikipedia.org/wiki/Mammoth_Cave,Mammoth Cave,,,,,,,,,,,
http://www.wikidata.org/entity/Q1,POINT(-86.1 37.18),http://www.wikidata.org/entity/Q35509,cave,,,,,,,,,,,,,,,,
http://www.wikidata.org/entity/Q2,POINT(-155.2 19.4),http://www.wikidata.org/entity/Q27919,lava tube,,,,,,,Tube de lave,,,,,,,,,
http://www.wikidata.org/entity/Q3,POINT(2.3 48.8),http://www.wikidata.org/entity/Q1433032,Lourdes grotto,,,,,Shrine,,,,,,,,,,,
'''


def test_parse_wikidata():
    out = {r['id']: r for r in ci.parse_wikidata(WD_CSV.encode(), 'cave', DAY)}
    assert set(out) == {'wd:Q1', 'wd:Q2'}  # shrine-only grotto skipped
    m = out['wd:Q1']
    assert (m['name'], m['type'], m['kind'], m['access'], m['lat'], m['lng']) == ('Mammoth Cave', 'Cave', 'show cave', 'Tour', 37.18, -86.1)
    assert m['extra']['commons_image'] == 'Mammoth Cave.jpg' and m['source_url'] == 'https://www.wikidata.org/wiki/Q1'
    assert out['wd:Q2']['type'] == 'Lava tube' and out['wd:Q2']['name'] == 'Tube de lave'


def test_parse_osm_qlever_and_overpass():
    head = 'o,c,' + ','.join('t_' + k.replace(':', '_') for k in ci.OSM_TAGS)
    def line(o, c, **tags):
        return f'{o},{c},' + ','.join(tags.get(k.replace(':', '_'), '') for k in ci.OSM_TAGS)
    data = '\n'.join([head, line('https://www.openstreetmap.org/node/5', 'POINT(14.5 49.9)', natural='cave_entrance', name='Hole', access='no'),
                      line('https://www.openstreetmap.org/way/6', 'POINT(8.3 47.0)', railway='abandoned', tunnel='yes')]).encode()
    rows = list(ci.parse_osm_qlever(data))
    a = ci.osm_record(*rows[0], 'cave_entrance', DAY)
    assert (a['id'], a['type'], a['access'], a['name']) == ('osm:node/5', 'Cave', 'Closed', 'Hole')
    b = ci.osm_record(*rows[1], 'abandoned_rail_tunnel', DAY)
    assert (b['type'], b['kind']) == ('Tunnel', 'abandoned railway tunnel')
    op = json.dumps({'elements': [{'type': 'node', 'id': 7, 'lat': 1.0, 'lon': 2.0, 'tags': {'man_made': 'adit', 'access': 'private'}},
                                  {'type': 'way', 'id': 8, 'center': {'lat': 3.0, 'lon': 4.0}, 'tags': {'military': 'bunker', 'location': 'underground'}}]})
    c, d = list(ci.parse_overpass(op.encode()))
    assert ci.osm_record(*c, 'adit', DAY)['access'] == 'Permission'
    assert ci.osm_record(*d, 'underground_bunker', DAY)['kind'] == 'underground bunker'
    q = ci.overpass_query((0, 0, 10, 10))
    assert 'out center tags' in q and 'way["railway"="abandoned"]["tunnel"="yes"](0,0,10,10)' in q and 'node["railway"' not in q
    assert ci.osm_selector_for('node', {'natural': 'cave_entrance'}) == 'cave_entrance'
    assert ci.osm_selector_for('relation', {'railway': 'abandoned', 'tunnel': 'yes'}) is None
    assert ci.osm_selector_for('way', {'military': 'bunker', 'location': 'underground'}) == 'underground_bunker'
    assert len(list(ci.tiles((-10, 0, 10, 10), 10))) == 2


def test_parse_mrds():
    text = ('dep_id,url,mrds_id,site_name,latitude,longitude,country,state,county,commod1,commod2,commod3,oper_type,dev_stat,work_type,prod_yrs\n'
            '1,https://mrdata.usgs.gov/mrds/show-mrds.php?dep_id=1,X,Lost Adit,39.7,-106.2,United States,Colorado,Eagle,Gold,,,Underground,Past Producer,,\n'
            '2,,X,Gravel,39.7,-106.2,United States,Colorado,Eagle,Sand,,,Surface,Producer,,\n'
            '3,,X,Showing,39.7,-106.2,United States,Colorado,Eagle,Lead,,,Unknown,Occurrence,,\n')
    out = list(ci.parse_mrds(io.StringIO(text), DAY))
    assert [r['id'] for r in out] == ['mrds:1']
    assert out[0]['kind'] == 'underground mine' and 'Gold' in out[0]['description'] and out[0]['region'] == 'Eagle, Colorado'


def test_parse_usmin_nps_nrcan_vic_gsi():
    u = ci.usmin_record({'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [-110.0, 35.0]},
                         'properties': {'OBJECTID': 9, 'Ftr_Type': 'Adit', 'State': 'Arizona', 'Topo_Name': 'Test', 'Topo_Scale': 24000}}, DAY)
    assert u['id'] == 'usmin:9' and u['kind'] == 'adit' and u['lat'] == 35.0
    assert ci.usmin_record({'geometry': {'type': 'Point', 'coordinates': [0, 1]}, 'properties': {'Ftr_Type': 'Gravel Pit'}}, DAY) is None
    n = ci.nps_record({'geometry': {'type': 'Point', 'coordinates': [-86.1, 37.2]},
                       'properties': {'GEOMETRYID': 'abc', 'POINAME': 'Historic Entrance', 'POITYPE': 'Cave Entrance', 'UNITCODE': 'MACA'}}, DAY)
    assert n['type'] == 'Cave' and n['source_url'] == 'https://www.nps.gov/maca/'
    c = ci.nrcan_record({'OID': '1', 'Lat_DD': '54.6', 'Long_DD': '-102.1', 'Name': 'Bearcat', 'Mine_Type': 'Shaft', 'Jurisdiction': 'SK', 'URL': 'NULL'}, DAY)
    assert c['kind'] == 'mine shaft' and c['region'] == 'SK'
    v = ci.vic_record({'id': 'shaft.1', 'geometry': {'type': 'Point', 'coordinates': [144.0, -37.0]}, 'properties': {'name': 'Old Shaft', 'depth_m': 30}}, DAY)
    assert v['lat'] == -37.0 and 'depth 30 m' in v['description']
    g = ci.gsi_record({'properties': {'KARST_TYPE': 'Cave', 'KARST40KID': 'K1', 'X_ITM': 516768.842, 'Y_ITM': 762421.289, 'COUNTY': 'Mayo'}}, DAY)
    assert abs(g['lat'] - 53.605) < 0.01 and abs(g['lng'] + 9.258) < 0.01


def test_parse_brgm_and_projection():
    lat, lng = ci.lambert2e_to_wgs84(401339, 2468505)  # BNOAA0002326, Géorisques API gives 49.183384,-0.386986
    assert abs(lat - 49.183384) < 1e-5 and abs(lng + 0.386986) < 1e-5
    head = 'id;numCavite;natureCavite;typeCavite;nomCavite;statut;confidentialite;positionnement;precisionXY;xouvl2e;youvl2e;numInsee\n'
    text = '﻿' + head + ('"1";"A1";"x";"naturelle";"Trou";"ouvert";"public";"précis";"10";"401339";"2468505";"14118"\n'
                             '"2";"A2";"x";"carrière";"C";"abandon";"public";"centroide de commune";"1000";"393356";"2480330";"14008"\n'
                             '"3";"A3";"x";"carrière";"D";"abandon";"confidentiel";"précis";"10";"393356";"2480330";"14008"\n')
    out = list(ci.parse_brgm(text, DAY))
    assert [r['id'] for r in out] == ['brgm:A1'] and out[0]['type'] == 'Cave'


# ------------------------------------------------------------ store + API

def test_upsert_idempotent_and_dedupe(app):
    load(app, [rec('Q1', 37.0, -86.0, 'Bat Cave', 'Cave', 'wikidata'), rec('node/1', 37.0004, -86.0, 'Bat Cave', 'Cave', 'osm'),
               rec('node/2', 37.0004, -86.0, 'Other Hole', 'Cave', 'osm'), rec('node/3', 37.1, -86.0, 'Bat Cave', 'Cave', 'osm')])
    load(app, [rec('Q1', 37.0, -86.0, 'Bat Cave', 'Cave', 'wikidata')])
    with catalog.connect(app.state.catalog_path) as db:
        assert db.execute('SELECT COUNT(*) FROM catalog').fetchone()[0] == 4
        assert db.execute("SELECT dup_of FROM catalog WHERE id='osm:node/1'").fetchone()[0] == 'wikidata:Q1'
        assert db.execute("SELECT dup_of FROM catalog WHERE id='osm:node/3'").fetchone()[0] is None  # 11 km away
        extra = json.loads(db.execute("SELECT extra FROM catalog WHERE id='wikidata:Q1'").fetchone()[0])
        assert extra['same_as'] == ['osm:node/1']
    c = TestClient(app, headers={'Origin': ORIGIN})
    ids = {i['id'] for i in c.get('/api/catalog?bbox=-87,36,-85,38&zoom=10').json()['items']}
    assert ids == {'wikidata:Q1', 'osm:node/2', 'osm:node/3'}
    src = c.get('/api/catalog/sources').json()['sources']
    osm = next(s for s in src if s['source'] == 'osm')
    assert osm['count'] == 2 and osm['license'] == 'ODbL 1.0' and 'OpenStreetMap contributors' in osm['attribution']


def test_overview_counts_complete_cells_with_filters(app):
    load(app, [rec(101, 34.05, -106.4, access='Unknown'), rec(102, 34.15, -106.3, access='Closed'),
               rec(103, 35.45, -105.05, access='Unknown')])
    client = TestClient(app)
    def cells(z, bbox, access=''):
        response = client.get('/api/catalog', params={'overview': True, 'zoom': z, 'bbox': bbox, 'access': access})
        assert response.status_code == 200
        return response.json()['clusters']
    assert [c['count'] for c in cells(5, '-106.51,34.01,-106.49,34.02')] == [3]
    assert [c['count'] for c in cells(5, '-106.51,34.01,-106.49,34.02', 'Unknown')] == [2]
    assert sorted(c['count'] for c in cells(6, '-106.874,33.751,-104.063,36.561')) == [1, 2]


def test_overview_points_use_real_locations_and_keep_weights(app):
    load(app, [rec(201, 34.051, -106.41, name='Mesa One', access='Unknown'),
               rec(202, 34.0515, -106.4105, name='Mesa Two', access='Unknown'),
               rec(203, 39.25, -79.6, name='Eastern Cave', typ='Cave', access='Closed')])
    client = TestClient(app)
    response = client.get('/api/catalog-overview')
    assert response.status_code == 200
    points = response.json()['points']
    assert sum(p[2] for p in points) == 3
    assert all((lat, lng) in {(34.051, -106.41), (34.0515, -106.4105), (39.25, -79.6)}
               for lat, lng, count in points)
    assert client.get('/api/catalog-overview?types=Cave&access=Closed').json()['points'] == [[39.25, -79.6, 1]]


def test_bbox_items_vs_clusters_and_types(app):
    many = [rec(i, 40 + (i % 50) * 0.01, -110 + (i // 50) * 0.01) for i in range(1600)]
    load(app, many + [rec('surface', 40.1, -109.9, 'Cave Road Ruins', 'Heritage site', 'osm', kind='ruins'), rec('c1', 40.2, -109.9, 'Lonely Cave', 'Cave', 'osm', kind='cave entrance')])
    c = TestClient(app)
    r = c.get('/api/catalog?bbox=-111,39,-109,41&zoom=9').json()
    assert 'clusters' in r and r['total'] == 1601 and sum(k['count'] for k in r['clusters']) == 1601
    r = c.get('/api/catalog?bbox=-111,39,-109,41&zoom=3').json()   # precomputed grid path
    assert 'clusters' in r and r['total'] == 1601
    r = c.get('/api/catalog?bbox=-111,39,-109,41&zoom=9&types=Cave').json()
    assert [i['name'] for i in r['items']] == ['Lonely Cave'] and r['items'][0]['type'] == 'Cave'
    r = c.get('/api/catalog?bbox=-110.001,39.999,-109.985,40.1&zoom=14').json()
    assert 'items' in r and 0 < len(r['items']) <= catalog.MAX_ITEMS and r['items'][0]['name'] == 'Adit'  # unnamed -> kind label
    r = c.get('/api/catalog?bbox=-180,-90,180,90&zoom=0').json()
    assert r['total'] == 1601


@pytest.mark.parametrize('q', ['bbox=1,2,3', 'bbox=a,b,c,d', 'bbox=10,0,5,5', 'bbox=0,0,1,1&zoom=99', 'bbox=0,0,1,1&zoom=x',
                               'bbox=0,0,1,1&types=Spaceship', 'bbox=0,-100,1,1', '', 'bbox=nan,0,1,1', 'q=' + 'x' * 101])
def test_malformed_requests(app, q):
    assert TestClient(app).get('/api/catalog?' + q).status_code == 422


def test_search(app):
    load(app, [rec('Q1', 37.0, -86.0, 'Mammoth Cave', 'Cave', 'wikidata'), rec('Q2', 10.0, 10.0, 'Grotte de Lascaux', 'Cave', 'wikidata'),
               rec(3, 40.0, -110.0, 'Mammoth Mine', 'Mine')])
    c = TestClient(app)
    names = {i['name'] for i in c.get('/api/catalog?q=mammoth').json()['items']}
    assert names == {'Mammoth Cave', 'Mammoth Mine'}
    assert [i['name'] for i in c.get('/api/catalog?q=mamm&types=Mine').json()['items']] == ['Mammoth Mine']
    assert c.get('/api/catalog?q=lascaux').json()['items'][0]['lat'] == 10.0
    assert c.get('/api/catalog?q="(*').status_code == 200


def test_search_ignores_apostrophes_and_plural_s(app):
    # Far apart so import dedupe keeps every spelling as its own record.
    load(app, [rec('node/1', 41.0, -122.0, "Pluto's Cave", 'Lava tube', 'osm'), rec('node/2', 42.0, -121.0, 'Pluto’s Cave', 'Lava tube', 'osm'),
               rec(5, 43.0, -120.0, 'Plutos Cave', 'Lava tube'), rec(6, 44.0, -119.0, 'Pluto Mine', 'Mine')])
    c = TestClient(app)
    ids = lambda q: {i['id'] for i in c.get('/api/catalog', params={'q': q}).json()['items']}
    caves = {'osm:node/1', 'osm:node/2', 'mrds:5'}
    for q in ('Plutos Cave', "Pluto's cave", 'pluto’s cave', 'PLUTOS'):
        assert caves <= ids(q), q
    assert ids('Pluto') == caves | {'mrds:6'}
    assert ids('Plutos Cave') == caves


def test_detail_and_adopt(app):
    load(app, [rec('Q1', 37.0, -86.0, 'Mammoth Cave', 'Cave', 'wikidata', access='Tour', description='cave system', country='United States')])
    anon = TestClient(app, headers={'Origin': ORIGIN})
    d = anon.get('/api/catalog/wikidata:Q1').json()['record']
    assert d['license'] == 'CC0 1.0' and d['attribution'] and d['source_url'] == 'https://example.org/Q1' and d['retrieved'] == DAY
    assert anon.get('/api/catalog/nope:1').status_code == 404
    assert anon.post('/api/catalog/wikidata:Q1/adopt').status_code == 401
    a = TestClient(app, headers={'Origin': ORIGIN}); register(a)
    r1 = a.post('/api/catalog/wikidata:Q1/adopt'); r2 = a.post('/api/catalog/wikidata:Q1/adopt')
    assert r1.status_code == r2.status_code == 200 and r1.json()['place_id'] == r2.json()['place_id']
    assert r1.json()['created'] and not r2.json()['created']
    pid = r1.json()['place_id']
    b = TestClient(app, headers={'Origin': ORIGIN}); register(b, 'bob@example.com')
    assert b.post('/api/catalog/wikidata:Q1/adopt').json()['place_id'] == pid
    places = {p['id']: p for p in anon.get('/api/places').json()['places']}
    p = places[pid]
    assert p['owner_id'] is None and p['status'] == 'public' and p['access'] == 'Tour' and p['type'] == 'Cave'
    assert p['rules'] == catalog.RULES and p['sensitive'] is False and p['precision'] == 'exact' and 'permission' not in p
    with app.state.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM audit WHERE action='adopt' AND place_id=?", (pid,)).fetchone()[0] == 1
        doc = json.loads(db.execute('SELECT document FROM places WHERE id=?', (pid,)).fetchone()[0])
        assert doc['permission'].startswith('Imported from Wikidata under CC0 1.0')
    assert anon.get('/api/catalog/wikidata:Q1').json()['record']['place_id'] == pid
    assert a.put('/api/saves/' + pid, json={'saved': True}).status_code == 200


def test_osm_ids_with_slash_route(app):
    load(app, [rec('node/42', 1.0, 1.0, 'Slash', 'Cave', 'osm')])
    a = TestClient(app, headers={'Origin': ORIGIN}); register(a)
    assert a.get('/api/catalog/osm:node%2F42').json()['record']['name'] == 'Slash'
    assert a.post('/api/catalog/osm:node/42/adopt').status_code == 200


# ------------------------------------------------------------ highlights

def test_media_normalization():
    assert catalog.media({'wikipedia': 'https://en.wikipedia.org/wiki/Mammoth_Cave'}) == ('', 'https://en.wikipedia.org/wiki/Mammoth_Cave')
    assert catalog.media({'osm_tags': {'wikimedia_commons': 'File:Big_Room.jpg'}, 'wikipedia': 'en:Natural Bridge'}) == \
        ('Big Room.jpg', 'https://en.wikipedia.org/wiki/Natural_Bridge')
    assert catalog.media({'osm_tags': {'image': 'https://example.com/x.jpg'}, 'wikipedia': 'not a link'}) == ('', '')


def test_osm_surface_spots_need_names():
    assert ci.osm_record('node', 1, 37.7, -79.4, {'waterway': 'waterfall'}, 'waterfall', DAY) is None
    fall = ci.osm_record('node', 2, 37.7, -79.4, {'waterway': 'waterfall', 'name': 'Panther Falls'}, 'waterfall', DAY)
    assert (fall['type'], fall['kind']) == ('Other', 'waterfall')
    bunker = ci.osm_record('way', 3, 50.0, 4.0, {'military': 'bunker', 'bunker_type': 'pillbox'}, 'bunker', DAY)
    assert (bunker['type'], bunker['kind']) == ('Other', 'bunker (pillbox)')
    assert ci.osm_selector_for('node', {'military': 'bunker', 'location': 'underground'}) == 'underground_bunker'


def test_featured_ranks_documented_places_and_spreads(app):
    load(app, [
        rec(1, 37.18, -86.1, 'Mammoth Cave', 'Cave', 'wikidata', kind='show cave', access='Tour',
            extra={'commons_image': 'Mammoth Cave.jpg', 'wikipedia': 'https://en.wikipedia.org/wiki/Mammoth_Cave'}),
        rec(2, 37.185, -86.105, 'Nearby Pit', 'Cave', 'wikidata', kind='cave', extra={'commons_image': 'Pit.jpg'}),
        rec(3, 37.5, -86.5, 'Old Adit', 'Mine', 'mrds'),                       # nothing to show: not featured
        rec(5, 37.7, -86.7, 'Quiet Falls', 'Other', 'osm', kind='waterfall'),   # surface-only, even when zoomed in
        rec(4, 37.9, -85.5, '', 'Cave', 'wikidata', extra={'commons_image': 'Unnamed.jpg'}),  # unnamed: not featured
    ])
    with TestClient(app) as c:
        r = c.get('/api/catalog/featured', params={'bbox': '-87,37,-85,38', 'zoom': '6'})
        assert r.status_code == 200, r.text
        items = r.json()['items']
        assert [i['name'] for i in items] == ['Mammoth Cave']   # the pit shares its map cell
        assert items[0]['image'] == 'Mammoth Cave.jpg' and items[0]['wiki'].startswith('https://en.wikipedia.org/')
        r = c.get('/api/catalog/featured', params={'bbox': '-86.2,37.1,-86.0,37.3', 'zoom': '16'})
        assert {i['name'] for i in r.json()['items']} == {'Mammoth Cave', 'Nearby Pit'}
        r = c.get('/api/catalog/featured', params={'bbox': '-86.8,37.6,-86.6,37.8', 'zoom': '11'})
        assert r.json()['items'] == []
        assert c.get('/api/catalog/featured', params={'bbox': '-86.8,37.6,-86.6,37.8', 'zoom': '6'}).json()['items'] == []
        assert c.get('/api/catalog/featured', params={'bbox': 'x'}).status_code == 422
        detail = c.get('/api/catalog/wikidata:1').json()['record']
        assert detail['image'] == 'Mammoth Cave.jpg'


def test_surface_records_excluded_across_map_and_existing_install(app):
    records = [('Cave', 'cave entrance'), ('Other', 'underground bunker (pillbox)'), ('Other', 'sinkhole'),
               ('Mine', 'adit (historic)'), ('Heritage site', 'souterrain'), ('Other', 'waterfall'),
               ('Heritage site', 'ruins'), ('Other', 'bunker (pillbox)'), ('Mine', 'mine')]
    load(app, [rec(i, 30.2 + i / 1000, -97.8, 'Barton ' + kind, typ, 'osm', kind=kind)
               for i, (typ, kind) in enumerate(records)])
    path = app.state.catalog_path
    with catalog.connect(path) as db:
        db.execute('PRAGMA user_version=0')
        db.execute('UPDATE catalog_grid SET count=999')
        db.execute('UPDATE catalog_sources SET count=999')
    catalog.init(path)
    catalog.init(path)
    with catalog.connect(path) as db:
        assert db.execute('SELECT sum(count) FROM catalog_grid WHERE zoom=0').fetchone()[0] == 5
        assert db.execute('SELECT count(*) FROM catalog').fetchone()[0] == 9
    c = TestClient(app)
    want = {kind for _, kind in records[:5]}
    for query in ('?bbox=-98,30,-97,31&zoom=15', '?q=Barton'):
        assert {r['kind'] for r in c.get('/api/catalog' + query).json()['items']} == want
    assert c.get('/api/catalog/sources').json()['total'] == 5
    assert c.get('/api/catalog/osm:5').json()['record']['source_url']
