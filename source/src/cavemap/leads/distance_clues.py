"""Find explicit surface-distance clues and size a reviewer-anchored circle."""
import math
import re
from urllib.parse import urlsplit


UNITS = {
    'm': (1, ('m', 'meter', 'meters', 'metre', 'metres')),
    'km': (1000, ('km', 'kilometer', 'kilometers', 'kilometre', 'kilometres')),
    'ft': (0.3048, ('ft', 'foot', 'feet')),
    'yd': (0.9144, ('yd', 'yds', 'yard', 'yards')),
    'mi': (1609.344, ('mi', 'mile', 'miles')),
}
UNIT_ALIASES = {alias: unit for unit, (_, aliases) in UNITS.items() for alias in aliases}
VULGAR = {'¼': 0.25, '½': 0.5, '¾': 0.75, '⅓': 1 / 3, '⅔': 2 / 3,
          '⅛': 0.125, '⅜': 0.375, '⅝': 0.625, '⅞': 0.875}
WORDS = {'half': 0.5, 'third': 1 / 3, 'quarter': 0.25}
NUMBER = r'(?:[0-9]{1,3}(?:,[0-9]{3}){1,2}|[0-9]{1,8})(?:\.[0-9]{1,8})?|\.[0-9]{1,8}'
RATIO = r'[0-9]{1,6}\s*/\s*[0-9]{1,6}'
FRACTION = rf'(?:[0-9]{{1,5}}\s+)?{RATIO}'
GLYPH = rf'[0-9]{{0,5}}\s*[{re.escape("".join(VULGAR))}]'
WORD_FRACTION = r'(?:(?:a|one)\s+)?(?:half|third|quarter)(?:\s+(?:of\s+)?(?:a|one))?'
AMOUNT = rf'(?:{FRACTION}|{GLYPH}|{WORD_FRACTION}|{NUMBER})'
RANGE = r'\s*(?:[–—-]|\bto\b)\s*'
UNIT_PATTERN = '|'.join(sorted(UNIT_ALIASES, key=len, reverse=True))
MEASURE = (rf'(?:about\s+|around\s+|roughly\s+|approximately\s+|within\s+|no\s+more\s+than\s+|~\s*)?'
           rf'(?P<distance>{AMOUNT}(?:{RANGE}{AMOUNT})?)\s*[-‑]?\s*(?P<unit>{UNIT_PATTERN})\b')
SUBJECT = r'[^.!?;:\n]{2,90}?'
DESTINATION = r'[^.!?;:\n]{2,110}'
BOUNDARY = r'(?:[.!?;:\n]|$)'
LANDMARK_WORD = (r'\b(?:trailhead|visitor cent(?:er|re)|parking(?: lot| area)?|campground|bridge|'
                 r'(?:north|south|east|west) trail(?:head)?|'
                 r'road junction|intersection|trail junction|viewpoint|railway station|ranger station|'
                 r'picnic area|waterfall|boulder|milepost|fire tower|trail sign|creek crossing)\b')
LANDMARK = re.compile(LANDMARK_WORD, re.I)
LANDMARK_END = re.compile(LANDMARK_WORD + '$', re.I)
TARGET = re.compile(r'\b(?:cave|cavern|tunnel|grotto|adit|portal|mine|entrance|cave mouth|sinkhole)\b', re.I)
SUBTERRANEAN = re.compile(r'\b(?:underground|inside|in the (?:cave|cavern|tunnel|mine))\b', re.I)
LOWER_BOUND = re.compile(r'(?:\bat\s+least|\b(?<!no )more\s+than|\b(?:over|longer\s+than|'
                         r'minimum\s+of|upwards?\s+of|greater\s+than)|[+≥>])'
                         r'(?:\s+an?)?(?:\s+(?:about|roughly|approximately))?$', re.I)
PATH_WORD = r'(?:(?:paved|unpaved|marked|level|steep|winding|public|gravel)\s+){0,3}(?:trail|walk|path|hike|route|drive|driving|by\s+car)'
PROXIMITY = [
    # "Start at the campground and hike 0.5 mile to the cave entrance."
    (rf'(?:\b(?:park|start|begin|leave|depart|starting)\s+(?:at|from)|\bfrom)\s+(?P<anchor>{SUBJECT})'
     rf'(?:\s+and\s+|\s*[,;:]\s*)(?:then\s+)?(?:walk|hike|travel|continue|follow)\s+{MEASURE}'
     rf'(?:\s+{PATH_WORD})?\s+to\s+(?P<target>{DESTINATION})(?={BOUNDARY})', False),
    # "A 1.5-mile paved trail climbs 1,092 feet from the visitor center to the cave."
    (rf'(?<![\w/+–—.-]){MEASURE}\s+{PATH_WORD}[^.!?;:\n]{{0,70}}?\s+from\s+(?P<anchor>{SUBJECT})'
     rf'\s+to\s+(?P<target>{DESTINATION})(?={BOUNDARY})', False),
    # "Distance from East Trailhead to East Tunnel Portal: 3,346 ft."
    (rf'\b(?:distance\s+)?from\s+(?P<anchor>{SUBJECT})\s+to\s+(?P<target>{SUBJECT})'
     rf'\s*(?::|[–—]|\bis\b)\s*{MEASURE}', False),
    # Route table headings can omit "from".
    (rf'\b(?P<anchor>(?:(?:north|south|east|west)\s+)?(?:trailhead|visitor cent(?:er|re)|'
     rf'parking (?:area|lot)|(?:north|south|east|west) trail))\s+to\s+(?P<target>{SUBJECT})'
     rf'\s*:\s*{MEASURE}', False),
    # "The cave entrance is 300 metres north of the parking area."
    (rf'(?P<target>{SUBJECT})\s+(?:(?:is|lies|sits)\s+(?:located\s+)?|located\s+){MEASURE}'
     rf'(?:\s+{PATH_WORD})?\s+(?:from|beyond|past|(?:north|south|east|west)\s+of)\s+'
     rf'(?P<anchor>{DESTINATION})(?={BOUNDARY})', False),
    # "Walk 500 metres from the visitor centre to the cave entrance."
    (rf'\b(?:walk|hike|travel|continue)\s+{MEASURE}\s+from\s+(?P<anchor>{SUBJECT})'
     rf'\s+to\s+(?P<target>{DESTINATION})(?={BOUNDARY})', False),
    # "Distance from visitor center: 524 foot walk." Requires a feature title.
    (rf'\bdistance\s+from\s+(?P<anchor>{SUBJECT})\s*:\s*{MEASURE}\s+{PATH_WORD}\b', True),
    # "Follow the trail behind the visitor center. The walk travels 0.25 miles."
    (rf'\b(?:follow|take)\s+[^.!?;:\n]{{0,75}}?\b(?:from|behind|beside|starting\s+at)\s+'
     rf'(?P<anchor>{SUBJECT})\.\s*the\s+(?:walk|route|trail|hike|path)\b[^.!?;:\n]{{0,45}}?'
     rf'\s+(?:is|travels|runs|covers|measures)\s+{MEASURE}', True),
]
PATTERNS = [(re.compile(pattern, re.I), use_title) for pattern, use_title in PROXIMITY]
AMOUNT_RE = re.compile(AMOUNT, re.I)
WORD_RE = re.compile(WORD_FRACTION, re.I)
RANGE_RE = re.compile(rf'({AMOUNT}){RANGE}({AMOUNT})', re.I)


def distance_value(value):
    """Read a positive decimal, fraction or explicit range, using its upper bound."""
    if isinstance(value, str):
        value = value.strip()
        if len(value) > 60:
            raise ValueError('Use a measured distance under 60 characters')
        distances = RANGE_RE.fullmatch(value)
        if distances:
            return max(distance_value(part) for part in distances.groups())
        if not AMOUNT_RE.fullmatch(value):
            raise ValueError('Enter a distance such as 0.5, 1/3 or 1 1/2')
        if WORD_RE.fullmatch(value):
            return next(WORDS[word] for word in value.lower().split() if word in WORDS)
        if value[-1] in VULGAR:
            return float(value[:-1].strip() or 0) + VULGAR[value[-1]]
        if '/' in value:
            left, right = re.split(r'\s*/\s*', value)
            whole, numerator = (['0'] + left.split())[-2:]
            if int(right) == 0:
                raise ValueError('The fraction denominator must be greater than zero')
            value = int(whole) + int(numerator) / int(right)
        else:
            value = float(value.replace(',', ''))
    if type(value) not in (int, float) or not 0 < value <= 1_000_000:
        raise ValueError('Enter a finite positive distance')
    return value


def normalized_unit(value):
    if not isinstance(value, str) or value.strip().lower().rstrip('.') not in UNIT_ALIASES:
        raise ValueError('Choose a distance unit: m, km, ft, yd or mi')
    return UNIT_ALIASES[value.strip().lower().rstrip('.')]


def distance_circle(doc):
    """Build a conservative bound from a supplied anchor and reported distance."""
    if not isinstance(doc, dict):
        raise ValueError('Supply a distance clue and an anchor')
    lat, lon, margin = (doc.get(k) for k in ('lat', 'lon', 'margin_m'))
    if type(lat) not in (int, float) or not -85 <= lat <= 85:
        raise ValueError('Enter a latitude between -85 and 85')
    if type(lon) not in (int, float) or not -180 <= lon <= 180:
        raise ValueError('Enter a longitude between -180 and 180')
    if type(margin) not in (int, float) or not 0 <= margin <= 50_000:
        raise ValueError('Enter an uncertainty margin between 0 and 50,000 metres')
    role = doc.get('anchor_role')
    if not isinstance(role, str) or not role.strip() or len(role) > 120:
        raise ValueError('Name the map landmark used as the center')
    role = ' '.join(role.split())
    value = distance_value(doc.get('distance_value'))
    unit = normalized_unit(doc.get('distance_unit'))
    meters = value * UNITS[unit][0]
    radius = math.ceil(meters + margin)
    if radius > 50_000:
        raise ValueError('The distance plus uncertainty exceeds 50 km. Review the source and landmark')
    return {
        'lat': lat, 'lon': lon, 'radius_m': radius,
        'uncertainty_method': (f'Circle centered on {role}. Radius covers the reported {value:.6g} {unit} '
                               f'(about {meters:.0f} m) plus {margin:g} m of reviewer-assigned margin. '
                               'Verify the landmark and the distance with the original source.'),
    }


def extract_distance_clues(record):
    """Find explicit candidates in the collector's existing evidence snippets."""
    if not isinstance(record, dict) or not isinstance(record.get('hints'), list):
        return []
    url, title = record.get('url'), record.get('title', '')
    if not isinstance(url, str) or not isinstance(title, str) or len(url) > 2000:
        return []
    try:
        parsed = urlsplit(url)
    except ValueError:
        return []
    if parsed.scheme not in {'https', 'http'} or not parsed.hostname or parsed.username or parsed.password:
        return []
    clues, seen = [], set()
    for hint in record['hints'][:20]:
        if not isinstance(hint, dict) or not isinstance(hint.get('excerpt'), str):
            continue
        excerpt = hint['excerpt'][:600]
        locator = hint.get('locator')
        locator = locator[:240] if isinstance(locator, str) else ''
        for pattern, use_title in PATTERNS:
            if use_title and not TARGET.search(title):
                continue
            for match in pattern.finditer(excerpt):
                anchor = ' '.join(match['anchor'].split()).strip(' ,')
                target = title if use_title else ' '.join(match['target'].split()).strip(' ,')
                if (not LANDMARK.search(anchor) or not TARGET.search(target)
                        or LANDMARK_END.search(target) or SUBTERRANEAN.search(match[0])):
                    continue
                distance_start = match.start('distance')
                prefix = ' '.join(excerpt[max(0, distance_start - 60):distance_start].split())
                if LOWER_BOUND.search(prefix):
                    continue
                try:
                    value = distance_value(match['distance'])
                    unit = normalized_unit(match['unit'])
                except ValueError:
                    continue
                if value * UNITS[unit][0] > 50_000:
                    continue
                key = (anchor.lower(), target.lower(), round(value * UNITS[unit][0]), locator)
                if key in seen:
                    continue
                seen.add(key)
                clues.append({
                    'source_id': record.get('source_id', ''), 'url': url, 'title': title,
                    'kind': record.get('kind', 'other'), 'locator': locator, 'excerpt': excerpt,
                    'anchor_role': anchor, 'target': target, 'distance_value': value, 'distance_unit': unit,
                    'reported_distance': f"{match['distance']} {match['unit']}",
                })
                if len(clues) == 8:
                    return clues
    return clues
