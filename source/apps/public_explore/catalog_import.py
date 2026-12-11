"""Import open underground-place datasets into the Terra catalog.

    python catalog_import.py --source wikidata|osm|mrds|usmin|nps|brgm|all [--region us|europe|world|W,S,E,N]

Writes <data dir>/catalog.sqlite3 (data dir = --data or $TERRA_DATA) and caches raw
downloads gzip-compressed under <data dir>/catalog-raw/. Re-running is idempotent:
records are upserted by source id and a full re-import of a source prunes rows the
source no longer has (rows adopted into the places table are kept).
See docs/34-open-underground-sources.md for licenses and source choices.
"""
import argparse
import csv
import gzip
import http.client
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog  # noqa: E402

UA = 'Terra-catalog/0.1 (contact: cherkaibohdan on GitHub)'
REGIONS = {'world': (-180, -90, 180, 90), 'us': (-180, 15, -60, 72), 'europe': (-32, 34, 45, 72)}
csv.field_size_limit(10_000_000)


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


# ---------------------------------------------------------------- HTTP + cache

def fetch(url, data=None, headers=None, retries=5, timeout=300):
    """GET/POST with polite User-Agent and exponential backoff; returns bytes."""
    hdrs = {'User-Agent': UA, 'Accept-Encoding': 'gzip', **(headers or {})}
    delay = 5
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return gzip.decompress(raw) if r.headers.get('Content-Encoding') == 'gzip' else raw
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == retries - 1: raise
            wait = int(exc.headers.get('Retry-After') or 0) or delay
            log(f'  HTTP {exc.code}; retry in {wait}s')
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            if attempt == retries - 1: raise
            wait = delay
            log(f'  {exc}; retry in {wait}s')
        time.sleep(min(wait, 300))
        delay *= 2


def cached(raw_dir, name, producer, refresh=False):
    """Return bytes from <raw_dir>/<name>.gz, producing (downloading) it if missing."""
    path = Path(raw_dir) / (name + '.gz')
    if path.exists() and not refresh:
        return gzip.decompress(path.read_bytes())
    data = producer()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(gzip.compress(data, 6))
    tmp.replace(path)
    return data


def download_file(raw_dir, name, url, refresh=False):
    """Stream a (large) file to <raw_dir>/<name> without holding it in memory."""
    path = Path(raw_dir) / name
    if path.exists() and not refresh: return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.part')
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=600) as r, open(tmp, 'wb') as out:
                while chunk := r.read(1 << 20): out.write(chunk)
            tmp.replace(path)
            return path
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            if attempt == 4: raise
            log(f'  download failed ({exc}); retrying'); time.sleep(10 * 2 ** attempt)


def sparql_csv(endpoint, query):
    data = urllib.parse.urlencode({'query': query}).encode()
    return fetch(endpoint, data=data, headers={'Accept': 'text/csv', 'Content-Type': 'application/x-www-form-urlencoded'})


def in_box(lat, lng, box):
    w, s, e, n = box
    return s <= lat <= n and w <= lng <= e


# ---------------------------------------------------------------- Wikidata

QLEVER_WIKIDATA = 'https://qlever.dev/api/wikidata'
WDQS = 'https://query.wikidata.org/sparql'
WD_PREFIX = '''PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
'''
# group -> (class pattern, type, default kind)
WD_GROUPS = {
    'cave': ('?class wdt:P279* wd:Q35509 .', 'Cave', 'cave'),
    'lava_tube': ('VALUES ?root { wd:Q27919 wd:Q58214675 } ?class wdt:P279* ?root .', 'Lava tube', 'lava tube'),
    'mine': ('?class wdt:P279* wd:Q820477 .', 'Mine', 'mine'),
    'workings': ('VALUES ?root { wd:Q58917 wd:Q556186 wd:Q27891167 } ?class wdt:P279* ?root .', 'Mine', 'mine working'),
    'catacomb': ('?class wdt:P279* wd:Q172896 .', 'Catacomb', 'catacombs'),
    'heritage': ('VALUES ?root { wd:Q137937 wd:Q1348073 wd:Q665247 } ?class wdt:P279* ?root .', 'Heritage site', 'underground heritage'),
    'shelter': ('VALUES ?root { wd:Q27678942 wd:Q389959 wd:Q1686959 } ?class wdt:P279* ?root .', 'Other', 'underground shelter'),
    'cistern': ('?class wdt:P279* wd:Q838858 .', 'Other', 'cistern'),
    'qanat': ('?class wdt:P279* wd:Q459297 .', 'Tunnel', 'qanat'),
    'karst_water': ('VALUES ?root { wd:Q334743 wd:Q7180402 wd:Q1048337 } ?class wdt:P279* ?root .', 'Cave', 'cenote'),
    'sinkhole': ('?class wdt:P279* wd:Q12807180 .', 'Other', 'sinkhole'),
    'ghost_station': ('?class wdt:P279* wd:Q168565 .', 'Tunnel', 'ghost station'),
    'disused_tunnel': ('?class wdt:P279* wd:Q44377 . ?item wdt:P5817 ?state . VALUES ?state { wd:Q11639308 wd:Q63065035 wd:Q104664889 wd:Q56651571 wd:Q357685 wd:Q55570340 }', 'Tunnel', 'disused tunnel'),
}
# Subclasses that are not underground places (shrines, replicas, quarries, surface mines). An item is
# skipped when every matching class is excluded. (Filtered here: QLever mishandles FILTER NOT IN.)
WD_EXCLUDE = {'Q1433032', 'Q13093353', 'Q112911410', 'Q605981', 'Q124623833',
              'Q188040', 'Q113594123', 'Q113681824', 'Q504874', 'Q15115254', 'Q16764598', 'Q1697420', 'Q901497', 'Q2073304', 'Q1068379',
              'Q12029081', 'Q208820'}   # fountain basins and baptismal fonts were arriving as cisterns
WD_TOUR = {'Q2232001', 'Q1506469', 'Q106678683', 'Q28555351'}   # show cave, show mine, exhibition mine, adventure mine
WD_LAVA = {'Q27919', 'Q58214675'}
WD_KIND = {'Q2232001': 'show cave', 'Q27919': 'lava tube', 'Q1317637': 'ice cave', 'Q1149405': 'rock shelter', 'Q9334324': 'rock shelter',
           'Q1435994': 'pit cave', 'Q1052919': 'sea cave', 'Q11269813': 'cave with prehistoric art', 'Q1506469': 'show mine',
           'Q42412840': 'abandoned mine', 'Q4232315': 'underground mine', 'Q140463560': 'underground quarry', 'Q58917': 'adit',
           'Q556186': 'mine shaft', 'Q27891167': 'adit', 'Q172896': 'catacombs', 'Q137937': 'souterrain', 'Q1348073': 'underground city',
           'Q27678942': 'deep bunker', 'Q665247': 'hypogeum', 'Q389959': 'air-raid shelter', 'Q959309': 'coal mine', 'Q40551': 'salt mine', 'Q459297': 'qanat',
           'Q334743': 'cenote', 'Q7180402': 'blue hole', 'Q1048337': 'underground lake', 'Q12807180': 'sinkhole', 'Q168565': 'ghost station'}


WD_LANGS = ('en', 'mul', 'fr', 'de', 'es', 'it', 'pt', 'pl', 'cs', 'ru', 'ja', 'zh')


def wikidata_query(group):
    """QLever-friendly query (language-tagged predicates, no GROUP BY); rows are merged per item in Python."""
    pattern = WD_GROUPS[group][0]
    labels = ' '.join(f'OPTIONAL {{ ?item @{l}@rdfs:label ?l_{l} }}' for l in WD_LANGS)
    return WD_PREFIX + f'''SELECT ?item ?coord ?class ?classLabel ?desc ?country ?image ?article {' '.join('?l_' + l for l in WD_LANGS)} WHERE {{
  ?item wdt:P31 ?class . {pattern}
  ?item wdt:P625 ?coord .
  {labels}
  OPTIONAL {{ ?item @en@schema:description ?desc }}
  OPTIONAL {{ ?class @en@rdfs:label ?classLabel }}
  OPTIONAL {{ ?item wdt:P17 ?c . ?c @en@rdfs:label ?country }}
  OPTIONAL {{ ?item wdt:P18 ?image }}
  OPTIONAL {{ ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> }}
}}'''


def merge_wikidata_rows(rows):
    items = {}
    for row in rows:
        it = items.get(row['item'])
        if it is None:
            it = items[row['item']] = dict(row, classes=set(), class_labels={})
        if row.get('class'):
            it['classes'].add(row['class']); it['class_labels'][row['class'].rsplit('/', 1)[-1]] = row.get('classLabel') or ''
        for k, v in row.items():
            if v and not it.get(k): it[k] = v
    for it in items.values():
        it['label'] = next((it.get('l_' + l) for l in WD_LANGS if it.get('l_' + l)), '')
        it['classes'] = ' '.join(sorted(it['classes']))
        yield it


POINT = re.compile(r'Point\(\s*(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s*\)', re.I)


def parse_wikidata(csv_bytes, group, retrieved):
    _, typ, default_kind = WD_GROUPS[group]
    for row in merge_wikidata_rows(csv.DictReader(io.StringIO(csv_bytes.decode('utf-8')))):
        qid = row['item'].rsplit('/', 1)[-1]
        m = POINT.search(row.get('coord') or '')
        if not qid.startswith('Q') or not m: continue
        if (row.get('coord') or '').lstrip().startswith('<'):  # coordinates on another globe (Moon, Mars)
            continue
        classes = {c.rsplit('/', 1)[-1] for c in (row.get('classes') or '').split()}
        if classes and classes <= WD_EXCLUDE: continue
        t = 'Lava tube' if classes & WD_LAVA else typ
        kind = next((WD_KIND[c] for c in sorted(classes) if c in WD_KIND), None) \
            or next((v for v in row['class_labels'].values() if v), default_kind)
        image = (row.get('image') or '')
        yield {'id': 'wd:' + qid, 'name': row.get('label') or '', 'type': t, 'kind': kind,
               'lat': float(m.group(2)), 'lng': float(m.group(1)), 'country': row.get('country') or '',
               'description': row.get('desc') or '', 'access': 'Tour' if classes & WD_TOUR else 'Unknown',
               'source': 'wikidata', 'source_url': 'https://www.wikidata.org/wiki/' + qid, 'retrieved': retrieved,
               'extra': {'wikipedia': row.get('article') or '', 'commons_image': urllib.parse.unquote(image.rsplit('/', 1)[-1]) if image else '',
                         'wikidata_classes': sorted(classes)}}


def import_wikidata(db, ctx):
    total = 0
    for group in WD_GROUPS:
        query = wikidata_query(group)
        def produce():
            try: return sparql_csv(QLEVER_WIKIDATA, query)
            except Exception as exc:  # QLever down: fall back to the official endpoint (slower, rate-limited)
                log(f'  QLever failed ({exc}); trying query.wikidata.org'); time.sleep(60)
                return sparql_csv(WDQS, query)
        data = cached(ctx['raw'] / 'wikidata', group + '.csv', produce, ctx['refresh'])
        recs = [r for r in parse_wikidata(data, group, ctx['retrieved']) if in_box(r['lat'], r['lng'], ctx['box'])]
        n = catalog.upsert(db, recs, ctx['run'])
        total += n
        log(f'  wikidata {group}: {n}')
    return total


# ---------------------------------------------------------------- OpenStreetMap

QLEVER_OSM = 'https://qlever.dev/api/osm-planet'
OVERPASS = 'https://overpass-api.de/api/interpreter'
OSM_TAGS = ['name', 'name:en', 'access', 'description', 'wikidata', 'wikipedia', 'image', 'wikimedia_commons', 'tourism', 'fee', 'highway', 'tunnel:name',
            'natural', 'man_made', 'historic', 'resource', 'ele', 'website', 'military', 'location', 'bunker_type', 'railway',
            'disused:man_made', 'abandoned:man_made', 'tunnel', 'waterway', 'leisure', 'ruins', 'start_date', 'end_date', 'operator', 'cave:ref']
# name -> (list of (key, value) tags that must all match, way-only?)
OSM_SELECTORS = {
    'cave_entrance': ([('natural', 'cave_entrance')], False),
    'adit': ([('man_made', 'adit')], False),
    'mineshaft': ([('man_made', 'mineshaft')], False),
    'historic_mine': ([('historic', 'mine')], False),
    'historic_mine_shaft': ([('historic', 'mine_shaft')], False),
    'historic_mine_adit': ([('historic', 'mine_adit')], False),
    'disused_adit': ([('disused:man_made', 'adit')], False),
    'abandoned_adit': ([('abandoned:man_made', 'adit')], False),
    'disused_mineshaft': ([('disused:man_made', 'mineshaft')], False),
    'abandoned_mineshaft': ([('abandoned:man_made', 'mineshaft')], False),
    'underground_bunker': ([('military', 'bunker'), ('location', 'underground')], False),
    'abandoned_rail_tunnel': ([('railway', 'abandoned'), ('tunnel', 'yes')], True),
    'disused_rail_tunnel': ([('railway', 'disused'), ('tunnel', 'yes')], True),
    # Surface spots explorers look for alongside the underground: hideouts, ruins, karst and water features.
    'bunker': ([('military', 'bunker')], False),
    'sinkhole': ([('natural', 'sinkhole')], False),
    'natural_arch': ([('natural', 'arch')], False),
    'waterfall': ([('waterway', 'waterfall')], False),
    'swimming_hole': ([('leisure', 'swimming_area')], False),
    'ruins': ([('historic', 'ruins')], False),
    'kiln': ([('man_made', 'kiln')], False),
}
# Common, mostly unremarkable features: only named ones make the catalog.
OSM_NAMED_ONLY = {'sinkhole', 'natural_arch', 'waterfall', 'swimming_hole', 'ruins', 'kiln'}
OSM_SURFACE = {'bunker': ('Other', 'bunker'), 'sinkhole': ('Other', 'sinkhole'), 'natural_arch': ('Other', 'natural arch'),
               'waterfall': ('Other', 'waterfall'), 'swimming_hole': ('Other', 'swimming hole'),
               'ruins': ('Heritage site', 'ruins'), 'kiln': ('Heritage site', 'historic kiln')}


def osm_qlever_query(selector):
    tags, ways = OSM_SELECTORS[selector]
    key = lambda k: f'<https://www.openstreetmap.org/wiki/Key:{k}>'
    var = lambda k: '?t_' + re.sub(r'\W', '_', k)
    where = ' '.join(f'?o {key(k)} "{v}" .' for k, v in tags)
    if selector in OSM_NAMED_ONLY: where += f' ?o {key("name")} {var("name")} .'
    opts = ' '.join(f'OPTIONAL {{ ?o {key(k)} {var(k)} }}' for k in OSM_TAGS)
    way = '?o a <https://www.openstreetmap.org/way> .' if ways else ''
    # Raw WKT, not geof:centroid: server-side centroids made the query ~100x slower.
    return f'''PREFIX geo: <http://www.opengis.net/ont/geosparql#>
SELECT ?o ?wkt {' '.join(var(k) for k in OSM_TAGS)} WHERE {{
 {where} {way} ?o geo:hasGeometry/geo:asWKT ?wkt . {opts} }}'''


def wkt_center(wkt):
    """(lat, lng) for a WKT geometry: the point, the middle vertex of a line, else the vertex mean."""
    pts = [(float(y), float(x)) for x, y in re.findall(r'(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)', wkt)]
    if not pts: return None
    if wkt.lstrip().upper().startswith('LINESTRING'): return pts[len(pts) // 2]
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def parse_osm_qlever(csv_bytes):
    """QLever CSV -> (osm_type, osm_id, lat, lng, tags)."""
    for row in csv.DictReader(io.StringIO(csv_bytes.decode('utf-8'))):
        m = re.search(r'openstreetmap\.org/(node|way|relation)/(\d+)', row.get('o') or '')
        c = wkt_center(row.get('wkt') or row.get('c') or '')
        if not m or not c: continue
        tags = {k: row.get('t_' + re.sub(r'\W', '_', k)) for k in OSM_TAGS}
        yield m.group(1), int(m.group(2)), c[0], c[1], {k: v for k, v in tags.items() if v}


def parse_overpass(json_bytes):
    """Overpass JSON (out center tags) -> (osm_type, osm_id, lat, lng, tags)."""
    for el in json.loads(json_bytes).get('elements', []):
        lat = el.get('lat', (el.get('center') or {}).get('lat'))
        lng = el.get('lon', (el.get('center') or {}).get('lon'))
        if lat is None or lng is None: continue
        yield el['type'], el['id'], lat, lng, {k: v for k, v in (el.get('tags') or {}).items() if k in OSM_TAGS}


def osm_record(osm_type, osm_id, lat, lng, tags, selector, retrieved):
    natural, mm, hist = tags.get('natural'), tags.get('man_made'), tags.get('historic')
    access_tag = (tags.get('access') or '').lower()
    access = {'no': 'Closed', 'private': 'Permission', 'customers': 'Permission', 'permit': 'Permit', 'destination': 'Permission'}.get(access_tag, 'Unknown')
    disused = tags.get('disused:man_made') or tags.get('abandoned:man_made')
    if selector in OSM_SURFACE:
        if selector in OSM_NAMED_ONLY and not (tags.get('name') or tags.get('name:en')): return None
        typ, kind = OSM_SURFACE[selector]
        if selector == 'bunker' and tags.get('bunker_type'): kind += f" ({tags['bunker_type'].replace('_', ' ')})"
    elif selector.endswith('rail_tunnel'):
        # Former rail alignments can now carry ordinary pedestrian underpasses.
        name = (tags.get('name:en') or tags.get('name') or '').lower()
        if (tags.get('highway') in ('path', 'footway', 'cycleway') and 'underpass' in name
                and not any(tags.get(k) for k in ('historic', 'tourism', 'tunnel:name', 'wikidata', 'wikipedia'))):
            return None
        typ, kind = 'Tunnel', ('abandoned' if tags.get('railway') == 'abandoned' else 'disused') + ' railway tunnel'
    elif selector == 'underground_bunker':
        typ, kind = 'Other', 'underground bunker' + (f" ({tags['bunker_type'].replace('_', ' ')})" if tags.get('bunker_type') else '')
    elif mm in ('adit', 'mineshaft') or hist in ('mine', 'mine_shaft', 'mine_adit') or disused:
        typ = 'Mine'
        kind = {'adit': 'adit', 'mineshaft': 'mineshaft'}.get(mm) or {'mine_shaft': 'mineshaft (historic)', 'mine_adit': 'adit (historic)', 'mine': 'historic mine'}.get(hist) \
            or (f"{disused} (disused)" if disused else 'mine')
    elif natural == 'cave_entrance':
        typ, kind = 'Cave', 'cave entrance'
        if tags.get('fee') == 'yes' and tags.get('tourism') == 'attraction' and access == 'Unknown':
            access, kind = 'Tour', 'show cave entrance'
    else:
        return None
    if access_tag == 'no' and typ == 'Cave' and tags.get('tourism'): access = 'Closed'
    return {'id': f'osm:{osm_type}/{osm_id}', 'name': tags.get('name') or tags.get('name:en') or '', 'type': typ, 'kind': kind,
            'lat': lat, 'lng': lng, 'description': tags.get('description') or '', 'access': access, 'source': 'osm',
            'source_url': f'https://www.openstreetmap.org/{osm_type}/{osm_id}', 'retrieved': retrieved,
            'extra': {'osm_tags': {k: v for k, v in tags.items() if k not in ('description',)}, 'wikidata': tags.get('wikidata', ''),
                      'wikipedia': tags.get('wikipedia', '')}}


class OverpassIncomplete(RuntimeError):
    pass


def overpass_query(box, selectors=None):
    """One Overpass query for all selectors in a tile; elements are classified afterwards by their tags."""
    w, s, e, n = box
    body = ''
    for name in (selectors or OSM_SELECTORS):
        tags, ways = OSM_SELECTORS[name]
        filt = ''.join(f'["{k}"="{v}"]' for k, v in tags)
        body += ''.join(f'{k}{filt}({s},{w},{n},{e});' for k in (['way'] if ways else ['node', 'way', 'relation']))
    return f'[out:json][timeout:900][maxsize:1073741824];({body});out center tags;'


def osm_selector_for(osm_type, tags):
    """Which selector an element matched (first match wins), or None."""
    for name, (want, ways) in OSM_SELECTORS.items():
        if (not ways or osm_type == 'way') and all(tags.get(k) == v for k, v in want): return name
    return None


def tiles(box, step):
    w, s, e, n = box
    y = s
    while y < n:
        x = w
        while x < e:
            yield (x, y, min(x + step, e), min(y + step, n)); x += step
        y += step


def import_osm(db, ctx):
    recs = {}
    if ctx['osm_backend'] == 'qlever':
        def rows():
            for selector in OSM_SELECTORS:
                data = cached(ctx['raw'] / 'osm', selector + '.csv', lambda: sparql_csv(QLEVER_OSM, osm_qlever_query(selector)), ctx['refresh'])
                yield from parse_osm_qlever(data)
    else:  # Overpass: one combined query per tile keeps the request count tiny (policy-friendly)
        def tile(t, depth=0):
            name = 'tile_' + '_'.join(f'{v:g}' for v in t) + '.json'
            log(f'  overpass tile {t}')
            def produce():
                data = fetch(OVERPASS, data=urllib.parse.urlencode({'data': overpass_query(t)}).encode(), timeout=1000)
                remark = json.loads(data).get('remark') or ''
                if 'error' in remark.lower(): raise OverpassIncomplete(remark)
                return data
            try:
                data = cached(ctx['raw'] / 'osm-overpass', name, produce, ctx['refresh'])
            except OverpassIncomplete as exc:   # server gave up on this tile: split it in four
                if depth >= 3: raise
                log(f'  tile incomplete ({exc}); splitting')
                for sub in tiles(t, (t[2] - t[0]) / 2):
                    yield from tile(sub, depth + 1)
                return
            yield from parse_overpass(data)
            time.sleep(5)
        def rows():
            for t in tiles(ctx['box'], ctx['osm_step']):
                yield from tile(t)
    for osm_type, osm_id, lat, lng, tags in rows():
        if not in_box(lat, lng, ctx['box']): continue
        selector = osm_selector_for(osm_type, tags)
        r = selector and osm_record(osm_type, osm_id, lat, lng, tags, selector, ctx['retrieved'])
        if r: recs[r['id']] = r
    by = {}
    for r in recs.values(): by[r['kind']] = by.get(r['kind'], 0) + 1
    log('  osm kinds: ' + ', '.join(f'{k} {v}' for k, v in sorted(by.items(), key=lambda x: -x[1])[:15]))
    return batched_upsert(db, recs.values(), ctx['run'], 'osm')


# ---------------------------------------------------------------- USGS MRDS

MRDS_URL = 'https://mrdata.usgs.gov/mrds/mrds-csv.zip'


def mrds_record(row, retrieved):
    oper, dev, work = row.get('oper_type') or '', row.get('dev_stat') or '', row.get('work_type') or ''
    underground = 'Underground' in oper or 'Underground' in work
    if not (underground or (oper == 'Unknown' and dev in ('Past Producer', 'Producer'))): return None
    if dev in ('Occurrence', 'Plant') and not underground: return None
    kind = {'Underground': 'underground mine', 'Surface-Underground': 'surface and underground mine'}.get(oper) \
        or ('underground workings' if underground else 'mine (operation type unknown)')
    commod = ', '.join(x for x in (row.get('commod1'), row.get('commod2'), row.get('commod3')) if x)
    desc = '; '.join(x for x in (dev, f'commodities: {commod}' if commod else '', f'operation: {oper}' if oper and oper != 'Unknown' else '',
                                 f'work type: {work}' if work and work != oper else '') if x)
    return {'id': 'mrds:' + row['dep_id'], 'name': row.get('site_name') or '', 'type': 'Mine', 'kind': kind,
            'lat': row.get('latitude'), 'lng': row.get('longitude'), 'country': row.get('country') or '',
            'region': ', '.join(x for x in (row.get('county'), row.get('state')) if x and x != 'NA'),
            'description': desc, 'source': 'mrds', 'retrieved': retrieved,
            'source_url': row.get('url') or f"https://mrdata.usgs.gov/mrds/show-mrds.php?dep_id={row['dep_id']}",
            'extra': {'mrds_id': row.get('mrds_id'), 'dev_stat': dev, 'oper_type': oper, 'commodities': commod,
                      'years': row.get('prod_yrs') or ''}}


def parse_mrds(text_stream, retrieved):
    for row in csv.DictReader(text_stream):
        if row.get('dep_id'):
            r = mrds_record(row, retrieved)
            if r: yield r


def import_mrds(db, ctx):
    path = download_file(ctx['raw'] / 'mrds', 'mrds-csv.zip', MRDS_URL, ctx['refresh'])
    with zipfile.ZipFile(path) as z, z.open('mrds.csv') as f:
        recs = (r for r in parse_mrds(io.TextIOWrapper(f, encoding='utf-8', errors='replace'), ctx['retrieved'])
                if in_box(float(r['lat'] or 0), float(r['lng'] or 0), ctx['box']))
        return batched_upsert(db, recs, ctx['run'], 'mrds')


def batched_upsert(db, recs, run, label, size=20000):
    total, batch = 0, []
    for r in recs:
        batch.append(r)
        if len(batch) >= size:
            total += catalog.upsert(db, batch, run); batch = []
    total += catalog.upsert(db, batch, run)
    log(f'  {label}: {total}')
    return total


# ---------------------------------------------------------------- ArcGIS REST helper

def arcgis_pages(raw_dir, name, layer_url, where, refresh, page=2000, out_fields='*', geojson=True):
    """Page through an ArcGIS FeatureServer/MapServer layer; yields feature dicts. Each page is cached."""
    offset = 0
    while True:
        params = {'where': where, 'outFields': out_fields, 'outSR': '4326', 'f': 'geojson' if geojson else 'json',
                  'resultOffset': offset, 'resultRecordCount': page, 'orderByFields': 'OBJECTID', 'returnGeometry': 'true'}
        url = layer_url + '/query?' + urllib.parse.urlencode(params)
        data = json.loads(cached(raw_dir, f'{name}_{offset:07d}.json', lambda: fetch(url), refresh))
        if 'error' in data: raise RuntimeError(f"{name}: {data['error']}")
        feats = data.get('features') or []
        yield from feats
        if len(feats) < page and not data.get('exceededTransferLimit') and not (data.get('properties') or {}).get('exceededTransferLimit'):
            return
        if not feats: return
        offset += len(feats)
        time.sleep(0.5)


def point_of(feature):
    g = feature.get('geometry') or {}
    if g.get('type') == 'Point': return g['coordinates'][1], g['coordinates'][0]
    if 'x' in g and 'y' in g: return g['y'], g['x']
    return None


# ---------------------------------------------------------------- USGS USMIN topo mine symbols

USMIN_LAYER = 'https://services.arcgis.com/v01gqwM5QqNysAAi/ArcGIS/rest/services/USGS_TopoMineSymbols_Consolidated/FeatureServer/1'
USMIN_TYPES = {'Adit': 'adit', 'Mine Shaft': 'mine shaft', 'Air Shaft': 'air shaft', 'Mine': 'mine', 'Glory Hole': 'glory hole'}


def usmin_record(feature, retrieved):
    p, pt = feature.get('properties') or feature.get('attributes') or {}, point_of(feature)
    kind = USMIN_TYPES.get(p.get('Ftr_Type'))
    if not kind or not pt: return None
    oid = p.get('OBJECTID') or feature.get('id')
    topo = ' '.join(str(x) for x in (p.get('Topo_Name'), p.get('Topo_Date'), f"1:{p['Topo_Scale']}" if p.get('Topo_Scale') else '') if x)
    desc = f"{p.get('Ftr_Type')} symbol on USGS topographic map" + (f' {topo}' if topo else '') + (f". {p['Remarks']}" if p.get('Remarks') else '')
    return {'id': f'usmin:{oid}', 'name': p.get('Ftr_Name') or '', 'type': 'Mine', 'kind': kind, 'lat': pt[0], 'lng': pt[1],
            'country': 'United States', 'region': ', '.join(x for x in (p.get('County'), p.get('State')) if x), 'description': desc,
            'source': 'usmin', 'retrieved': retrieved, 'source_url': f'{USMIN_LAYER}/{oid}',
            'extra': {'ftr_type': p.get('Ftr_Type'), 'topo_map': topo, 'note': 'USGS coded both mine tunnels and cave entrances as Adit symbols'}}


def import_usmin(db, ctx):
    where = "Ftr_Type IN ('Adit','Mine Shaft','Air Shaft','Mine','Glory Hole')"
    feats = arcgis_pages(ctx['raw'] / 'usmin', 'points', USMIN_LAYER, where, ctx['refresh'])
    recs = (r for r in (usmin_record(f, ctx['retrieved']) for f in feats) if r and in_box(r['lat'], r['lng'], ctx['box']))
    return batched_upsert(db, recs, ctx['run'], 'usmin')


# ---------------------------------------------------------------- NPS public POIs

NPS_LAYER = 'https://mapservices.nps.gov/arcgis/rest/services/NationalDatasets/NPS_Public_POIs_Geographic/FeatureServer/0'
NPS_TYPES = {'Cave Entrance': ('Cave', 'cave entrance'), 'Cave': ('Cave', 'cave'), 'Tunnel': ('Tunnel', 'tunnel'),
             'Mine': ('Mine', 'mine'), 'Historic Mine': ('Mine', 'historic mine'), 'Bunker': ('Other', 'bunker'),
             'Quarry (Mine)': ('Mine', 'quarry mine')}


def nps_record(feature, retrieved):
    p, pt = feature.get('properties') or feature.get('attributes') or {}, point_of(feature)
    t = NPS_TYPES.get(p.get('POITYPE'))
    if not t or not pt or not (p.get('POINAME') or '').strip(): return None
    gid = p.get('GEOMETRYID') or p.get('FEATUREID') or p.get('OBJECTID') or feature.get('id')
    unit = p.get('UNITNAME') or ''
    open_ = (p.get('OPENTOPUBLIC') or '').lower()
    return {'id': f'nps:{gid}', 'name': p['POINAME'], 'type': t[0], 'kind': t[1], 'lat': pt[0], 'lng': pt[1], 'country': 'United States',
            'region': unit, 'description': (p.get('NOTES') or '')[:1000],
            'access': 'Closed' if open_ in ('no', 'n') else 'Unknown', 'source': 'nps', 'retrieved': retrieved,
            'source_url': f"https://www.nps.gov/{p['UNITCODE'].lower()}/" if p.get('UNITCODE') else 'https://www.nps.gov/',
            'extra': {'nps_unit': p.get('UNITCODE'), 'poitype': p.get('POITYPE'), 'open_to_public': p.get('OPENTOPUBLIC'),
                      'nps_layer': NPS_LAYER}}


def import_nps(db, ctx):
    where = 'POITYPE IN (' + ','.join(f"'{t}'" for t in NPS_TYPES) + ')'
    feats = arcgis_pages(ctx['raw'] / 'nps', 'poi', NPS_LAYER, where, ctx['refresh'])
    recs = (r for r in (nps_record(f, ctx['retrieved']) for f in feats) if r and in_box(r['lat'], r['lng'], ctx['box']))
    return batched_upsert(db, recs, ctx['run'], 'nps')


# ---------------------------------------------------------------- projections (no pyproj dependency)

def _geodetic_to_ecef(lat, lng, a, f):
    e2 = f * (2 - f); la, lo = math.radians(lat), math.radians(lng)
    n = a / math.sqrt(1 - e2 * math.sin(la) ** 2)
    return n * math.cos(la) * math.cos(lo), n * math.cos(la) * math.sin(lo), n * (1 - e2) * math.sin(la)


def _ecef_to_geodetic(x, y, z, a, f):
    e2 = f * (2 - f); lo = math.atan2(y, x); p = math.hypot(x, y); la = math.atan2(z, p * (1 - e2))
    for _ in range(6):
        n = a / math.sqrt(1 - e2 * math.sin(la) ** 2); la = math.atan2(z + e2 * n * math.sin(la), p)
    return math.degrees(la), math.degrees(lo)


def lambert2e_to_wgs84(x, y):
    """NTF (Paris) / Lambert zone II étendu (EPSG:27572) -> WGS84, via the IGN 3-parameter NTF shift (~2 m)."""
    a, b = 6378249.2, 6356515.0
    e = math.sqrt(1 - (b / a) ** 2)
    n, c, xs, ys = 0.7289686274, 11745793.39, 600000.0, 8199695.768   # IGN constants for Lambert II étendu
    r = math.hypot(x - xs, y - ys); gamma = math.atan((x - xs) / (ys - y))
    lng = gamma / n + math.radians(2.33722917)
    latiso = -1 / n * math.log(abs(r / c))
    lat = 2 * math.atan(math.exp(latiso)) - math.pi / 2
    for _ in range(10):
        lat = 2 * math.atan(((1 + e * math.sin(lat)) / (1 - e * math.sin(lat))) ** (e / 2) * math.exp(latiso)) - math.pi / 2
    X, Y, Z = _geodetic_to_ecef(math.degrees(lat), math.degrees(lng), a, 1 - b / a)
    return _ecef_to_geodetic(X - 168, Y - 60, Z + 320, 6378137.0, 1 / 298.257223563)


def itm_to_wgs84(x, y):
    """Irish Transverse Mercator (EPSG:2157, GRS80 ~ WGS84 at map scale) -> lat, lng."""
    a, f = 6378137.0, 1 / 298.257222101
    k0, lat0, lng0, fe, fn = 0.99982, math.radians(53.5), math.radians(-8.0), 600000.0, 750000.0
    e2 = f * (2 - f); ep2 = e2 / (1 - e2)
    def m(phi):
        return a * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * phi - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * phi)
                    + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * phi) - (35 * e2 ** 3 / 3072) * math.sin(6 * phi))
    mu = (m(lat0) + (y - fn) / k0) / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu) \
        + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu)
    n1 = a / math.sqrt(1 - e2 * math.sin(p1) ** 2); t1 = math.tan(p1) ** 2; c1 = ep2 * math.cos(p1) ** 2
    r1 = a * (1 - e2) / (1 - e2 * math.sin(p1) ** 2) ** 1.5; d = (x - fe) / (n1 * k0)
    lat = p1 - (n1 * math.tan(p1) / r1) * (d ** 2 / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 ** 2 - 9 * ep2) * d ** 4 / 24
                                          + (61 + 90 * t1 + 298 * c1 + 45 * t1 ** 2 - 252 * ep2 - 3 * c1 ** 2) * d ** 6 / 720)
    lng = lng0 + (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 ** 2 + 8 * ep2 + 24 * t1 ** 2) * d ** 5 / 120) / math.cos(p1)
    return math.degrees(lat), math.degrees(lng)


# ---------------------------------------------------------------- BRGM BD Cavités (France)

BRGM_CSV = 'https://www.georisques.gouv.fr/webappReport/ws/cavites/departements/{}/fiches.csv'
BRGM_DEPTS = [f'{i:02d}' for i in range(1, 96) if i != 20] + ['2A', '2B', '971', '972', '973', '974', '976']
BRGM_TYPES = {'naturelle': ('Cave', 'natural cave'), 'carrière': ('Mine', 'underground quarry'), 'galerie': ('Tunnel', 'gallery'),
              'ouvrage civil': ('Other', 'civil underground works'), 'ouvrage militaire': ('Other', 'military underground works'),
              'cave': ('Other', 'cellar'), 'puits': ('Other', 'shaft or well'), 'indéterminé': ('Other', 'undetermined cavity')}


def brgm_record(row, retrieved):
    if (row.get('confidentialite') or '').strip().lower() != 'public': return None
    if 'centroide' in (row.get('positionnement') or '').lower(): return None   # commune centroid, not a real pin
    try: x, y = float(row.get('xouvl2e') or ''), float(row.get('youvl2e') or '')
    except ValueError: return None
    t = BRGM_TYPES.get((row.get('typeCavite') or '').strip().lower())
    if not t: t = ('Other', (row.get('typeCavite') or 'cavity').strip())
    lat, lng = lambert2e_to_wgs84(x, y)
    num = row.get('numCavite') or row.get('id')
    desc = '; '.join(x for x in (row.get('natureCavite'), row.get('statut'), (f"positioning: {row['positionnement']}" if row.get('positionnement') else ''),
                                 (f"precision ±{row['precisionXY']} m" if row.get('precisionXY') else '')) if x)
    return {'id': f'brgm:{num}', 'name': row.get('nomCavite') or '', 'type': t[0], 'kind': t[1], 'lat': lat, 'lng': lng, 'country': 'France',
            'region': f"INSEE {row['numInsee']}" if row.get('numInsee') else '', 'description': desc, 'source': 'brgm', 'retrieved': retrieved,
            'source_url': f'https://www.georisques.gouv.fr/donnees/bases-de-donnees/inventaire-des-cavites-souterraines#{num}',
            'access': 'Closed' if (row.get('statut') or '').lower() in ('comblé', 'comble', 'remblayé', 'détruit') else 'Unknown',
            'extra': {'brgm_id': num, 'nature': row.get('natureCavite'), 'status': row.get('statut'), 'precision_m': row.get('precisionXY'),
                      'updated': row.get('dateMajCavite')}}


def parse_brgm(text, retrieved):
    for row in csv.DictReader(io.StringIO(text.lstrip('﻿')), delimiter=';'):
        r = brgm_record(row, retrieved)
        if r: yield r


def import_brgm(db, ctx):
    total = 0
    for dept in BRGM_DEPTS:
        try:
            data = cached(ctx['raw'] / 'brgm', f'{dept}.csv', lambda: fetch(BRGM_CSV.format(dept), retries=3), ctx['refresh'])
        except urllib.error.HTTPError as exc:
            log(f'  brgm {dept}: HTTP {exc.code} (no data)'); continue
        recs = [r for r in parse_brgm(data.decode('utf-8', 'replace'), ctx['retrieved']) if in_box(r['lat'], r['lng'], ctx['box'])]
        total += catalog.upsert(db, recs, ctx['run'])
        time.sleep(0.5)
    log(f'  brgm: {total}')
    return total


# ---------------------------------------------------------------- NRCan orphaned and abandoned mines (Canada)

NRCAN_CSV = 'https://ftp.maps.canada.ca/pub/nrcan_rncan/Mining-industry_Industrie-miniere/oam/OAM%20Database_2024_EN_Updated.csv'


def nrcan_record(row, retrieved):
    nul = lambda v: '' if (v or '').strip().upper() in ('', 'NULL') else v.strip()
    try: lat, lng = float(row['Lat_DD']), float(row['Long_DD'])
    except (KeyError, ValueError): return None
    mt = nul(row.get('Mine_Type'))
    kind = {'Underground': 'underground mine', 'Shaft': 'mine shaft', 'Adit': 'adit'}.get(mt, 'abandoned mine site')
    desc = '; '.join(x for x in (nul(row.get('Status')), f"commodities: {nul(row.get('Commodity_Code'))}" if nul(row.get('Commodity_Code')) else '',
                                 f"type: {mt}" if mt else '', nul(row.get('Forcing_Features'))) if x)
    oid = nul(row.get('OID')) or nul(row.get('Juris_ID'))
    return {'id': f"nrcan:{oid}", 'name': nul(row.get('Name')), 'type': 'Mine', 'kind': kind, 'lat': lat, 'lng': lng, 'country': 'Canada',
            'region': nul(row.get('Jurisdiction')), 'description': desc, 'source': 'nrcan', 'retrieved': retrieved,
            'source_url': nul(row.get('URL')) if nul(row.get('URL')).startswith('http') else 'https://open.canada.ca/data/en/dataset/2f2f6d5a-b2b5-4bd8-9d5e-6a2a3c0f6d68',
            'extra': {'jurisdiction_id': nul(row.get('Juris_ID')), 'status': nul(row.get('Status')), 'feature_class': nul(row.get('Feature_Class'))}}


def import_nrcan(db, ctx):
    data = cached(ctx['raw'] / 'nrcan', 'oam.csv', lambda: fetch(NRCAN_CSV), ctx['refresh'])
    rows = csv.DictReader(io.StringIO(data.decode('utf-8', 'replace').lstrip('﻿')))
    recs = (r for r in (nrcan_record(x, ctx['retrieved']) for x in rows) if r and in_box(r['lat'], r['lng'], ctx['box']))
    return batched_upsert(db, recs, ctx['run'], 'nrcan')


# ---------------------------------------------------------------- Victoria (Australia) historical mine shafts

VIC_WFS = 'https://opendata.maps.vic.gov.au/geoserver/wfs?service=WFS&version=2.0.0&request=GetFeature&typeNames=open-data-platform:shaft&outputFormat=application/json&srsName=EPSG:4326&count={}&startIndex={}'


def vic_record(feature, retrieved):
    p, pt = feature.get('properties') or {}, point_of(feature)
    if not pt: return None
    lat, lng = pt
    if abs(lat) > 90 or lng < 0: lat, lng = lng, lat   # axis order guard for WFS 2.0 EPSG:4326
    fid = str(feature.get('id') or p.get('ufi') or p.get('id'))
    desc = '; '.join(x for x in ((f"reef: {p['reef']}" if p.get('reef') else ''), (f"depth {p['depth_m']} m" if p.get('depth_m') else ''),
                                 p.get('locn_desc') or '', p.get('comments') or '', (f"location accuracy: {p['locacc']}" if p.get('locacc') else '')) if x)
    return {'id': f'vic:{fid}', 'name': p.get('name') or '', 'type': 'Mine', 'kind': 'mine shaft', 'lat': lat, 'lng': lng, 'country': 'Australia',
            'region': 'Victoria', 'description': desc, 'source': 'vic', 'retrieved': retrieved,
            'access': 'Closed' if p.get('recl_meth') else 'Unknown',
            'source_url': 'https://discover.data.vic.gov.au/dataset/historical-mining-activity-shafts',
            'extra': {'reclamation': p.get('recl_meth'), 'depth_m': p.get('depth_m'), 'vic_source': p.get('source')}}


def import_vic(db, ctx):
    def feats():
        start, page = 0, 5000
        while True:
            data = json.loads(cached(ctx['raw'] / 'vic', f'shaft_{start:06d}.json', lambda: fetch(VIC_WFS.format(page, start)), ctx['refresh']))
            fs = data.get('features') or []
            yield from fs
            if len(fs) < page: return
            start += page; time.sleep(0.5)
    recs = (r for r in (vic_record(f, ctx['retrieved']) for f in feats()) if r and in_box(r['lat'], r['lng'], ctx['box']))
    return batched_upsert(db, recs, ctx['run'], 'vic')


# ---------------------------------------------------------------- Geological Survey Ireland karst caves

GSI_LAYER = 'https://gsi.geodata.gov.ie/server/rest/services/Groundwater/IE_GSI_Karst_Datasets_40K_IE32_ITM/MapServer/0'


def gsi_record(feature, retrieved):
    p = feature.get('properties') or feature.get('attributes') or {}
    if p.get('KARST_TYPE') != 'Cave': return None
    try: lat, lng = itm_to_wgs84(float(p['X_ITM']), float(p['Y_ITM']))
    except (KeyError, TypeError, ValueError): return None
    kid = p.get('KARST40KID') or p.get('OBJECTID')
    desc = '; '.join(x for x in (p.get('DETAILS') or '', (f"location {p['XYACCURACY']}" if p.get('XYACCURACY') else ''),
                                 (f"source: {p['DATASOURCE']}" if p.get('DATASOURCE') else '')) if x)
    return {'id': f'gsi:{kid}', 'name': p.get('KARST_NAME') or '', 'type': 'Cave', 'kind': 'cave', 'lat': lat, 'lng': lng, 'country': 'Ireland',
            'region': p.get('COUNTY') or '', 'description': desc, 'source': 'gsi', 'retrieved': retrieved,
            'source_url': f'{GSI_LAYER}/query?where=KARST40KID%3D%27{kid}%27&outFields=*&f=html',
            'extra': {'gsi_id': kid, 'accuracy': p.get('XYACCURACY')}}


def import_gsi(db, ctx):
    feats = arcgis_pages(ctx['raw'] / 'gsi', 'caves', GSI_LAYER, "KARST_TYPE='Cave'", ctx['refresh'], page=1000)
    recs = (r for r in (gsi_record(f, ctx['retrieved']) for f in feats) if r and in_box(r['lat'], r['lng'], ctx['box']))
    return batched_upsert(db, recs, ctx['run'], 'gsi')


# ---------------------------------------------------------------- driver

IMPORTERS = {'wikidata': import_wikidata, 'nps': import_nps, 'osm': import_osm, 'mrds': import_mrds, 'usmin': import_usmin,
             'brgm': import_brgm, 'nrcan': import_nrcan, 'vic': import_vic, 'gsi': import_gsi}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', required=True, help='|'.join(IMPORTERS) + '|all (comma-separated allowed)')
    p.add_argument('--region', default='world', help='us|europe|world or W,S,E,N')
    p.add_argument('--data', default=os.environ.get('TERRA_DATA', str(Path(__file__).resolve().parents[2] / 'data/private/public-explore')))
    p.add_argument('--osm-backend', choices=('qlever', 'overpass'), default='qlever')
    p.add_argument('--osm-step', type=float, default=90.0, help='Overpass tile size in degrees')
    p.add_argument('--refresh', action='store_true', help='re-download instead of using the raw cache')
    p.add_argument('--no-finalize', action='store_true')
    a = p.parse_args(argv)
    sources = list(IMPORTERS) if a.source == 'all' else a.source.split(',')
    for s in sources:
        if s not in IMPORTERS: p.error(f'unknown source {s}')
    box = REGIONS.get(a.region) or tuple(float(x) for x in a.region.split(','))
    data = Path(os.path.expanduser(a.data)); data.mkdir(parents=True, exist_ok=True)
    path = catalog.catalog_path(data)
    catalog.init(path)
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
    ctx = {'raw': data / 'catalog-raw', 'box': box, 'refresh': a.refresh, 'retrieved': date.today().isoformat(), 'run': run,
           'osm_backend': a.osm_backend, 'osm_step': a.osm_step}
    t0 = time.time()
    failed = []
    for s in sources:
        log(f'importing {s} ({a.region})')
        t = time.time()
        try:
            with catalog.connect(path) as db:
                n = IMPORTERS[s](db, ctx)
                if a.region == 'world' and n: log(f'  pruned {catalog.prune(db, s, run)} stale rows')
            log(f'{s}: {n} records in {time.time() - t:.0f}s')
        except Exception as exc:  # one failing source must not abort the others
            failed.append(s)
            log(f'{s}: FAILED after {time.time() - t:.0f}s: {exc!r}')
    if not a.no_finalize:
        catalog.finalize(path, log)
    log(f'done in {time.time() - t0:.0f}s; {path} = {path.stat().st_size / 1e6:.0f} MB' + (f'; failed: {failed}' if failed else ''))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
