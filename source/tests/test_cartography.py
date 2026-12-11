"""Manual glyph rendering must preserve model frame, review state and inert text."""

import json
import math
import re
import xml.etree.ElementTree as ET

import pytest

from cavemap.cartography import (
    CONVENTION, SVG, append_symbol_legend, render_annotation, symbol_library,
    validate_annotation,
)


def annotation(**changes):
    return dict(id='manual-example', kind='boulder', x=2.5, y=-3.5,
                rotation=90, size=2, status='unreviewed', provenance='manual',
                text='', created_at='2026-09-28T12:00:00Z', **changes)


def test_library_is_inert_json_and_not_shared_mutable_state():
    library = symbol_library()
    assert set(library) == {'boulder', 'water', 'sump', 'flow', 'slope', 'label'}
    assert json.loads(json.dumps(library)) == library
    for glyph in library.values():
        assert 'not a certified' in glyph['convention']
        assert all(url.startswith('https://therion.speleo.sk/') for url in glyph['source_urls'])
        for child in glyph['children']:
            assert child['tag'] in {'path', 'ellipse', 'text'}
            assert all(not key.startswith('on') and 'href' not in key for key in child['attrs'])
            assert all('url(' not in value for value in child['attrs'].values())
    library['boulder']['children'].clear()
    library['water']['style_by_status']['accepted']['stroke'] = 'invalid'
    assert symbol_library()['boulder']['children']
    assert symbol_library()['water']['style_by_status']['accepted']['stroke'] != 'invalid'


def test_renderer_uses_shared_glyphs_and_model_transform():
    for kind, spec in symbol_library().items():
        item = annotation()
        item.update(kind=kind, text='literal' if kind == 'label' else '')
        group = render_annotation(item, pixels_per_m=28)
        assert group.get('transform') == 'translate(2.5,-3.5) rotate(90) scale(2)'
        assert group.get('data-provenance') == 'manual'
        assert group.get('data-review-status') == 'unreviewed'
        assert CONVENTION in group.find(f'{{{SVG}}}desc').text
        children = list(group)[2:]  # first two children are inert title/description
        assert [child.tag.split('}')[-1] for child in children] == [d['tag'] for d in spec['children']]
        assert [child.attrib for child in children] == [d['attrs'] for d in spec['children']]


def test_label_cannot_inject_svg_or_html_and_is_upright_in_y_up_plan():
    item = annotation()
    item.update(kind='label', text='<script>alert("x")</script> & <image href="evil">')
    group = render_annotation(item)
    parsed = ET.fromstring(ET.tostring(group))
    child = parsed.find(f'{{{SVG}}}text')
    assert child.text == item['text']
    assert child.get('transform') == 'scale(1,-1)'
    assert not list(child)
    assert parsed.find(f'.//{{{SVG}}}script') is None
    assert parsed.find(f'.//{{{SVG}}}image') is None


def test_stroke_has_same_sheet_width_across_symbol_and_plan_scales():
    for ppm in (10, 28, 150):
        for size in (.02, .5, 2, 20):
            item = annotation()
            item['size'] = size
            group = render_annotation(item, pixels_per_m=ppm)
            assert float(group.get('stroke-width')) * size * ppm == pytest.approx(1.4)


def test_transform_roundtrips_large_coordinate_submillimetre_offsets_exactly():
    item = annotation()
    item.update(x=999999.123456789, y=-999998.987654321,
                rotation=89.12345678901234, size=.6123456789012345)
    group = render_annotation(item, pixels_per_m=28.1234567890123)
    values = [float(value) for value in re.findall(r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?', group.get('transform'))]
    # Exact float equality detects coordinate changes hidden by default relative
    # tolerances at large model translations (the former .9g lost 0.46 mm).
    assert values == [item['x'], item['y'], item['rotation'], item['size']]
    assert float(group.get('stroke-width')) == 1.4 / (28.1234567890123 * item['size'])


def test_rejected_annotations_hidden_without_discarding_provenance():
    item = annotation()
    item['status'] = 'rejected'
    group = render_annotation(item)
    assert group.get('display') == 'none'
    assert group.get('data-review-status') == 'rejected'
    assert group.get('id') == item['id']
    assert list(group)


@pytest.mark.parametrize('kind', ['flow', 'slope'])
@pytest.mark.parametrize('angle,expected_screen_direction', [(0, (1, 0)), (90, (0, -1)), (180, (-1, 0)), (-90, (0, 1))])
def test_directional_glyph_ccw_model_rotation_survives_screen_y_flip(kind, angle, expected_screen_direction):
    item = annotation()
    item.update(kind=kind, rotation=angle, size=1)
    group = render_annotation(item)
    # Read the generated transform and actual shared glyph shaft endpoints.
    rotation = float(re.search(r'rotate\(([^)]+)\)', group.get('transform')).group(1))
    shaft = group.find(f'{{{SVG}}}path').get('d')
    match = re.match(r'M ([-.\d]+),([-.\d]+) L ([-.\d]+),([-.\d]+)', shaft)
    x1, y1, x2, y2 = map(float, match.groups())
    dx, dy = x2 - x1, y2 - y1
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    screen_direction = (c * dx - s * dy, -(s * dx + c * dy))
    assert screen_direction == pytest.approx(expected_screen_direction, abs=1e-12)


@pytest.mark.parametrize('key,value', [
    ('id', 'station-1'), ('id', 'manual-<svg>'), ('id', 'manual-' + 'x' * 73),
    ('kind', 'station'), ('kind', []), ('provenance', 'detected'),
    ('status', 'validated'), ('status', []), ('x', float('nan')),
    ('y', float('inf')), ('x', True), ('rotation', '90'),
    ('x', 10 ** 400), ('rotation', -(10 ** 400)), ('size', 10 ** 400),
    ('size', 0), ('size', -.1), ('size', 101), ('text', 'unsupported rock label'),
])
def test_invalid_annotations_are_rejected(key, value):
    item = annotation()
    item[key] = value
    with pytest.raises(ValueError):
        render_annotation(item)


@pytest.mark.parametrize('value', ['', ' ', 'a' * 201, '\x00', '\ud800'])
def test_invalid_label_text_is_rejected(value):
    item = annotation()
    item.update(kind='label', text=value)
    with pytest.raises(ValueError):
        validate_annotation(item)


def test_oversized_render_scale_is_a_controlled_validation_error():
    with pytest.raises(ValueError, match='pixels_per_m'):
        render_annotation(annotation(), pixels_per_m=10 ** 400)


def test_validation_does_not_mutate_or_discard_audit_fields():
    item = annotation()
    valid = validate_annotation(item)
    assert valid['created_at'] == item['created_at']
    valid['text'] = 'different'
    assert item['text'] == ''


def test_legend_examples_do_not_claim_to_be_map_features_or_duplicate_ids():
    root = ET.Element(f'{{{SVG}}}svg')
    width, height = append_symbol_legend(root, 20, 40)
    assert width == 690
    assert height > 90
    append_symbol_legend(root, 20, 180)
    assert not [e for e in root.iter() if e.get('id')]
    glyphs = [e for e in root.iter() if e.get('data-provenance') == 'legend-example']
    assert len(glyphs) == 12
    assert all(e.get('data-review-status') == 'example' for e in glyphs)
    assert all('legend example' in e.find(f'{{{SVG}}}title').text for e in glyphs)
    assert 'do not validate' in ''.join(root.itertext())
