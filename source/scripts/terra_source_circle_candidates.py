"""Extract reviewable surface-route clues without guessing their coordinates.

This extends the existing walking-clue reader to explicit driving headings.
Publication still requires a checked landmark and review of the full source.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.leads.distance_clues import (
    MEASURE, UNITS,
    distance_value, extract_distance_clues, normalized_unit,
)

DRIVE = re.compile(r'\bdistance\s+from\s+(?P<anchor>[^.!?;:\n]{2,90}?)\s*:\s*' +
                   MEASURE + r'\s+(?:drive|driving|by\s+car)\b', re.I)
WALK = re.compile(r'\b(?:you\s+)?must\s+hike\s+out\s+to\s+(?:the\s+)?cave\s*:\s*' + MEASURE, re.I)


def extract_candidates(record):
    """Retain original clues, plus explicit named-cave driving distances."""
    found = [{**clue, 'mode': 'drive' if DRIVE.search(clue['excerpt']) else 'surface route'}
             for clue in extract_distance_clues(record)]
    hints = record.get('hints', []) if isinstance(record, dict) else []
    if not isinstance(hints, list):
        return found
    walks = []
    for hint in hints[:20]:
        if not isinstance(hint, dict) or not isinstance(hint.get('excerpt'), str):
            continue
        excerpt = hint['excerpt'][:600]
        for match in WALK.finditer(excerpt):
            try:
                walks.append({'distance_value': distance_value(match['distance']),
                              'distance_unit': normalized_unit(match['unit']),
                              'locator': hint.get('locator', ''), 'excerpt': excerpt})
            except ValueError:
                continue
    for clue in found:
        if clue['mode'] == 'drive':
            clue['additional_walk_candidates'] = walks
            clue['review_required'] = 'Check endpoint, extra walking and landmark coordinates.'
    return found


def route_circle(*, lat, lon, anchor, segments, margin_m, round_to_m=50):
    """Size an explicitly reviewed route bound, not a confidence interval."""
    if type(lat) not in (int, float) or not math.isfinite(lat) or abs(lat) > 85:
        raise ValueError('Invalid landmark latitude')
    if type(lon) not in (int, float) or not math.isfinite(lon) or abs(lon) > 180:
        raise ValueError('Invalid landmark longitude')
    if not isinstance(anchor, str) or not anchor.strip() or len(anchor) > 140:
        raise ValueError('Name the checked landmark')
    if type(margin_m) not in (int, float) or not math.isfinite(margin_m) or not 0 <= margin_m <= 5000:
        raise ValueError('Supply an explicit reviewer-assigned landmark allowance')
    if type(round_to_m) is not int or not 1 <= round_to_m <= 250:
        raise ValueError('Invalid display rounding')
    if not isinstance(segments, list) or not segments or len(segments) > 6:
        raise ValueError('Supply the reported surface route segments')
    total, descriptions = 0, []
    for segment in segments:
        unit = normalized_unit(segment['unit'])
        amount = distance_value(segment['value'])
        total += amount * UNITS[unit][0]
        descriptions.append(f"{amount:g} {unit}")
    radius = math.ceil((total + margin_m) / round_to_m) * round_to_m
    if not 250 <= radius <= 50000:
        raise ValueError('Reviewed public route bounds must be 250 m–50 km')
    method = (f"Reported surface approach from {anchor}: {' + '.join(descriptions)}, "
              f"plus {margin_m:g} m reviewer-chosen landmark allowance, rounded up to {round_to_m} m. "
              "This is a planning area; entrance accuracy is unverified.")
    return {'lat': lat, 'lon': lon, 'radius_m': radius, 'uncertainty_method': method}


def scaled_map_circle(*, lat, lon, anchor_pixel, target_pixels, metres_per_pixel, allowance_m,
                      clockwise_from_north=0, round_to_m=50):
    """Approximate a local, north/scale-marked map after human symbol review.

    A checked landmark, scale and orientation locate the image. The explicit
    allowance covers unmeasured map/landmark error; it is not a statistical fit.
    This is unsuitable for regional maps or drawings without a checked scale.
    """
    if (type(lat) not in (int, float) or not math.isfinite(lat) or abs(lat) > 80 or
            type(lon) not in (int, float) or not math.isfinite(lon) or abs(lon) > 180):
        raise ValueError('Invalid local map landmark')
    if (type(metres_per_pixel) not in (int, float) or not math.isfinite(metres_per_pixel)
            or not 0 < metres_per_pixel <= 100):
        raise ValueError('Supply a checked local map scale')
    if type(allowance_m) not in (int, float) or not math.isfinite(allowance_m) or not 250 <= allowance_m <= 5000:
        raise ValueError('Supply an explicit mapping allowance of at least 250 m')
    if type(clockwise_from_north) not in (int, float) or not math.isfinite(clockwise_from_north):
        raise ValueError('Invalid checked north orientation')
    if type(round_to_m) is not int or not 1 <= round_to_m <= 250:
        raise ValueError('Invalid radius rounding')
    def point(value):
        if (not isinstance(value, (list, tuple)) or len(value) != 2 or
                any(type(n) not in (int, float) or not math.isfinite(n) for n in value)):
            raise ValueError('Use finite reviewed image coordinates')
        return tuple(value)
    reference = point(anchor_pixel)
    if not isinstance(target_pixels, list) or not 1 <= len(target_pixels) <= 10:
        raise ValueError('Supply reviewed map markers')
    rotation = math.radians(clockwise_from_north)
    offsets = []
    for raw in target_pixels:
        x, y = point(raw)
        east, north = (x - reference[0]) * metres_per_pixel, (reference[1] - y) * metres_per_pixel
        east, north = (east * math.cos(rotation) + north * math.sin(rotation),
                       north * math.cos(rotation) - east * math.sin(rotation))
        if math.hypot(east, north) > 10000:
            raise ValueError('Local scale mapping is limited to 10 km from its checked landmark')
        offsets.append((east, north))
    east = sum(p[0] for p in offsets) / len(offsets)
    north = sum(p[1] for p in offsets) / len(offsets)
    spread = max(math.hypot(p[0] - east, p[1] - north) for p in offsets)
    radius = math.ceil((spread + allowance_m) / round_to_m) * round_to_m
    earth_radius = 6371000
    latitude = lat + math.degrees(north / earth_radius)
    longitude = lon + math.degrees(east / (earth_radius * math.cos(math.radians(lat))))
    if not -180 <= longitude <= 180 or abs(latitude) > 80:
        raise ValueError('Derived marker leaves the supported map range')
    return {'lat': round(latitude, 7), 'lon': round(longitude, 7), 'radius_m': radius,
            'map_marker_spread_m': round(spread, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    records = [json.loads(line) for line in args.manifest.read_text(encoding='utf8').splitlines() if line.strip()]
    candidates = [candidate for record in records for candidate in extract_candidates(record)]
    args.output.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in candidates), encoding='utf8')
    print(json.dumps({'source_records': len(records), 'candidate_clues': len(candidates),
                      'candidate_sources': len({row['source_id'] for row in candidates}),
                      'driving_clues': sum(row['mode'] == 'drive' for row in candidates),
                      'coordinates_chosen': 0, 'published': 0}))


if __name__ == '__main__':
    main()
