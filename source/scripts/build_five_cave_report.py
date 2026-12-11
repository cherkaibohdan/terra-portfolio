#!/usr/bin/env python3
"""Build a private offline comparison from verified current mesh draft artifacts.

Input configuration contains private reference crops and scan/view assignments.
It and all generated maps belong under ignored data/, never in a public site.
No geometry is resampled: scoring reads the delivered SVG's exact plan rings.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import shutil
import sys
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from cavemap.map_agreement import aggregate, extract_draft_polygons, fit, fit_complementary, map_mask
from cavemap.validation import inspect_draft
from render_cave_report import render_gallery, render_comparison, contact_sheet

NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', NS)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def local_path(value):
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def verify_drafts(drafts, cases):
    """Reject stale, edited or differently generated artifacts before scoring."""
    inputs = json.loads((drafts / 'inputs.private.json').read_text())
    verified = {}
    for case in sorted(cases):
        if Path(case).name != case or case not in inputs:
            raise ValueError('invalid or unmapped draft case')
        source = local_path(inputs[case])
        folder = drafts / case
        report = inspect_draft(folder)
        if report['artifact_integrity'] != 'matched' or report['status'] == 'blocked':
            raise ValueError(f'{case}: draft integrity or declared control validation failed')
        manifest = json.loads((folder / 'manifest.json').read_text())
        if digest(source) != manifest['source_sha256']:
            raise ValueError(f'{case}: source differs from draft manifest')
        fingerprints = manifest.get('pipeline_sha256')
        if not isinstance(fingerprints, dict) or not fingerprints:
            raise ValueError(f'{case}: no generation source fingerprints')
        for name, expected in fingerprints.items():
            if Path(name).name != name or digest(ROOT / 'src/cavemap' / name) != expected:
                raise ValueError(f'{case}: current generation module differs: {name}')
        # Newly added comparison modules are recorded separately; they did not
        # participate in mesh generation and cannot invalidate unchanged inputs.
        verified[case] = {'source_sha256': manifest['source_sha256'],
                          'manifest_sha256': digest(folder / 'manifest.json'),
                          'outputs': manifest['outputs'],
                          'generation_pipeline_sha256': fingerprints,
                          'integrity': report}
    return verified


def metric_units(metrics, ppm):
    result = dict(metrics)
    for key in ('boundary_mean', 'boundary_p95'):
        value = result[key + '_px']
        result[key + '_m'] = value / ppm if value is not None else None
    return result


def seal_report(out):
    """Record delivered file integrity without claiming geometric validation."""
    outputs = {p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob('*'))
               if p.is_file() and p.name != 'report-manifest.json'}
    (out / 'report-manifest.json').write_text(json.dumps({
        'schema': 'terra-private-comparison-1',
        'meaning': 'Content hashes only; no independent accuracy or navigation validation.',
        'outputs': outputs}, indent=2) + '\n')


def svg_node(parent, tag, text=None, **attrs):
    node = ET.SubElement(parent, '{' + NS + '}' + tag, {k.replace('_', '-'): str(v) for k, v in attrs.items()})
    if text is not None:
        node.text = str(text)
    return node


def transform_points(points, matrix):
    a, b, c, d, e, f = matrix
    return np.asarray(points) @ np.array([[a, b], [c, d]]) + [e, f]


def write_plan(cave, views, drafts, target):
    """Five editable map sheets; original scan sheets remain available too.

    Per-scan plan layers keep their original geometry, with only explicit fitted
    display transforms. Separate levels get separate panels, never false joins.
    """
    width, panel_height, header = 1160, 660, 110
    root = ET.Element('{' + NS + '}svg', {'width': str(width),
        'height': str(header + panel_height * len(views) + 110),
        'viewBox': f'0 0 {width} {header + panel_height * len(views) + 110}'})
    svg_node(root, 'title', cave['name'] + ' — current 2D draft')
    svg_node(root, 'desc', 'Private draft. Fitted scan placement is illustrative, not survey registration. '
        'Nominal model units treated as metres. Physical scale, north, connectivity and navigation unvalidated.')
    svg_node(root, 'rect', width='100%', height='100%', fill='white')
    svg_node(root, 'text', cave['name'] + ' | 2D draft', x=35, y=42, font_size=28, font_family='sans-serif', fill='#153b35')
    svg_node(root, 'text', 'PRIVATE REVIEW  ·  inferred boundaries  ·  scale and navigation unvalidated',
             x=35, y=71, font_size=15, font_family='sans-serif', fill='#795421')
    layers = ('observed-extent', 'walls', 'low-clearance', 'very-low-clearance', 'unresolved-roof',
              'breakdown', 'rubble', 'floor-change', 'ceiling-change', 'slope', 'sediment')
    for index, view in enumerate(views):
        top = header + index * panel_height
        sources, bounds = [], []
        for placed in view['placements']:
            file = drafts / placed['case'] / 'draft.svg'
            matrix = placed['pose']['model_to_reference_px']
            rings = extract_draft_polygons(file, 'observed-extent')
            bounds.extend(transform_points(ring, matrix) for ring in rings)
            sources.append((placed, ET.parse(file).getroot()))
        points = np.vstack(bounds)
        low, high = points.min(0) - 12, points.max(0) + 12
        span = np.maximum(high - low, 1)
        zoom = min((width - 90) / span[0], (panel_height - 125) / span[1])
        tx = (width - span[0] * zoom) / 2 - low[0] * zoom
        ty = top + 57 - low[1] * zoom
        svg_node(root, 'text', view['label'] + f"  |  fitted footprint agreement {100 * view['metrics']['iou']:.1f}/100",
                 x=35, y=top + 19, font_size=18, font_family='sans-serif', fill='#153b35')
        if len(sources) > 1:
            svg_node(root, 'text', 'Unregistered scan overlay: apparent joins and inner loops are not established cave geometry.',
                     x=35, y=top+43, font_size=13, font_family='sans-serif', fill='#795421')
        outer = svg_node(root, 'g', transform=f'translate({tx:.9f},{ty:.9f}) scale({zoom:.9f})')
        for scan_index, (placed, source) in enumerate(sources):
            matrix = placed['pose']['model_to_reference_px']
            ppm = view['px_per_m']
            for group in source:
                if group.tag != '{' + NS + '}g' or group.get('id') not in layers:
                    continue
                new = copy.deepcopy(group)
                layer = new.get('id')
                new.set('id', f"{view['id']}-{placed['case']}-{layer}")
                new.set('transform', 'matrix(' + ','.join(f'{v:.9f}' for v in matrix) + ')')
                for element in new.iter():
                    if element is not new and element.get('id'):
                        element.set('id', f"{view['id']}-{placed['case']}-{element.get('id')}")
                    # Original stroke widths/dashes were specified for 28 px/m.
                    for attribute in ('stroke-width', 'stroke-dasharray'):
                        if element.get(attribute):
                            values = element.get(attribute).replace(',', ' ').split()
                            element.set(attribute, ' '.join(str(float(v) * 28 / (ppm * zoom)) for v in values))
                if layer == 'observed-extent':
                    new.set('stroke', '#82928f')
                    new.set('stroke-width', str(1.3 / (ppm * zoom)))
                elif layer == 'walls':
                    new.set('fill', 'none')
                    new.set('fill-rule', 'evenodd')
                    new.set('stroke', '#154b40' if scan_index == 0 else '#3b5caa')
                    new.set('stroke-width', str(1.8 / (ppm * zoom)))
                outer.append(new)
        # Nominal metre bar is calculated from the retained model-to-pixel scale.
        length_m = 2 if (view['px_per_m'] * zoom * 2) < 350 else 1
        bar = length_m * view['px_per_m'] * zoom
        y = top + panel_height - 38
        svg_node(root, 'path', d=f'M 40,{y} L {40+bar},{y}', stroke='#183c34', stroke_width=3)
        svg_node(root, 'text', f'{length_m} m nominal', x=40, y=y+22, font_size=13, font_family='sans-serif')
        legend = ('Green/blue: separate scan walls   Grey: extent   Red/amber: review candidates'
                  if len(sources) > 1 else 'Green: inferred walls   Grey: scan extent   Red/amber: review candidates')
        svg_node(root, 'text', legend,
                 x=400, y=y+20, font_size=13, font_family='sans-serif', fill='#4e5552')
    footer = header + panel_height * len(views) + 20
    scan_count = len({placed['case'] for view in views for placed in view['placements']})
    note = ('Multiple scans were fitted to the reference; overlap and connectivity are unverified. '
            if scan_count > 1 else '') + 'Original per-scan sheets include profiles and cross-sections. See the comparison report for scoring scope.'
    for line, text in enumerate(textwrap.wrap(note, 135)):
        svg_node(root, 'text', text, x=35, y=footer+line*21, font_size=14, font_family='sans-serif', fill='#64542c')
    ET.ElementTree(root).write(target, encoding='utf-8', xml_declaration=True)


def build(config_path, drafts, out):
    config = json.loads(config_path.read_text())
    caves = config['caves']
    for cave in caves:
        for view in cave['views']:
            method = view.get('placement_method', 'independent')
            if method not in ('independent', 'complementary-hypothesis'):
                raise ValueError(f'Unknown placement_method: {method}')
    cases = {scan['case'] for cave in caves for view in cave['views'] for scan in view['scans']}
    verified = verify_drafts(drafts, cases)
    out.mkdir(parents=True, exist_ok=False)
    shutil.copy2(config_path, out / 'configuration.private.json')
    for case in sorted(cases):
        shutil.copytree(drafts / case, out / 'scans' / case)
    results = {'title': 'Five caves — current 2D drafts', 'date': config['date'],
        'pipeline_revision': config.get('pipeline_revision', 'source fingerprints recorded'),
        'score_definition': 'Fitted footprint agreement = 100 × intersection area / union area (IoU). '
            'Map scale is fixed from metre ticks; rotation and translation are optimized against the same reference. '
            'No reflection or scale fitting. This is descriptive agreement, not independent accuracy.',
        'limitations': config['limitations'], 'caves': [], 'verified_drafts': verified,
        'scorer_sha256': {str(p.relative_to(ROOT)): digest(p) for p in (
            ROOT/'src/cavemap/map_agreement.py', Path(__file__), ROOT/'scripts/render_cave_report.py')},
        'config_sha256': digest(config_path)}
    for cave in caves:
        output = {key: cave[key] for key in ('id', 'name', 'score_kind', 'provenance', 'notes')}
        output.update(views=[], scans=[], metrics=None)
        folder = out / cave['id']
        folder.mkdir()
        for view in cave['views']:
            ppm = view['px_per_m']
            image_path = local_path(view['image'])
            reference, diagnostics = map_mask(image_path, view['crop'], view.get('exclude', []))
            print(f"Scoring {cave['id']}/{view['id']} ...", flush=True)
            placements, details = [], []
            for scan in view['scans']:
                rings = extract_draft_polygons(drafts / scan['case'] / 'draft.svg', view.get('layer', 'walls'))
                if view.get('placement_method') == 'complementary-hypothesis' and placements:
                    metrics, pose, mask, offset = fit_complementary(reference, rings, ppm, placements)
                    # Per-scan metrics must describe that scan, not the union.
                    metrics = aggregate(reference, [(mask, offset)])[0]
                else:
                    metrics, pose, mask, offset = fit(reference, rings, ppm)
                placements.append((mask, offset))
                details.append({'case': scan['case'], 'label': scan['label'], 'pose': pose,
                    'offset_row_col': list(offset), 'metrics': metric_units(metrics, ppm)})
            metrics, M, D, origin = aggregate(reference, placements)
            sensitivity = {}
            for radius in diagnostics['areas_by_close_radius_px']:
                alternate, _ = map_mask(image_path, view['crop'], view.get('exclude', []), radii=(radius,))
                varied, _, _, _ = aggregate(alternate, placements)
                sensitivity[str(radius)] = varied['iou']
            with Image.open(image_path) as image:
                crop_image = image.convert('RGB').crop(view['crop'])
            images = render_comparison(crop_image, reference, M, D, origin, ppm,
                cave['name'] + ' — ' + view['label'], folder, view['id'])
            images = {key: cave['id'] + '/' + value for key, value in images.items()}
            entry = {'id': view['id'], 'label': view['label'], 'metrics': metric_units(metrics, ppm),
                     'images': images, 'placements': details, 'px_per_m': ppm,
                     'mask_extraction': diagnostics, 'mask_sensitivity_iou': sensitivity,
                     'reference_image_sha256': digest(image_path), 'notes': list(view.get('notes', [])),
                     'placement_method': view.get('placement_method', 'independent')}
            if entry['placement_method'] == 'complementary-hypothesis':
                entry['notes'].append('Alternative hypothesis: later scans fit previously unexplained reference area. '
                    'This can wrongly separate genuine overlap; physical registration and connectivity remain unverified.')
            lo, hi = min(sensitivity.values()), max(sensitivity.values())
            entry['notes'].append(f'Mask-extraction sensitivity: {lo*100:.1f}–{hi*100:.1f}/100 with the fitted pose held fixed. '
                                  'This is sensitivity to gap closing, not a confidence interval.')
            output['views'].append(entry)
            print(f"  IoU {metrics['iou']*100:.1f}; precision {metrics['precision']*100:.1f}; recall {metrics['recall']*100:.1f}", flush=True)
        scanned = {}
        for view in cave['views']:
            scanned.update({scan['case']: scan['label'] for scan in view['scans']})
        output['scans'] = [{'label': label, 'draft_svg': f'scans/{case}/draft.svg',
                            'review_html': f'scans/{case}/review.html'} for case, label in scanned.items()]
        if len(output['views']) == 1:
            output['metrics'] = output['views'][0]['metrics']
            output['images'] = output['views'][0]['images']
        write_plan(output, output['views'], drafts, folder / 'plan.svg')
        import pymupdf
        with pymupdf.open(folder / 'plan.svg') as document:
            document[0].get_pixmap().save(folder / 'plan.png')
        output.setdefault('images', {})['plan'] = cave['id'] + '/plan.png'
        output['scans'].insert(0, {'label': 'Cave 2D plan sheet (fitted display)', 'draft_svg': cave['id']+'/plan.svg'})
        results['caves'].append(output)
    (out / 'results.private.json').write_text(json.dumps(results, indent=2, allow_nan=False) + '\n')
    render_gallery(results, out)
    contact_sheet(results, out)
    seal_report(out)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--drafts', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    build(args.config.resolve(), args.drafts.resolve(), args.out.resolve())
