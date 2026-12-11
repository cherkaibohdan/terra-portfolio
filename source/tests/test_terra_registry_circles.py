"""Source-cell conversion, provenance and failure handling, without network calls."""
from copy import deepcopy
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from terra_registry_circles import build_lazio_batch, feature_circle, record_url, square_bounds


def cell(catalogue_id='LA1289', feature_id=1, x=267567.5174, y=4691576.4831):
    # Minimal factual extract from Lazio WFS record .1, retrieved 2026-11-28.
    return {'type': 'Feature', 'id': f'catasto_delle_cavita_naturali.{feature_id}',
            'properties': {'NumCatFsl': catalogue_id, 'Nome': 'POZZO DEL DIAVOLO',
                           'Comune': 'Caprarola', 'id': 222945, 'NUMPOINTS': 1},
            'geometry': {'type': 'MultiPolygon', 'coordinates': [[[
                [x, y + 250], [x + 250, y + 250], [x + 250, y], [x, y], [x, y + 250]]]]}}


def collection(*features):
    return {'type': 'FeatureCollection', 'numberMatched': len(features),
            'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::25833'}},
            'features': list(features)}


def transform(x, y):
    # A stub tests parsing only; real export/conversion checks are in the saved audit.
    return 12.17985, 42.34290


def test_real_cell_retains_unknown_access_provenance_and_uncertainty_distinction():
    payload, audit = feature_circle(cell(), transform)
    assert payload['radius_m'] == 250
    assert audit['cell_corner_radius_m'] == pytest.approx(176.7766953)
    assert audit['native_cell_center'] == pytest.approx([267692.5174, 4691701.4831])
    assert payload['access'] == 'Unknown'
    assert 'permit arrangements' in payload['summary']
    assert 'not an entrance coordinate' in payload['uncertainty_method']
    assert 'source error is unknown' in payload['uncertainty_method']
    assert 'CC BY 4.0' in payload['summary']
    assert 'Modified' in payload['summary']
    assert len(payload['sources']) == 4
    params = parse_qs(urlsplit(payload['sources'][0]['url']).query)
    assert params['resourceId'] == ['catasto_delle_cavita_naturali.1']
    assert audit['catalogue_id'] == 'LA1289'


def test_keeps_distinct_caves_sharing_one_source_cell():
    a, b = cell(), cell('LA1290', feature_id=2)
    b['properties']['Nome'] = 'A separate named cavity'
    payloads, audit = build_lazio_batch(collection(a, b), transform)
    assert len(payloads) == 2
    assert payloads[0]['lat'] == payloads[1]['lat']
    assert payloads[0]['sources'][0]['url'] != payloads[1]['sources'][0]['url']
    assert audit['unique_source_cells'] == 1 and audit['shared_cells'] == 1
    assert all(r['records_in_same_source_cell'] == 2 for r in audit['records'])


def test_deduplicates_identical_record_only():
    a = cell()
    rows, audit = build_lazio_batch(collection(a, deepcopy(a)), transform)
    assert len(rows) == 1
    assert audit['exclusion_count'] == 1
    assert 'Exact duplicate' in audit['exclusions'][0]['reason']


def test_does_not_choose_between_conflicting_catalogue_records():
    a, b = cell(), cell(feature_id=2, x=267817.5174)
    rows, audit = build_lazio_batch(collection(a, b), transform)
    assert rows == [] and audit['exclusion_count'] == 2
    assert all('Conflicting' in r['reason'] for r in audit['exclusions'])


def test_rejects_reused_source_identifier_instead_of_linking_two_caves_to_one_record():
    a, b = cell(), cell('LA1290')
    rows, audit = build_lazio_batch(collection(a, b), transform)
    assert rows == [] and audit['exclusion_count'] == 2
    assert all('WFS feature identifier' in r['reason'] for r in audit['exclusions'])


@pytest.mark.parametrize('bad_id', ['../1', 'other.1', 'catasto_delle_cavita_naturali.0', '', None])
def test_record_links_only_address_the_known_public_layer(bad_id):
    with pytest.raises(ValueError):
        record_url(bad_id)


@pytest.mark.parametrize('geometry', [
    None, {'type': 'Point', 'coordinates': [267692, 4691701]},
    {'type': 'MultiPolygon', 'coordinates': []},
    {'type': 'MultiPolygon', 'coordinates': [[], []]},
    {'type': 'Polygon', 'coordinates': []},
    {'type': 'Polygon', 'coordinates': [[], []]},
    {'type': 'Polygon', 'coordinates': [[[1, 2], [1, 2]]]},
])
def test_rejects_points_missing_cells_and_disconnected_geometry(geometry):
    with pytest.raises(ValueError):
        square_bounds(geometry)


@pytest.mark.parametrize('replacement', [[float('nan'), 4691826], [True, 4691826], [1, 2, 3]])
def test_rejects_nonfinite_or_invalid_vertex(replacement):
    geometry = cell()['geometry']
    geometry['coordinates'][0][0][1] = replacement
    with pytest.raises(ValueError):
        square_bounds(geometry)


def test_rejects_unclosed_trapezoid_and_wrong_resolution():
    for point_index, delta in [(4, .1), (1, 1), (2, 250)]:
        geometry = cell()['geometry']
        geometry['coordinates'][0][0][point_index][0] += delta
        with pytest.raises(ValueError):
            square_bounds(geometry)


@pytest.mark.parametrize('crs', ['EPSG:4326', 'EPSG:32633', '', None])
def test_requires_explicit_native_datum(crs):
    document = collection(cell())
    document['crs']['properties']['name'] = crs
    with pytest.raises(ValueError):
        build_lazio_batch(document, transform)


def test_partial_export_fails_instead_of_appearing_complete():
    document = collection(cell())
    document['numberMatched'] = 2149
    with pytest.raises(ValueError, match='Incomplete'):
        build_lazio_batch(document, transform)


def test_one_bad_record_is_counted_without_losing_valid_records():
    bad = cell('LA2', feature_id=2)
    bad['properties']['Nome'] = None
    rows, audit = build_lazio_batch(collection(cell(), bad), transform)
    assert len(rows) == 1
    assert audit['source_features'] == 2 and audit['exclusion_count'] == 1


@pytest.mark.parametrize('floor', [0, 249, True, 5001, float('nan')])
def test_public_floor_must_be_explicit_bounded_and_at_least_250(floor):
    with pytest.raises(ValueError):
        feature_circle(cell(), transform, minimum_radius=floor)


@pytest.mark.parametrize('position', [(42, 12), (0, 0), (float('nan'), 42), (12, float('inf'))])
def test_rejects_swapped_axes_or_failed_coordinate_conversion(position):
    with pytest.raises(ValueError):
        feature_circle(cell(), lambda x, y: position)


def test_unfamiliar_actual_native_cells_use_their_own_center():
    # Factual extracts from WFS .1075 (LA551) and .2149 (LA2181), not name rules.
    seen = []
    def capture(x, y):
        seen.append([x, y])
        return transform(x, y)
    for catalogue_id, fid, x, y in [
        ('LA551', 1075, 340317.5174, 4604826.4831),
        ('LA2181', 2149, 315067.5174, 4705576.4831),
    ]:
        feature_circle(cell(catalogue_id, fid, x, y), capture)
    assert seen[0] == pytest.approx([340442.5174, 4604951.4831])
    assert seen[1] == pytest.approx([315192.5174, 4705701.4831])


def test_polygon_form_is_supported_without_mutating_raw_source():
    feature = cell()
    geometry = feature['geometry']
    geometry['coordinates'] = geometry['coordinates'][0]
    geometry['type'] = 'Polygon'
    before = deepcopy(feature)
    feature_circle(feature, transform)
    assert feature == before
