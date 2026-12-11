"""Build explicitly reviewed US visitor-site planning circles from cached GIS.

The output is a candidate JSON file for the existing source-circle importer.
This script neither fetches sites nor publishes them. A GIS point with unknown
accuracy is not a measured cave search bound: its buffer must be deliberately
chosen and described in the input review manifest.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import hashlib
import json
import math
from pathlib import Path
from urllib.parse import urlencode, urlsplit


LAYERS = {
    'usfs': 'https://apps.fs.usda.gov/fsgisx05/rest/services/wo_nfs_gtac/IVMRecreation/MapServer/0',
    'usfs_legacy': 'https://apps.fs.usda.gov/arcx/rest/services/EDW/EDW_RecreationOpportunities_01/MapServer/0',
    'nps': 'https://mapservices.nps.gov/arcgis/rest/services/NationalDatasets/NPS_Public_POIs_Geographic/FeatureServer/0',
}
ID_FIELDS = {'usfs': 'objectid', 'usfs_legacy': 'objectid', 'nps': 'OBJECTID'}
NAME_FIELDS = {'usfs': 'site_name', 'usfs_legacy': 'recareaname', 'nps': 'POINAME'}
CACHE_NAMES = {'usfs': 'usfs-current-cave-query.json', 'usfs_legacy': 'usfs-cave-query.json',
               'nps': 'nps-cave-query.json'}
ACCESS = {'Unknown', 'Tour', 'Trail', 'Viewpoint', 'Permit', 'Permission', 'Closed'}
KINDS = {'Cave', 'Lava tube', 'Tunnel', 'Heritage site', 'Other'}


def bounded_number(value, lower, upper, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not lower <= value <= upper:
        raise ValueError(f'Invalid {label}')
    return value


def checked_url(value):
    if not isinstance(value, str):
        raise ValueError('Missing operator source URL')
    parsed = urlsplit(value)
    if parsed.scheme != 'https' or parsed.username or parsed.password or not parsed.hostname:
        raise ValueError('Use an HTTPS public source URL without credentials')
    return value


def source(title, url, locator, excerpt, identifier):
    return {'title': title, 'url': checked_url(url), 'kind': 'government',
            'source_id': identifier, 'locator': locator, 'excerpt': excerpt}


def compile_record(review, features):
    """Convert one allowlisted review. Unreviewed records fail closed."""
    layer = review.get('layer')
    if layer not in LAYERS:
        raise ValueError('Unsupported public GIS layer')
    if review.get('allow_public') is not True or not review.get('review_note', '').strip():
        raise ValueError('Explicit public visitor-site review required')
    reviewed_on = date.fromisoformat(review['reviewed_on'])
    if reviewed_on > date.today():
        raise ValueError('Review date is in the future')
    key = (layer, review.get('object_id'))
    if key not in features:
        raise ValueError('Reviewed source record is missing')
    feature = features[key]
    attributes = feature['attributes']
    label = attributes.get(NAME_FIELDS[layer]) or attributes.get('MAPLABEL')
    if label != review.get('expected_name'):
        raise ValueError('GIS name changed; review the source again')
    if layer == 'nps' and (attributes.get('DATAACCESS') != 'Unrestricted'
                           or attributes.get('PUBLICDISPLAY') != 'Public Map Display'):
        raise ValueError('Record is not designated for unrestricted public map display')
    if layer == 'nps':
        lat, lon = feature['geometry']['y'], feature['geometry']['x']
        accuracy = attributes.get('XYACCURACY') or 'Unknown'
    else:
        lat, lon = attributes.get('latitude'), attributes.get('longitude')
        accuracy = 'Unknown'
        # The legacy EDW publishes coordinate fields as decimal strings.
        if layer == 'usfs_legacy':
            lat = float(lat) if isinstance(lat, str) else lat
            lon = float(lon) if isinstance(lon, str) else lon
    bounded_number(lat, -85, 85, 'published latitude')
    bounded_number(lon, -180, 180, 'published longitude')
    if not review.get('coordinate_role', '').strip():
        raise ValueError('Describe what the published coordinate represents')
    radius = bounded_number(review.get('planning_allowance_m'), 250, 5000, 'chosen planning allowance')
    mode = review.get('mode')
    if mode == 'surface_route':
        distance = bounded_number(review.get('surface_distance_m'), 1, 45000, 'reported surface distance')
        if review.get('distance_role') != 'surface approach' or not review.get('route_evidence'):
            raise ValueError('Surface approach evidence required; cave passage length cannot size this circle')
        radius = math.ceil((distance + radius) / 50) * 50
        method = (f"Published {review['coordinate_role']}; source coordinate accuracy {accuracy.lower()}. "
                  f"Reported surface approach {distance:g} m plus {review['planning_allowance_m']:g} m "
                  "reviewer-chosen landmark allowance, rounded up to 50 m. "
                  "Planning area, not measured confidence or a verified entrance.")
    elif mode == 'visitor_buffer':
        if review.get('buffer_reason') != 'chosen public visitor-site planning area':
            raise ValueError('Unknown-accuracy points require an explicit planning-buffer decision')
        method = (f"Published {review['coordinate_role']}; source coordinate accuracy {accuracy.lower()}. "
                  f"The {radius:g} m radius is a reviewer-chosen public visitor-site planning buffer, "
                  "not source-reported accuracy, measured confidence or a verified entrance.")
    else:
        raise ValueError('Choose a supported reviewed circle method')
    if radius > 50000:
        raise ValueError('Planning area exceeds the public import limit')
    if review.get('access') not in ACCESS or review.get('kind') not in KINDS:
        raise ValueError('Unsupported site kind or access state')
    if review.get('operator_closed') is True and review['access'] != 'Closed':
        raise ValueError('Operator closure must remain Closed')
    if not review.get('access_note', '').strip():
        raise ValueError('Retain the operator access note')
    operator_url = checked_url(review['operator_url'])
    query_url = LAYERS[layer] + '/query?' + urlencode({
        'where': f"{ID_FIELDS[layer]}={review['object_id']}", 'outFields': '*', 'outSR': 4326, 'f': 'json'})
    operator_key = hashlib.sha256(operator_url.encode()).hexdigest()[:20]
    excerpt = 'Review note: ' + review['access_note']
    if mode == 'surface_route':
        excerpt += ' ' + review['route_evidence']
    if len(excerpt) > 800:
        raise ValueError('Source review note exceeds the app limit')
    return {
        'name': review['name'], 'kind': review['kind'], 'lat': lat, 'lon': lon,
        'radius_m': radius, 'uncertainty_method': method, 'access': review['access'],
        'summary': review['access_note'], 'sensitive': False,
        'sources': [
            source(f"{'NPS' if layer == 'nps' else 'US Forest Service'} public visitor GIS: {label}",
                   query_url, f"{ID_FIELDS[layer]}={review['object_id']}; public visitor-site coordinate",
                   f"Review note: published {review['coordinate_role']}. Coordinate accuracy: {accuracy}.",
                   f"{layer}-visitor-{review['object_id']}"),
            source(review['operator_title'], operator_url, review.get('locator', 'Visitor access information'),
                   excerpt, 'us-operator-' + operator_key),
        ],
    }


def build_batch(manifest, layer_documents):
    features = {}
    for layer, document in layer_documents.items():
        if layer not in LAYERS or not isinstance(document.get('features'), list):
            raise ValueError('Expected cached public GIS features')
        if document.get('exceededTransferLimit'):
            raise ValueError('GIS response was truncated; fetch all pages before review')
        for feature in document['features']:
            identifier = feature['attributes'][ID_FIELDS[layer]]
            key = (layer, identifier)
            if key in features:
                raise ValueError('Duplicate GIS record identifier')
            features[key] = feature
    output, rejected, seen = [], [], set()
    for review in manifest:
        try:
            record = compile_record(review, features)
            key = (review['layer'], review['object_id'])
            name_key = record['name'].strip().casefold()
            if key in seen or name_key in seen:
                raise ValueError('Duplicate reviewed site')
            seen.update((key, name_key))
            output.append(record)
        except (KeyError, TypeError, ValueError) as exc:
            rejected.append({'name': review.get('name', ''), 'reason': str(exc)})
    audit = {'input_reviews': len(manifest), 'candidates': len(output), 'rejected': rejected,
             'by_access': dict(Counter(record['access'] for record in output)),
             'by_method': dict(Counter(review['mode'] for review in manifest)),
             'published': 0, 'entrances_verified': 0}
    return output, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache-dir', required=True, type=Path)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--audit', required=True, type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf8'))
    documents = {layer: json.loads((args.cache_dir / CACHE_NAMES[layer]).read_text(encoding='utf8'))
                 for layer in {row['layer'] for row in manifest}}
    output, audit = build_batch(manifest, documents)
    args.output.write_text(json.dumps(output, indent=2, ensure_ascii=False) + '\n', encoding='utf8')
    args.audit.write_text(json.dumps(audit, indent=2) + '\n', encoding='utf8')
    print(json.dumps(audit))
    return 1 if audit['rejected'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
