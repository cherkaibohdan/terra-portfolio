"""Publication-boundary tests for reviewed public US visitor records."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from terra_us_map_circles import build_batch, compile_record


@pytest.fixture
def example():
    review = {'layer': 'nps', 'object_id': 5289, 'expected_name': 'Mossy Cave',
              'name': 'Mossy Cave viewing area', 'kind': 'Cave', 'access': 'Viewpoint',
              'allow_public': True, 'reviewed_on': '2020-01-01',
              'review_note': 'Public visitor site and operator restrictions reviewed.',
              'coordinate_role': 'public viewing site', 'planning_allowance_m': 250,
              'mode': 'visitor_buffer', 'buffer_reason': 'chosen public visitor-site planning area',
              'operator_url': 'https://www.nps.gov/places/mossy-cave-wayside.htm',
              'operator_title': 'NPS Mossy Cave',
              'access_note': 'View from the trail; entering the cave is prohibited.'}
    feature = {'attributes': {'OBJECTID': 5289, 'POINAME': 'Mossy Cave',
                             'XYACCURACY': '>=5m and <14m', 'DATAACCESS': 'Unrestricted',
                             'PUBLICDISPLAY': 'Public Map Display'},
               'geometry': {'x': -112.11463263651514, 'y': 37.663630939270874}}
    return review, feature


def test_real_nps_accuracy_is_retained_without_claiming_buffer_is_measurement(example):
    review, feature = example
    record = compile_record(review, {('nps', 5289): feature})
    assert record['radius_m'] == 250
    assert '>=5m and <14m' in record['uncertainty_method']
    assert 'reviewer-chosen' in record['uncertainty_method']
    assert 'not source-reported accuracy' in record['uncertainty_method']
    assert record['sources'][1]['url'] == review['operator_url']
    assert 'prohibited' in record['summary']


@pytest.mark.parametrize('change', [
    {'allow_public': False}, {'review_note': ''}, {'coordinate_role': ''},
    {'buffer_reason': ''}, {'expected_name': 'Different cave'},
    {'planning_allowance_m': float('nan')}, {'planning_allowance_m': 249},
    {'operator_url': 'https://user:secret@example.com/cave'},
])
def test_unknown_source_points_do_not_become_unreviewed_or_false_precision_circles(example, change):
    review, feature = example
    feature['attributes']['XYACCURACY'] = 'Unknown'
    with pytest.raises(ValueError):
        compile_record(review | change, {('nps', 5289): feature})


@pytest.mark.parametrize('field,value', [('DATAACCESS', 'Restricted'),
                                      ('PUBLICDISPLAY', 'Do Not Display')])
def test_restricted_metadata_overrides_review_flag(example, field, value):
    review, feature = example
    feature['attributes'][field] = value
    with pytest.raises(ValueError, match='unrestricted public map'):
        compile_record(review, {('nps', 5289): feature})


def test_current_operator_closure_overrides_gis_open(example):
    review, feature = example
    review['operator_closed'] = True
    feature['attributes']['OPENTOPUBLIC'] = 'Yes'
    with pytest.raises(ValueError, match='closure'):
        compile_record(review, {('nps', 5289): feature})
    record = compile_record(review | {'access': 'Closed'}, {('nps', 5289): feature})
    assert record['access'] == 'Closed'


def test_surface_approach_adds_explicit_allowance_and_rejects_underground_length(example):
    review, feature = example
    review.update(mode='surface_route', surface_distance_m=804.672,
                  distance_role='surface approach', route_evidence='Half-mile surface trail from the visitor site.')
    record = compile_record(review, {('nps', 5289): feature})
    assert record['radius_m'] == 1100
    with pytest.raises(ValueError, match='Surface approach'):
        compile_record(review | {'distance_role': 'underground length'}, {('nps', 5289): feature})


def test_batch_rejects_duplicates_and_does_not_publish(example):
    review, feature = example
    output, audit = build_batch([review, deepcopy(review)], {'nps': {'features': [feature]}})
    assert len(output) == 1
    assert audit['published'] == audit['entrances_verified'] == 0
    assert audit['rejected'][0]['reason'] == 'Duplicate reviewed site'


def test_truncated_gis_response_is_not_silently_complete(example):
    review, feature = example
    with pytest.raises(ValueError, match='truncated'):
        build_batch([review], {'nps': {'features': [feature], 'exceededTransferLimit': True}})


def test_legacy_decimal_coordinate_fields_parse_and_nonfinite_values_fail(example):
    review, _ = example
    review.update(layer='usfs_legacy', object_id=1916, expected_name='Onyx Cave')
    feature = {'attributes': {'objectid': 1916, 'recareaname': 'Onyx Cave',
                              'latitude': '31.721980', 'longitude': '-110.760230'}}
    record = compile_record(review, {('usfs_legacy', 1916): feature})
    assert record['lat'] == 31.72198 and record['lon'] == -110.76023
    feature['attributes']['latitude'] = 'NaN'
    with pytest.raises(ValueError, match='latitude'):
        compile_record(review, {('usfs_legacy', 1916): feature})
