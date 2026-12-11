from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.leads.distance_clues import distance_circle, extract_distance_clues


def source(text, title='Example Cave north entrance', **overrides):
    return {
        'source_id': 'src-example', 'url': 'https://example.test/park/maps.pdf', 'title': title,
        'kind': 'government', 'hints': [{'excerpt': text, 'locator': 'Page 2'}], **overrides,
    }


@pytest.mark.parametrize(('phrase', 'amount', 'unit'), [
    ('Park at the Tunnel Campground and walk 0.5 miles to the tunnel.', 0.5, 'mi'),
    ('A 1.5-mile paved trail climbs 1,092 feet from the visitor center to the cave.', 1.5, 'mi'),
    ('Distance from East Trailhead to East Tunnel Portal: 3,346 ft.', 3346, 'ft'),
    ('East Trail to Tunnel Entrance: 0.63 miles with a gentle grade.', 0.63, 'mi'),
    ('The cavern entrance is about 0.5–1 km north of the parking area.', 1, 'km'),
    ('Walk a third of a mile from the visitor centre to the cave entrance.', 1 / 3, 'mi'),
    ('Cave entrance lies roughly ¼ mile beyond the bridge.', 0.25, 'mi'),
    ('The cave is no more than 30 yards past the trailer parking lot.', 30, 'yd'),
    ('Distance from visitor center: 524 foot walk.', 524, 'ft'),
    ('Distance from visitor center: 2.8 mile drive.', 2.8, 'mi'),
    ('Distance from North Trailhead: 4.5 km by car.', 4.5, 'km'),
    ('Follow the path behind the visitor center. The walk along this path travels 0.25 miles.', 0.25, 'mi'),
])
def test_extracts_a_named_anchor_and_reported_distance_without_choosing_coordinates(phrase, amount, unit):
    clues = extract_distance_clues(source(phrase))
    assert len(clues) == 1
    clue = clues[0]
    assert clue['distance_value'] == pytest.approx(amount)
    assert clue['distance_unit'] == unit
    assert (clue['source_id'], clue['locator'], clue['url']) == (
        'src-example', 'Page 2', 'https://example.test/park/maps.pdf',
    )
    assert clue['target'].lower().endswith(('cave', 'tunnel', 'entrance', 'portal'))
    assert not {'lat', 'lon', 'radius_m'} & clue.keys()


@pytest.mark.parametrize('phrase', [
    'The tunnel is 3,118 feet long.',
    'The hike rises 1,092 feet from the visitor center.',
    'The cave is a few minutes north of the campground.',
    'It is a 2.3-mile trail from the cave entrance to the visitor center.',
    'Park at the trailhead and walk 300 m to the Cave Visitor Center.',
    'There is at least a 1 mile trail from the parking area to the cave mouth.',
    'From the parking lot, walk 100 m to the water source.',
    'The cave is over 1 mile from the campground.',
    'The trail is 500 metres from the parking area, inside the cave.',
    'The regional visitor guide records 500 km of route from the bridge to the tunnel.',
])
def test_rejects_non_spatial_unbounded_or_reverse_clues(phrase):
    assert extract_distance_clues(source(phrase)) == []


def test_ambiguous_heading_without_target_and_unsupported_source_are_skipped():
    phrase = 'Distance from the campground: 2 mile walk.'
    assert extract_distance_clues(source(phrase, title='Park guide')) == []
    assert extract_distance_clues(source(phrase, url='file:///tmp/map.pdf')) == []


def draft(**changes):
    return {
        'lat': 35.5, 'lon': -83.4, 'margin_m': 80, 'anchor_role': ' North Trailhead ',
        'distance_value': '1 1/2', 'distance_unit': 'miles', **changes,
    }


def test_circle_converts_reported_distance_and_uses_margin():
    circle = distance_circle(draft())
    assert (circle['lat'], circle['lon'], circle['radius_m']) == (35.5, -83.4, 2495)
    assert 'North Trailhead' in circle['uncertainty_method']
    assert '1.5 mi' in circle['uncertainty_method']
    assert '80 m' in circle['uncertainty_method']


@pytest.mark.parametrize('inputs', [
    {'lat': float('nan')}, {'lat': 88}, {'lon': 181}, {'margin_m': -2},
    {'anchor_role': ' '}, {'distance_unit': 'minutes'}, {'distance_value': '2/0'},
    {'distance_value': True}, {'distance_value': float('inf')}, {'distance_value': 0},
    {'distance_value': 33, 'distance_unit': 'miles'},
])
def test_circle_rejects_invalid_or_unbounded_inputs(inputs):
    with pytest.raises(ValueError):
        distance_circle(draft(**inputs))
