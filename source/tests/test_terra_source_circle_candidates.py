from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from terra_source_circle_candidates import extract_candidates, route_circle, scaled_map_circle


def source(title, *snippets):
    return {'source_id': 'test', 'url': 'https://example.test/cave', 'kind': 'government',
            'title': title, 'hints': [{'excerpt': text, 'locator': 'Page text'} for text in snippets]}


def test_real_missed_drive_heading_retains_separate_surface_walk():
    record = source('Balcony Cave', 'Distance from visitor center: 2.8 mile drive.',
                    'You must hike out to cave: ~0.2 miles.', 'Length: 2,903 feet.')
    candidates = extract_candidates(record)
    assert len(candidates) == 1
    assert (candidates[0]['distance_value'], candidates[0]['distance_unit']) == (2.8, 'mi')
    assert candidates[0]['additional_walk_candidates'][0]['distance_value'] == .2
    assert not {'lat', 'lon', 'radius_m'} & candidates[0].keys()


def test_unfamiliar_drive_does_not_depend_on_park_or_cave_name():
    result = extract_candidates(source('Quartz Cavern', 'Distance from North Trailhead: 4.5 km by car.'))
    assert len(result) == 1 and result[0]['anchor_role'] == 'North Trailhead'
    assert result[0]['distance_value'] == 4.5


@pytest.mark.parametrize('record', [
    source('Cave guide', 'The tunnel is a 2.8 mile drive long.'),
    source('Park overview', 'Distance from visitor center: 2.8 mile drive.'),
    source('Example Cave', 'Distance from town: 2.8 mile drive.'),
    source('Example Cave', 'Distance from visitor center: 100 mile drive.'),
    source('Example Cave', 'Underground length: 2.8 miles. The cave has a 500 foot drop.'),
])
def test_rejects_unbounded_or_non_landmark_measurements(record):
    assert extract_candidates(record) == []


def test_original_walking_reader_is_preserved():
    result = extract_candidates(source('Example Cave', 'Distance from visitor center: 524 foot walk.'))
    assert len(result) == 1 and result[0]['mode'] == 'surface route'


def test_route_bound_adds_explicit_segments_and_allowance_without_changing_center():
    result = route_circle(lat=41.7, lon=-121.5, anchor='Published visitor center',
                          segments=[{'value': 2.8, 'unit': 'mi'}, {'value': .2, 'unit': 'mi'}], margin_m=100)
    assert result['radius_m'] == 4950
    assert (result['lat'], result['lon']) == (41.7, -121.5)
    assert 'reviewer-chosen' in result['uncertainty_method']
    assert 'entrance accuracy is unverified' in result['uncertainty_method']


@pytest.mark.parametrize('change', [{'lat': float('nan')}, {'lon': float('inf')},
                                    {'margin_m': -1}, {'segments': []}])
def test_route_bound_rejects_missing_or_nonfinite_inputs(change):
    kwargs = dict(lat=35, lon=-85, anchor='Landmark', segments=[{'value': 1, 'unit': 'km'}], margin_m=100)
    with pytest.raises(ValueError):
        route_circle(**(kwargs | change))


def test_scaled_map_applies_north_scale_and_envelopes_multiple_markers():
    kwargs = dict(lat=40, lon=-100, anchor_pixel=[100, 100], metres_per_pixel=2,
                  target_pixels=[[150, 200], [250, 200]], allowance_m=250)
    result = scaled_map_circle(**kwargs)
    assert result['lat'] < 40 and result['lon'] > -100
    assert result['radius_m'] == 350 and result['map_marker_spread_m'] == 100
    assert scaled_map_circle(**(kwargs | {'clockwise_from_north': 180}))['lat'] > 40


@pytest.mark.parametrize('change', [{'target_pixels': [[float('nan'), 3]]},
                                    {'target_pixels': [[10000, 10000]]},
                                    {'metres_per_pixel': 0}, {'allowance_m': 0}])
def test_scaled_map_rejects_unusable_or_nonlocal_measurements(change):
    kwargs = dict(lat=40, lon=-100, anchor_pixel=[100, 100], metres_per_pixel=2,
                  target_pixels=[[150, 200]], allowance_m=250)
    with pytest.raises(ValueError):
        scaled_map_circle(**(kwargs | change))
