"""Bounded manual cartographic annotations; never inferred survey measurements.

Model coordinates use the original plan's nominal units. A manually placed
symbol is a cartographic assertion with explicit provenance, not a detector result.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
import math
import re
import xml.etree.ElementTree as ET

KINDS = ('boulder', 'water', 'sump', 'flow', 'slope', 'label')
STATUSES = ('unreviewed', 'accepted', 'rejected')
MAX_ANNOTATIONS = 2000
MAX_TEXT = 200
MAX_REVIEW_BYTES = 10 * 1024 * 1024
NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
SVG = '{http://www.w3.org/2000/svg}'
MANUAL_ID = re.compile(r'^manual-[A-Za-z0-9_-]{1,72}$')
ANNOTATION_KEYS = {'id', 'kind', 'x', 'y', 'rotation', 'size', 'text', 'status',
                   'provenance', 'created_at', 'changed_at'}


def plan_context(svg_text):
    """Read only Terra's translated, equally scaled plan layers.

    Unsupported/empty plans remain reviewable but cannot receive positioned edits.
    Half a model unit or 10% margin allows nearby labels without admitting clicks
    on a profile or section. Geometry coordinates, not the sheet, set these bounds.
    """
    root = ET.fromstring(svg_text)
    layers = [n for n in root if n.get('id') in ('walls', 'observed-extent')]
    points, transforms = [], []
    try:
        for layer in layers:
            if not len(layer):
                continue
            transform = layer.get('transform', '')
            m = re.fullmatch(r'\s*translate\(\s*(' + NUMBER + r')[,\s]+(' + NUMBER + r')\s*\)\s*scale\(\s*(' + NUMBER + r')[,\s]+(' + NUMBER + r')\s*\)\s*', transform)
            if not m:
                return {'enabled': False}
            tx, ty, sx, sy = map(float, m.groups())
            if not all(map(math.isfinite, (tx, ty, sx, sy))) or not 0 < sx <= 10000 or not math.isclose(sy, -sx):
                return {'enabled': False}
            transforms.append((transform, tx, ty, sx, sy))
            for node in layer:
                if node.tag != SVG + 'path' or node.get('transform'):
                    return {'enabled': False}
                d = node.get('d', '')
                if re.sub(NUMBER + r'|[MLZ]', '', d).strip(' ,\t\r\n'):
                    return {'enabled': False}
                nums = list(map(float, re.findall(NUMBER, d)))
                if len(nums) % 2 or not all(map(math.isfinite, nums)):
                    return {'enabled': False}
                points.extend(zip(nums[::2], nums[1::2]))
        if not points or not transforms or any(t[1:] != transforms[0][1:] for t in transforms):
            return {'enabled': False}
        xs, ys = zip(*points)
        lo_x, lo_y, hi_x, hi_y = min(xs), min(ys), max(xs), max(ys)
        margin = min(20., max(.5, .1 * max(hi_x-lo_x, hi_y-lo_y)))
        bounds = [lo_x-margin, lo_y-margin, hi_x+margin, hi_y+margin]
        if max(map(abs, bounds)) > 1_000_000:
            return {'enabled': False}
        return {'enabled': True, 'bounds': bounds, 'transform': transforms[0][0],
                'pixels_per_m': transforms[0][3]}
    except (ValueError, OverflowError):
        return {'enabled': False}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _date(value):
    if not isinstance(value, str) or len(value) > 40 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', value):
        return False
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
        return True
    except ValueError:
        return False


def validate_annotations(annotations, context, occupied_ids=()):
    """Return a detached canonical list or reject the whole input atomically."""
    if not isinstance(annotations, list) or len(annotations) > MAX_ANNOTATIONS:
        raise ValueError('Too many manual annotations or invalid annotation list')
    if annotations and not context.get('enabled'):
        raise ValueError('This draft has no supported plan for manual annotations')
    from .cartography import validate_annotation

    found = set(occupied_ids)
    clean = []
    for item in annotations:
        if not isinstance(item, dict) or set(item) != ANNOTATION_KEYS:
            raise ValueError('Invalid manual annotation fields')
        if not isinstance(item['id'], str) or not MANUAL_ID.fullmatch(item['id']) or item['id'] in found:
            raise ValueError('Invalid or duplicate manual annotation ID')
        if item['kind'] not in KINDS or item['status'] not in STATUSES or item['provenance'] != 'manual':
            raise ValueError('Invalid manual annotation kind, status or provenance')
        if not all(_number(item[key]) for key in ('x', 'y', 'rotation', 'size')):
            raise ValueError('Manual annotation coordinates must be finite numbers')
        x0, y0, x1, y1 = context['bounds']
        if not x0 <= item['x'] <= x1 or not y0 <= item['y'] <= y1:
            raise ValueError('Manual annotation lies outside this plan')
        if not -180 <= item['rotation'] <= 180 or not .02 <= item['size'] <= 20:
            raise ValueError('Manual annotation size or rotation is out of range')
        if not isinstance(item['text'], str) or len(item['text']) > MAX_TEXT or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', item['text']):
            raise ValueError('Invalid manual annotation label')
        if item['kind'] == 'label' and not item['text'].strip():
            raise ValueError('Label text must not be empty')
        if item['kind'] != 'label' and item['text']:
            raise ValueError('Only labels can contain text')
        if not _date(item['created_at']) or not _date(item['changed_at']):
            raise ValueError('Invalid manual annotation timestamp')
        validate_annotation(item)
        found.add(item['id'])
        clean.append(deepcopy(item))
    return clean


def validate_review(value, binding, context):
    """Validate a v1/v2 JSON review against the exact source draft binding."""
    if not isinstance(value, dict) or value.get('schema') not in ('terra-review-1', 'terra-review-2'):
        raise ValueError('Choose a Terra review JSON file')
    for key in ('source_sha256', 'draft_sha256', 'features_sha256', 'config_sha256'):
        if value.get(key) != binding[key]:
            raise ValueError('This review does not match this source and draft')
    canonical = lambda v: json.dumps(v, allow_nan=False, sort_keys=True, separators=(',', ':'))
    if canonical(value.get('config')) != canonical(binding['config']):
        raise ValueError('The saved review uses a different configuration')
    features = value.get('features')
    if not isinstance(features, list) or len(features) != len(binding['features']):
        raise ValueError('The saved review has a different feature set')
    known = {f['id']: f['kind'] for f in binding['features']}
    seen = set()
    cleaned = []
    for f in features:
        if (not isinstance(f, dict) or not isinstance(f.get('id'), str) or f['id'] not in known
                or f['id'] in seen or known[f['id']] != f.get('kind') or f.get('status') not in STATUSES):
            raise ValueError('The saved review contains invalid or duplicate decisions')
        if f.get('changed_at') is not None and not _date(f['changed_at']):
            raise ValueError('The saved review contains an invalid decision timestamp')
        seen.add(f['id'])
        cleaned.append({k: f.get(k) for k in ('id', 'kind', 'status', 'changed_at')})
    annotations = validate_annotations(value.get('annotations') if value['schema'] == 'terra-review-2' else [],
                                       context, binding.get('svg_ids', known))
    result = {k: deepcopy(value[k]) for k in ('source_sha256', 'draft_sha256', 'features_sha256', 'config_sha256', 'config')}
    result['status_definition'] = 'User cartographic decisions; not validated survey accuracy.'
    for key in ('review_started_at', 'saved_at'):
        if _date(value.get(key)):
            result[key] = value[key]
    result.update(schema='terra-review-2', features=cleaned, annotations=annotations,
                  complete=all(f['status'] != 'unreviewed' for f in cleaned + annotations))
    return result


def annotation_sheet_bounds(annotations, context, original_box):
    """Conservative layout box, leaving source scale and transforms untouched.

    Labels reserve one model glyph unit per Unicode scalar (font is 0.45 units).
    This intentionally overestimates text rather than clipping long annotations.
    """
    x, y, width, height = map(float, original_box)
    low_x, low_y, high_x, high_y = x, y, x + width, y + height
    if not annotations:
        return [x, y, width, height]
    transform = list(map(float, re.findall(NUMBER, context['transform'])))
    tx, ty, sx, sy = transform
    for item in annotations:
        if item['status'] == 'rejected':
            continue
        if item['kind'] == 'label':
            left, bottom, right, top = -.1, -.2, len(item['text']) + .2, .7
        else:
            left, bottom, right, top = -.7, -.7, .7, .7
        angle = math.radians(item['rotation'])
        c, s = math.cos(angle), math.sin(angle)
        for u, v in ((left, bottom), (left, top), (right, bottom), (right, top)):
            px = tx + sx * (item['x'] + item['size'] * (c*u-s*v))
            py = ty + sy * (item['y'] + item['size'] * (s*u+c*v))
            low_x, low_y = min(low_x, px-10), min(low_y, py-10)
            high_x, high_y = max(high_x, px+10), max(high_y, py+10)
    return [low_x, low_y, high_x-low_x, high_y-low_y]


def export_reviewed_svg(svg_text, feature_data, manifest_summary, review_document):
    """Apply a bound review to inert source SVG, without changing source geometry.

    Rejected features are omitted from geometry but remain in the embedded JSON.
    Manual geometry is on a separate layer in the original plan coordinate frame.
    The sheet may grow to avoid clipping added annotations; drawing scale is kept.
    """
    from .cartography import render_annotation
    from .draft_review import _safe_svg, _canonical, _digest

    ids = _safe_svg(svg_text)
    features = feature_data.get('features') if isinstance(feature_data, dict) else None
    if not isinstance(features, list):
        raise ValueError('feature_data must contain a features list')
    known = []
    seen = set()
    for f in features:
        if not isinstance(f, dict) or not isinstance(f.get('id'), str) or f['id'] in seen or f['id'] not in ids or ids[f['id']].tag != SVG+'g':
            raise ValueError('Feature IDs must identify unique complete SVG groups')
        if not isinstance(f.get('kind'), str) or not f['kind'] or len(f['kind']) > 120:
            raise ValueError('Invalid feature kind')
        known.append({'id': f['id'], 'kind': f['kind']})
        seen.add(f['id'])
    for identity in seen:
        if any(n.get('id') in seen for n in list(ids[identity].iter())[1:]):
            raise ValueError('Candidate groups must not contain other candidates')
    source_sha = manifest_summary.get('source_sha256')
    config = manifest_summary.get('config')
    if not isinstance(source_sha, str) or not re.fullmatch(r'[a-fA-F0-9]{64}', source_sha) or not isinstance(config, dict):
        raise ValueError('Source SHA-256 and generating configuration are required')
    binding = {'source_sha256': source_sha.lower(), 'draft_sha256': _digest(svg_text),
               'features_sha256': _digest(_canonical(feature_data)),
               'config_sha256': _digest(_canonical(config)), 'config': config,
               'features': known, 'svg_ids': list(ids)}
    context = plan_context(svg_text)
    review = validate_review(review_document, binding, context)
    root = ET.fromstring(svg_text)
    nodes = {n.get('id'): n for n in root.iter() if n.get('id')}
    parents = {child: parent for parent in root.iter() for child in parent}
    for f in review['features']:
        node = nodes[f['id']]
        if f['status'] == 'rejected':
            parents[node].remove(node)
        else:
            node.set('data-review-status', f['status'])
            node.set('data-provenance', 'inferred')
    manual_id = 'terra-manual-annotations'
    while manual_id in ids:
        manual_id += '-new'
    attrs = {'id': manual_id, 'data-provenance': 'manual', 'aria-label': 'Manual annotations',
             'data-unreviewed-count': str(sum(a['status'] == 'unreviewed' for a in review['annotations'])),
             'data-rejected-count': str(sum(a['status'] == 'rejected' for a in review['annotations']))}
    if context['enabled']:
        attrs['transform'] = context['transform']
    layer = ET.SubElement(root, SVG+'g', attrs)
    for annotation in review['annotations']:
        if annotation['status'] != 'rejected':
            layer.append(render_annotation(annotation, context['pixels_per_m']))
    if review['annotations']:
        box_text = root.get('viewBox', '')
        box = list(map(float, re.findall(NUMBER, box_text)))
        if len(box) != 4 or not all(map(math.isfinite, box)) or min(box[2:]) <= 0:
            raise ValueError('Reviewed SVG requires a finite original viewBox')
        old_box = box[:]
        old_width = float(root.get('width', str(box[2])))
        old_height = float(root.get('height', str(box[3])))
        if not all(map(math.isfinite, (old_width, old_height))) or min(old_width, old_height) <= 0:
            raise ValueError('Reviewed SVG requires finite positive sheet dimensions')
        box = annotation_sheet_bounds(review['annotations'], context, box)
        root.set('viewBox', ' '.join(f'{n:.12g}' for n in box))
        root.set('width', f'{box[2]*old_width/old_box[2]:.12g}')
        root.set('height', f'{box[3]*old_height/old_box[3]:.12g}')
    metadata = ET.Element(SVG+'metadata', {'data-terra-review': 'terra-review-2'})
    metadata.text = json.dumps(review, ensure_ascii=True, allow_nan=False, sort_keys=True)
    root.insert(0, metadata)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='unicode')
