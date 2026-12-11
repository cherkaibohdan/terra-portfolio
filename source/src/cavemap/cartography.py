"""Small, inert symbol vocabulary for manually edited cave-map drafts.

The meanings follow the official Therion documentation linked below.  The
glyphs are our own simplified drawing convention, not a certified UIS/NSS
symbol set, and do not establish that a feature exists.  A water/sump glyph is
a point annotation; its oval is not a measured water boundary.

Coordinates are nominal metres in the draft's local x/y model frame.  Glyphs
point along +X at rotation=0; positive rotation is counterclockwise in that
frame.  The containing plan normally flips model +Y to screen-up.  Labels
counter-flip their local Y so the letters remain readable.

``symbol_library`` is also consumed by the offline browser editor.  Keeping
the geometry in declarative, inert descriptors prevents a second JavaScript
implementation from drifting away from the Python export.
"""

from __future__ import annotations

import copy
import math
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping

SVG = 'http://www.w3.org/2000/svg'
CONVENTION = 'Terra manual glyphs v1; Therion-informed meanings; not a certified symbol set'
SOURCE_URLS = (
    'https://therion.speleo.sk/wiki/tbe:wiki2',
    'https://therion.speleo.sk/wiki/drawingchecklist',
)

_STATUS_STYLES = {
    'unreviewed': {'stroke': '#986400', 'color': '#986400'},
    'accepted': {'stroke': '#17212a', 'color': '#17212a'},
    'rejected': {'stroke': '#7b8490', 'color': '#7b8490', 'display': 'none'},
}
_BASE_STYLE = {'fill': 'none', 'stroke-linecap': 'round', 'stroke-linejoin': 'round'}


def _path(d: str, **attrs: str) -> dict:
    return {'tag': 'path', 'attrs': {'d': d, **attrs}}


_GLYPHS = {
    'boulder': {
        'label': 'Boulder / rock',
        'description': 'Manually placed rock symbol; shape and size are schematic, not a surveyed outline.',
        'children': [
            _path('M -.48,-.22 L -.26,.37 L .18,.43 L .48,.12 L .3,-.38 L -.48,-.22 Z'),
            _path('M -.26,.37 L -.04,.02 L .48,.12 M -.04,.02 L .3,-.38'),
        ],
    },
    'water': {
        'label': 'Water pool',
        'description': 'Manually indicated water; symbolic oval is not its measured boundary.',
        'children': [
            {'tag': 'ellipse', 'attrs': {'cx': '0', 'cy': '0', 'rx': '.5', 'ry': '.34', 'fill': '#e6f2f7'}},
            _path('M -.34,-.1 C -.23,-.01 -.13,-.19 0,-.1 C .13,-.01 .23,-.19 .34,-.1 '
                  'M -.34,.1 C -.23,.19 -.13,.01 0,.1 C .13,.19 .23,.01 .34,.1'),
        ],
    },
    'sump': {
        'label': 'Sump',
        'description': 'Manually indicated sump; symbolic oval is not a measured submerged passage.',
        'children': [
            {'tag': 'ellipse', 'attrs': {'cx': '0', 'cy': '0', 'rx': '.5', 'ry': '.34', 'fill': '#bbd9e6'}},
            _path('M -.41,-.18 L -.14,.31 M -.2,-.31 L .17,.31 M .11,-.31 L .41,.18'),
        ],
    },
    'flow': {
        'label': 'Water flow',
        'description': 'Manually indicated water-flow direction; arrow points along +X at zero rotation.',
        'children': [
            _path('M -.5,0 L .5,0 M .25,.18 L .5,0 L .25,-.18'),
            _path('M -.48,-.17 C -.39,-.09 -.29,-.25 -.2,-.17'),
        ],
    },
    'slope': {
        'label': 'Down-slope',
        'description': 'Manually indicated downhill direction; +X at zero rotation. Not a measured gradient.',
        'children': [
            _path('M -.5,0 L .5,0 M .25,.18 L .5,0 L .25,-.18'),
            _path('M -.38,-.22 L -.38,.22 M -.16,-.16 L -.16,.16 M .06,-.1 L .06,.1'),
        ],
    },
    'label': {
        'label': 'Text label',
        'description': 'Literal user text; no markup, measured station, or measurement is implied.',
        'children': [
            {'tag': 'text', 'attrs': {'x': '0', 'y': '0', 'transform': 'scale(1,-1)',
                                    'font-family': 'sans-serif', 'font-size': '.45',
                                    'fill': 'currentColor', 'stroke': 'none'}},
        ],
    },
}


def symbol_library() -> dict:
    """Return JSON-serializable glyph data, including shared rendering styles.

    Each descriptor has ``tag`` and string ``attrs``; no raw SVG, event
    handlers, references, or active content.  A label descriptor's text must
    be set using DOM ``textContent`` (or ElementTree ``.text``), never HTML.
    The editor uses ``stroke_width_px / (pixels_per_m * annotation.size)``
    for the normalized group's stroke width.
    """
    result = copy.deepcopy(_GLYPHS)
    for item in result.values():
        item.update(stroke_width_px=1.4, base_style=copy.deepcopy(_BASE_STYLE),
                    style_by_status=copy.deepcopy(_STATUS_STYLES),
                    source_urls=list(SOURCE_URLS), convention=CONVENTION)
    return result


def _number(value, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a finite number')
    try:
        value = float(value)
    except (OverflowError, ValueError) as error:
        raise ValueError(f'{name} must be finite and within supported bounds') from error
    if not math.isfinite(value) or abs(value) > 1e9 or (positive and value <= 0):
        raise ValueError(f'{name} must be finite and within supported bounds')
    return value


def validate_annotation(annotation: Mapping) -> dict:
    """Validate and copy the renderer fields of a ``terra-review-2`` annotation.

    This is a rendering boundary, not a review-file/source-binding validator.
    Timestamps and any audit fields are preserved for that separate validator.
    """
    if not isinstance(annotation, Mapping):
        raise ValueError('annotation must be an object')
    item = dict(annotation)
    if not isinstance(item.get('id'), str) or not re.fullmatch(r'manual-[A-Za-z0-9_-]{1,72}', item['id']):
        raise ValueError('annotation id must be a safe manual- identifier')
    if not isinstance(item.get('kind'), str) or item['kind'] not in _GLYPHS:
        raise ValueError('unsupported manual annotation kind')
    if not isinstance(item.get('status'), str) or item['status'] not in _STATUS_STYLES:
        raise ValueError('unsupported annotation review status')
    if item.get('provenance') != 'manual':
        raise ValueError('manual symbols require explicit manual provenance')
    for key in ('x', 'y', 'rotation'):
        item[key] = _number(item.get(key), key)
    item['size'] = _number(item.get('size'), 'size', positive=True)
    if not .02 <= item['size'] <= 20:
        raise ValueError('symbol size must be between 0.02 and 20 nominal metres')
    text = item.get('text', '')
    if not isinstance(text, str) or len(text) > 200 or any(
        (ord(c) < 32 and c not in '\t\n\r') or 0xd800 <= ord(c) <= 0xdfff or ord(c) in (0xfffe, 0xffff)
        for c in text
    ):
        raise ValueError('annotation text must be at most 200 literal characters')
    if item['kind'] == 'label' and not text.strip():
        raise ValueError('label text must not be empty')
    if item['kind'] != 'label' and text:
        raise ValueError('only label annotations may contain text')
    item['text'] = text
    return item


def render_annotation(annotation: Mapping, pixels_per_m: float = 28) -> ET.Element:
    """Return an SVG group in model coordinates for one manual annotation.

    Rejected annotations remain as hidden groups so provenance is retained.
    Accepted is a cartographic decision only; it does not imply map validation.
    The outer plan transform must use ``scale(pixels_per_m, -pixels_per_m)``.
    """
    item = validate_annotation(annotation)
    ppm = _number(pixels_per_m, 'pixels_per_m', positive=True)
    if ppm < 1e-3:
        raise ValueError('pixels_per_m must be at least 0.001')
    glyph = symbol_library()[item['kind']]
    attrs = {
        'id': item['id'], 'data-annotation-kind': item['kind'],
        'data-review-status': item['status'], 'data-provenance': 'manual',
        'transform': f'translate({item["x"]:.17g},{item["y"]:.17g}) rotate({item["rotation"]:.17g}) scale({item["size"]:.17g})',
        **glyph['base_style'], **glyph['style_by_status'][item['status']],
        'stroke-width': f'{glyph["stroke_width_px"] / (ppm * item["size"]):.17g}',
    }
    group = ET.Element(f'{{{SVG}}}g', attrs)
    ET.SubElement(group, f'{{{SVG}}}title').text = f'{glyph["label"]} — manual, {item["status"]}'
    ET.SubElement(group, f'{{{SVG}}}desc').text = glyph['description'] + ' ' + CONVENTION
    for descriptor in glyph['children']:
        child = ET.SubElement(group, f'{{{SVG}}}{descriptor["tag"]}', descriptor['attrs'])
        if descriptor['tag'] == 'text':
            child.text = item['text']
    return group


def append_symbol_legend(parent: ET.Element, x: float, y: float, *,
                         pixels_per_m: float = 28, columns: int = 3,
                         column_width: float = 230) -> tuple[float, float]:
    """Append a glyph-key panel in *sheet pixels*; return its width and height.

    Legend symbols are explicit examples, never injected into cave geometry.
    ``pixels_per_m`` controls example icon width only, not any model scale.
    """
    x, y = _number(x, 'x'), _number(y, 'y')
    icon_size = _number(pixels_per_m, 'pixels_per_m', positive=True)
    column_width = _number(column_width, 'column_width', positive=True)
    if isinstance(columns, bool) or not isinstance(columns, int) or not 1 <= columns <= 6:
        raise ValueError('legend columns must be between 1 and 6')
    group = ET.SubElement(parent, f'{{{SVG}}}g', {
        'transform': f'translate({x:.6g},{y:.6g})', 'data-provenance': 'legend-examples',
        'fill': '#17212a', 'stroke': 'none', 'font-family': 'sans-serif',
    })
    ET.SubElement(group, f'{{{SVG}}}text', {'x': '0', 'y': '0', 'font-size': '12',
        'font-family': 'sans-serif'}).text = 'MANUAL SYMBOL KEY / add only from evidence'
    for i, (kind, glyph) in enumerate(symbol_library().items()):
        cx, cy = (i % columns) * column_width, 27 + (i // columns) * 34
        icon = ET.SubElement(group, f'{{{SVG}}}g', {
            'transform': f'translate({cx + icon_size/2:.6g},{cy:.6g}) scale({icon_size:.6g},{-icon_size:.6g})',
        })
        rendered = render_annotation({'id': f'manual-legend-{kind}', 'kind': kind,
            'x': 0, 'y': 0, 'rotation': 0, 'size': 1, 'text': 'Aa' if kind == 'label' else '',
            'status': 'accepted', 'provenance': 'manual'}, pixels_per_m=icon_size)
        rendered.attrib.pop('id')
        rendered.set('data-provenance', 'legend-example')
        rendered.set('data-review-status', 'example')
        rendered.find(f'{{{SVG}}}title').text = glyph['label'] + ' — legend example'
        icon.append(rendered)
        ET.SubElement(group, f'{{{SVG}}}text', {'x': str(cx + icon_size + 13),
            'y': str(cy + 4), 'font-size': '11', 'font-family': 'sans-serif'}).text = glyph['label']
    height = 27 + math.ceil(len(_GLYPHS) / columns) * 34
    ET.SubElement(group, f'{{{SVG}}}text', {'x': '0', 'y': str(height), 'font-size': '10',
        'font-family': 'sans-serif'}).text = (
        'Amber: unreviewed manual mark. Dark: accepted mark. Symbols do not validate geometry or safety.')
    return columns * column_width, height + 8
