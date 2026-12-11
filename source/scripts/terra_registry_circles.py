"""Prepare source-linked circles from Lazio's openly licensed cavity grid.

Reads a saved WFS GeoJSON export in EPSG:25833; never fetches or publishes.
The source publishes 250 m cells, not entrance coordinates. Distinct cave
records in the same cell remain distinct. Unknown access stays unknown.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from urllib.parse import urlencode


LAZIO_CATALOGUE = 'https://dati.lazio.it/it/dataset/catasto-delle-cavita-naturali-del-lazio'
LAZIO_LICENSE = 'https://creativecommons.org/licenses/by/4.0/'
LAZIO_NATIONAL = ('https://www.dati.gov.it/node/view-dataset/dataset?'
                  'id=e51bd6c2-97d7-411b-a3b1-c9590d187145')
LAZIO_WFS = 'https://geoportale.regione.lazio.it/geoserver/geonode/ows'
LAYER = 'catasto_delle_cavita_naturali'
ATTRIBUTION = ('Regione Lazio - Catasto delle cavita naturali; '
               'Federazione Speleologica del Lazio. CC BY 4.0. '
               'Modified: source cells converted to planning circles.')


def record_url(feature_id):
    if not isinstance(feature_id, str) or not re.fullmatch(LAYER + r'\.[1-9][0-9]*', feature_id):
        raise ValueError('Invalid Lazio WFS feature identifier')
    return LAZIO_WFS + '?' + urlencode({
        'service': 'WFS', 'version': '2.0.0', 'request': 'GetFeature',
        'typeNames': 'geonode:' + LAYER, 'outputFormat': 'application/json',
        'srsName': 'EPSG:25833', 'resourceId': feature_id,
    })


def source(title, url, locator):
    return {'title': title, 'url': url, 'kind': 'government',
            'source_id': 'review-' + sha256(url.encode()).hexdigest()[:24],
            'locator': locator, 'excerpt': ''}


def square_bounds(geometry, side_m=250):
    """Validate the advertised source cell instead of buffering arbitrary points."""
    if not isinstance(geometry, dict):
        raise ValueError('Missing source-cell geometry')
    coordinates = geometry.get('coordinates')
    if geometry.get('type') == 'MultiPolygon':
        if not isinstance(coordinates, list) or len(coordinates) != 1:
            raise ValueError('Expected one source-cell polygon')
        coordinates = coordinates[0]
    elif geometry.get('type') != 'Polygon':
        raise ValueError('Expected a source-cell polygon, not an entrance point')
    if not isinstance(coordinates, list) or len(coordinates) != 1:
        raise ValueError('Expected a cell without holes')
    ring = coordinates[0]
    if not isinstance(ring, list) or len(ring) != 5:
        raise ValueError('Expected a closed four-corner square')
    for point in ring:
        if (not isinstance(point, list) or len(point) != 2 or
                any(type(v) not in (int, float) or not math.isfinite(v) for v in point)):
            raise ValueError('Invalid source-cell vertex')
    if ring[0] != ring[-1]:
        raise ValueError('Source-cell ring is not closed')
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    west, south, east, north = min(xs), min(ys), max(xs), max(ys)
    if (abs(east - west - side_m) > .01 or abs(north - south - side_m) > .01 or
            set(map(tuple, ring)) != {(west, south), (west, north), (east, south), (east, north)}):
        raise ValueError('Geometry does not match the published 250 m square-cell resolution')
    if not (200000 <= west < east <= 450000 and 4400000 <= south < north <= 4900000):
        raise ValueError('Cell is outside the expected Lazio EPSG:25833 extent')
    return west, south, east, north


def feature_circle(feature, to_wgs84, *, minimum_radius=250):
    if type(minimum_radius) is not int or not 250 <= minimum_radius <= 5000:
        raise ValueError('Use an explicit public planning floor of 250-5000 m')
    if not isinstance(feature, dict) or feature.get('type') != 'Feature':
        raise ValueError('Expected a WFS feature')
    properties = feature.get('properties')
    if not isinstance(properties, dict):
        raise ValueError('Missing source properties')
    catalogue_id, name = properties.get('NumCatFsl'), properties.get('Nome')
    if not isinstance(catalogue_id, str) or not re.fullmatch(r'LA[1-9][0-9]*', catalogue_id):
        raise ValueError('Missing natural-cavity catalogue identifier')
    if not isinstance(name, str) or not name.strip() or len(name) > 110:
        raise ValueError('Missing or oversized published cave name')
    feature_id = feature.get('id')
    url = record_url(feature_id)
    west, south, east, north = square_bounds(feature.get('geometry'))
    x, y = (west + east) / 2, (south + north) / 2
    lon, lat = to_wgs84(x, y)
    if (type(lon) not in (int, float) or type(lat) not in (int, float) or
            not math.isfinite(lon) or not math.isfinite(lat) or
            not (10 <= lon <= 15 and 40 <= lat <= 44)):
        raise ValueError('Converted cell center is outside the expected geographic extent')
    corner_radius = math.hypot(east - west, north - south) / 2
    radius = max(minimum_radius, math.ceil(corner_radius / 50) * 50)
    cell_key = f'EPSG25833:{west:.4f},{south:.4f},{east:.4f},{north:.4f}'
    municipality = properties.get('Comune')
    place = f' in {municipality.strip()}' if isinstance(municipality, str) and municipality.strip() else ''
    payload = {
        'name': f'{name.strip()} ({catalogue_id})', 'kind': 'Cave',
        'lat': round(lat, 7), 'lon': round(lon, 7), 'radius_m': radius,
        'access': 'Unknown', 'sensitive': False,
        'uncertainty_method': (
            'Published by Regione Lazio as a 250 m square cell, not an entrance coordinate. '
            f'The circle is centered on that cell and covers its {corner_radius:.1f} m corner distance, '
            f'expanded to the chosen {minimum_radius} m public planning floor. '
            'Other source error is unknown; this is not a confidence interval.'),
        'summary': (f'Regional natural-cavity record {catalogue_id}{place}. '
                    'The source does not provide current access or permit arrangements. '
                    'Check with the landowner or area manager. ' + ATTRIBUTION),
        'sources': [
            source(f'Regione Lazio: {catalogue_id} - source cell', url,
                   f'{feature_id}; {catalogue_id}; cell {properties.get("id")}; EPSG:25833; 250 m square'),
            source('Regione Lazio natural-cavity register', LAZIO_CATALOGUE,
                   'Published 250 m aggregation; register data dated 2021; current access not supplied'),
            source('Italian national catalogue: CC BY 4.0 attribution', LAZIO_NATIONAL,
                   'Dataset e51bd6c2-97d7-411b-a3b1-c9590d187145; SHP distribution: CC BY 4.0'),
            {'title': 'CC BY 4.0 - reuse license', 'url': LAZIO_LICENSE,
             'kind': 'organization', 'source_id': '', 'locator': 'Attribution and modification notice retained', 'excerpt': ''},
        ],
    }
    audit = {'catalogue_id': catalogue_id, 'feature_id': feature_id, 'cell_id': properties.get('id'),
             'cell_key': cell_key, 'native_cell_bounds': [west, south, east, north],
             'native_cell_center': [x, y], 'cell_corner_radius_m': corner_radius,
             'source_cell_side_m': 250, 'planning_floor_m': minimum_radius,
             'source_url': url, 'source_properties': properties,
             'accuracy_outside_cell_generalization': 'unknown', 'access': 'Unknown',
             'license': 'CC BY 4.0', 'attribution': ATTRIBUTION}
    return payload, audit


def build_lazio_batch(document, to_wgs84, *, minimum_radius=250):
    if not isinstance(document, dict) or document.get('type') != 'FeatureCollection':
        raise ValueError('Expected a saved WFS FeatureCollection')
    crs = document.get('crs', {}).get('properties', {}).get('name', '')
    if crs not in ('EPSG:25833', 'urn:ogc:def:crs:EPSG::25833'):
        raise ValueError('Use the native EPSG:25833 source export; do not assume a datum')
    features = document.get('features')
    if not isinstance(features, list) or not features:
        raise ValueError('Source export contains no features')
    matched = document.get('numberMatched', document.get('totalFeatures'))
    if matched is not None and (type(matched) is not int or matched != len(features)):
        raise ValueError('Incomplete or uncounted WFS export; fetch the full public dataset')
    candidates, exclusions, groups = [], [], defaultdict(list)
    feature_signatures = defaultdict(set)
    for feature in features:
        if isinstance(feature, dict) and isinstance(feature.get('id'), str):
            feature_signatures[feature['id']].add(json.dumps(feature, sort_keys=True))
    for index, feature in enumerate(features):
        try:
            if isinstance(feature, dict) and len(feature_signatures.get(feature.get('id'), ())) > 1:
                raise ValueError('Conflicting repeated WFS feature identifier; review required')
            payload, audit = feature_circle(feature, to_wgs84, minimum_radius=minimum_radius)
            groups[audit['catalogue_id']].append((payload, audit, index))
        except (ValueError, TypeError, KeyError) as error:
            exclusions.append({'index': index, 'reason': str(error),
                               'feature_id': feature.get('id') if isinstance(feature, dict) else None})
    for catalogue_id, records in sorted(groups.items()):
        signatures = {json.dumps((row[0], row[1]), sort_keys=True) for row in records}
        if len(signatures) > 1:
            exclusions.extend({'index': row[2], 'catalogue_id': catalogue_id,
                               'reason': 'Conflicting repeated catalogue identifier; review required'} for row in records)
            continue
        candidates.append(records[0][:2])
        exclusions.extend({'index': row[2], 'catalogue_id': catalogue_id,
                           'reason': 'Exact duplicate catalogue record'} for row in records[1:])
    cell_counts = Counter(audit['cell_key'] for _, audit in candidates)
    audit_rows = [{**audit, 'records_in_same_source_cell': cell_counts[audit['cell_key']]}
                  for _, audit in candidates]
    return [payload for payload, _ in candidates], {
        'source_features': len(features), 'accepted_records': len(candidates),
        'unique_source_cells': len(cell_counts),
        'records_sharing_cells': sum(v for v in cell_counts.values() if v > 1),
        'shared_cells': sum(v > 1 for v in cell_counts.values()),
        'exclusion_count': len(exclusions), 'exclusions': exclusions,
        'access_counts': {'Unknown': len(candidates)},
        'source_resolution_m': 250, 'source_data_date': '2021',
        'source_export_timestamp': document.get('timeStamp'),
        'license': 'CC BY 4.0', 'license_url': LAZIO_LICENSE,
        'attribution': ATTRIBUTION, 'records': audit_rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--audit', type=Path, required=True)
    parser.add_argument('--minimum-radius', type=int, default=250)
    args = parser.parse_args()
    try:
        from pyproj import Transformer
    except ImportError as error:
        raise SystemExit('Install the optional pyproj dependency to convert EPSG:25833.') from error
    document = json.loads(args.input.read_text(encoding='utf8'))
    transform = Transformer.from_crs('EPSG:25833', 'EPSG:4326', always_xy=True)
    rows, audit = build_lazio_batch(document, transform.transform, minimum_radius=args.minimum_radius)
    audit['input_sha256'] = sha256(args.input.read_bytes()).hexdigest()
    audit['transform'] = transform.description
    audit['transform_accuracy_m'] = transform.accuracy if transform.accuracy >= 0 else None
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    args.audit.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({key: value for key, value in audit.items() if key not in ('records', 'exclusions')}))


if __name__ == '__main__':
    main()
