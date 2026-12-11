"""One local mesh-to-editable-draft workflow with explicit evidence and omissions."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import platform
import resource
import subprocess
import time
import xml.etree.ElementTree as ET

import numpy as np

from .io import voxel_downsample
from .mesh_geometry import load_mesh, mesh_from_arrays, classify_surfaces, sample_mesh_surface
from .mesh_sections import slice_mesh, profile_mesh
from .mesh_symbols import detect_mesh_candidates
from .outline import plan_outlines
from .draft_review import write_review_html
from .cartography import append_symbol_legend
from .mesh_registration import fit_controls
from .native_station_ties import coordinate_frame_digest
from .validation import pipeline_fingerprint


@dataclass(frozen=True)
class DraftConfig:
    cell: float = 0.10
    candidate_cell: float = 0.08
    unit_scale: float = 1.0
    scale_confirmed: bool = False
    sample_density: float = 400.0
    max_samples: int = 500_000
    max_grid_cells: int = 2_000_000
    section_count: int = 3
    profile_heading: float | None = None
    y_up: bool | None = None
    candidate_prominence: float = 0.12
    candidate_window: float = 1.5
    registration_scale: bool = False
    seed: int = 0

    def validate(self):
        for key in ('cell', 'candidate_cell', 'unit_scale', 'sample_density', 'candidate_prominence', 'candidate_window'):
            if not np.isfinite(getattr(self, key)) or getattr(self, key) <= 0:
                raise ValueError(f'{key} must be finite and positive')
        if not 1000 <= self.max_samples <= 2_000_000:
            raise ValueError('max_samples must be between 1000 and 2000000')
        if not 1 <= self.max_grid_cells <= 4_000_000:
            raise ValueError('max_grid_cells must be between 1 and 4000000')
        if not 0 <= self.section_count <= 12:
            raise ValueError('section_count must be between 0 and 12')
        if self.profile_heading is not None and not np.isfinite(self.profile_heading):
            raise ValueError('profile_heading must be finite')
        if self.y_up not in (None, True, False):
            raise ValueError('y_up must be true, false or automatic (None)')
        if self.candidate_window <= self.candidate_cell:
            raise ValueError('candidate_window must exceed candidate_cell')


def _json(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer, np.floating, np.bool_)):
        return value.item()
    raise TypeError(type(value).__name__)


def _write_json(path, value):
    path.write_text(json.dumps(value, default=_json, indent=2, allow_nan=False) + '\n')


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _grid_guard(vertices, cell, limit):
    shape = np.ceil(np.ptp(vertices[:, :2], axis=0) / cell) + 8
    if not np.isfinite(shape).all() or np.prod(shape) > limit:
        raise ValueError('plan raster exceeds cell budget; increase --cell or crop the mesh')


def _section_dict(section):
    data = asdict(section)
    return data


def build_mesh_draft(scan, output, config=DraftConfig(), *, controls=None):
    """Build local SVG, feature/section JSON and an auditable run manifest.

    Keeps actual source geometry private. No network calls or external services.
    Coordinates are translated into a local Z-up frame; the transform is reported.
    """
    config.validate()
    out = Path(output)
    if out.exists() or out.is_symlink():
        raise ValueError('Output path already exists; choose a new run directory to avoid stale or mixed artifacts.')
    if config.registration_scale and controls is None:
        raise ValueError('registration_scale requires explicit controls')
    started = time.perf_counter()
    timings = {}
    mesh = load_mesh(scan, y_up=config.y_up)
    source_stats = dict(mesh.stats)
    geometry_digest = hashlib.sha256()
    # Bind identity to loaded geometry too: a glTF's external buffers can change
    # without changing the JSON source. Hash scene-transformed, Z-up arrays.
    for array, dtype in ((mesh.vertices, '<f8'), (mesh.faces, '<i8')):
        geometry_digest.update(str(array.shape).encode('ascii'))
        geometry_digest.update(np.ascontiguousarray(array, dtype=dtype).tobytes())
    geometry_sha = geometry_digest.hexdigest()
    vertices = mesh.vertices * config.unit_scale
    registration = fit_controls(controls, allow_scale=config.registration_scale) if controls is not None else None
    if registration is not None and registration.report['validation']['status'] == 'failed':
        raise ValueError('Control validation failed; draft withheld. ' +
                         ' '.join(registration.report['validation']['reasons']))
    if registration is not None:
        vertices = registration.transform.apply(vertices)
    offset = vertices.min(0)
    mesh = mesh_from_arrays(vertices - offset, mesh.faces)
    _grid_guard(mesh.vertices, config.cell, config.max_grid_cells)
    _grid_guard(mesh.vertices, config.candidate_cell, config.max_grid_cells)
    timings['load_seconds'] = time.perf_counter() - started
    at = time.perf_counter()
    surfaces = classify_surfaces(mesh)
    timings['classification_seconds'] = time.perf_counter() - at
    requested = max(10_000, int(np.ceil(mesh.face_areas.sum() * config.sample_density)))
    count = min(requested, config.max_samples)
    points, face_ids = sample_mesh_surface(mesh, count, seed=config.seed)
    at = time.perf_counter()
    outline_points = voxel_downsample(points, min(0.05, config.cell / 2))
    outlines = plan_outlines(outline_points, cell=config.cell)
    timings['outline_seconds'] = time.perf_counter() - at
    at = time.perf_counter()
    candidates = detect_mesh_candidates(mesh, surfaces, points, face_ids,
                                        cell=config.candidate_cell,
                                        prominence=config.candidate_prominence,
                                        background_window=config.candidate_window,
                                        max_grid_cells=config.max_grid_cells)
    timings['candidates_seconds'] = time.perf_counter() - at
    at = time.perf_counter()
    profile = profile_mesh(mesh.vertices, mesh.faces, heading_degrees=config.profile_heading)
    axis = np.asarray(profile.horizontal_axis)
    along = mesh.vertices @ axis
    sections = []
    for position in np.linspace(np.percentile(along, 10), np.percentile(along, 90), config.section_count):
        origin = mesh.vertices.mean(0)
        origin += (position - np.dot(origin, axis)) * axis
        # Plane normal is horizontal; true mesh intersections are vertical sections.
        section = slice_mesh(mesh.vertices, mesh.faces, origin, axis)
        sections.append(section)
    timings['sections_profile_seconds'] = time.perf_counter() - at
    warnings = list(candidates.warnings)
    warnings.append('Navigation is not validated. Passage connectivity and clearance require independent checks.')
    warnings.append('Plan boundaries are inferred from sampled coverage; dashed lines are not confirmed walls.')
    warnings.append('Surface roles are tested at triangle centroids; sub-triangle overhangs may remain unresolved.')
    if not config.scale_confirmed:
        warnings.append('Model units are treated as metres; physical scale has not been independently verified.')
    if registration is None:
        warnings.extend(['Axes are local scan axes; geographic north and survey registration are unverified.',
                         'No measured station ties or independent survey controls were supplied.'])
    else:
        warnings.extend(['Mesh is aligned to the user-supplied control frame; control provenance requires verification.',
                         'Registration fit residuals are not independent accuracy evidence.'])
    if requested > count:
        warnings.append(f'Sampling capped at {count} points; requested density was not achieved.')
    for key in ('vertical', 'steep'):
        if key in outlines.stats:
            warnings.append(outlines.stats[key])
    if 'vertical' in outlines.stats:
        # Floor candidates from stacked columns should not masquerade as a plan.
        candidates.stats['suppressed_for_vertical_view'] = len(candidates.features)
        candidates.features = []
        for kind in ('breakdown', 'rubble', 'floor-change', 'ceiling-change'):
            candidates.stats[kind] = 0
        warnings.append('Plan symbols suppressed for this vertical scan; inspect the profile and sections.')
    warnings.extend(getattr(profile, 'warnings', []))
    for i, section in enumerate(sections, 1):
        warnings.extend(f'Section S{i}: {w}' for w in section.warnings)
    out.mkdir(parents=True, exist_ok=False)
    feature_data = {'schema': 'terra-candidates-1', 'frame': 'local-z-up',
                    'unit': 'nominal-metre', 'all_features_require_review': True,
                    'features': [asdict(f) for f in candidates.features]}
    _write_json(out / 'features.json', feature_data)
    _write_json(out / 'sections.json', {'sections': [_section_dict(s) for s in sections],
                                       'profile': _section_dict(profile)})
    write_draft_svg(out / 'draft.svg', outlines, candidates, sections, profile, warnings,
                    registered=registration is not None)
    timings['total_seconds'] = time.perf_counter() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports KiB. This is process lifetime peak.
    peak_mb = peak / (1024 ** 2 if platform.system() == 'Darwin' else 1024)
    try:
        revision = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=Path(__file__).resolve().parents[2],
                                  text=True, capture_output=True, check=True).stdout.strip()
        dirty = bool(subprocess.run(['git', 'status', '--porcelain'], cwd=Path(__file__).resolve().parents[2],
                                    text=True, capture_output=True, check=True).stdout)
    except (OSError, subprocess.CalledProcessError):
        revision, dirty = 'unknown', None
    manifest = {'schema': 'terra-draft-1', 'source_sha256': _sha(scan),
                'loaded_geometry_sha256': geometry_sha,
                'pipeline_sha256': pipeline_fingerprint(),
                'source_format': Path(scan).suffix.lower(), 'revision': revision, 'working_tree_dirty': dirty,
                'config': {**asdict(config), 'loaded_geometry_sha256': geometry_sha,
                           'controls_sha256': registration.report['controls_sha256'] if registration else None},
                'source_geometry': source_stats,
                'transform': {'rotation': 'Y-up to Z-up' if source_stats['y_up_to_z_up'] else 'input axes retained',
                              'rotation_matrix': [[1,0,0],[0,0,-1],[0,1,0]] if source_stats['y_up_to_z_up'] else np.eye(3),
                              'unit_scale': config.unit_scale, 'local_translation_after_registration': -offset,
                              'order': ['scene instances', 'axis rotation', 'unit scale',
                                        'explicit control similarity (if supplied)', 'local translation']},
                'registration': registration.report if registration is not None else None,
                'surfaces': surfaces.stats, 'outlines': outlines.stats,
                'candidates': candidates.stats, 'sample_count': count,
                'section_count': len(sections), 'closed_section_count': sum(s.area is not None for s in sections),
                'timings': timings, 'process_peak_rss_mb': peak_mb,
                'warnings': list(dict.fromkeys(warnings)),
                'evidence': {'independent_survey_accuracy': 'unvalidated',
                             'navigation': 'not_validated',
                             'review_scope': 'feature decisions and manual annotations; outlines, profiles, sections and navigation require separate review',
                             'physical_scale_verified': config.scale_confirmed,
                             'customer_finishing_time': 'unmeasured'},
                'outputs': {name: _sha(out / name) for name in ('draft.svg', 'features.json', 'sections.json')}}
    if registration is not None:
        # Review documents already bind config. Include the exact registration
        # and post-registration localization there before any review is created.
        manifest['config']['coordinate_frame_sha256'] = coordinate_frame_digest(
            manifest['transform'], manifest['registration'])
    write_review_html(out / 'review.html', (out / 'draft.svg').read_text(), feature_data, manifest)
    manifest['outputs']['review.html'] = _sha(out / 'review.html')
    manifest['timings']['total_seconds'] = time.perf_counter() - started
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    manifest['process_peak_rss_mb'] = peak / (1024 ** 2 if platform.system() == 'Darwin' else 1024)
    _write_json(out / 'manifest.json', manifest)
    return manifest


SVG = 'http://www.w3.org/2000/svg'
INK = 'http://www.inkscape.org/namespaces/inkscape'
ET.register_namespace('', SVG)
ET.register_namespace('inkscape', INK)


def write_draft_svg(path, outlines, candidates, sections, profile, warnings, pixels_per_m=28, registered=False):
    """Layered SVG with actual scan-frame coordinates, plan, profile and sections."""
    bounds = outlines.extent + outlines.walls
    p = np.vstack(bounds) if bounds else np.array([[0., 0.], [1., 1.]])
    mn, mx = p.min(0), p.max(0)
    s = pixels_per_m
    plan_w, plan_h = np.maximum((mx - mn) * s, [100, 100])
    profile_points = np.vstack(profile.polylines) if profile.polylines else np.zeros((1, 2))
    pmn, pmx = profile_points.min(0), profile_points.max(0)
    pro_w, pro_h = np.maximum((pmx - pmn) * s, [100, 80])
    widths, heights = [], []
    for section in sections:
        q = np.vstack(section.polylines) if section.polylines else np.zeros((1, 2))
        widths.append(max(220, np.ptp(q[:, 0]) * s + 50))
        heights.append(max(60, np.ptp(q[:, 1]) * s))
    width = max(800., plan_w + 80, pro_w + 80, sum(widths) + 40)
    profile_y = plan_h + 160
    sections_y = profile_y + pro_h + 110
    height = sections_y + max(heights, default=0) + 300
    root = ET.Element(f'{{{SVG}}}svg', {'width': str(round(width)), 'height': str(round(height)),
                                       'viewBox': f'0 0 {width:.4f} {height:.4f}'})
    ET.SubElement(root, f'{{{SVG}}}title').text = 'Terra — editable candidate map from scan'
    ET.SubElement(root, f'{{{SVG}}}desc').text = 'All inferred features require surveyor review. ' + ' '.join(warnings)
    ET.SubElement(root, f'{{{SVG}}}rect', {'width': '100%', 'height': '100%', 'fill': 'white'})

    def layer(name, transform=None):
        attrs = {'id': name, f'{{{INK}}}groupmode': 'layer', f'{{{INK}}}label': name,
                 'fill': 'none', 'stroke': '#111', 'stroke-width': f'{1.3/s:.8f}'}
        if transform:
            attrs['transform'] = transform
        return ET.SubElement(root, f'{{{SVG}}}g', attrs)

    def text(parent, x, y, value, size=12):
        ET.SubElement(parent, f'{{{SVG}}}text', {'x': f'{x:.4f}', 'y': f'{y:.4f}',
                       'font-family': 'sans-serif', 'font-size': str(size), 'fill': '#222', 'stroke': 'none'}).text = value

    def line(parent, points, close=False, **attrs):
        if len(points) < 2:
            return
        commands = 'M ' + ' L '.join(f'{x:.6f},{y:.6f}' for x, y in points)
        if close:
            commands += ' Z'
        # Use explicit scaled widths rather than SVG2 non-scaling-stroke, which
        # some native editors/renderers ignore and turn into metre-wide lines.
        if 'stroke-width' in attrs:
            attrs['stroke-width'] = f'{float(attrs["stroke-width"])/s:.8f}'
        if 'stroke-dasharray' in attrs:
            attrs['stroke-dasharray'] = ' '.join(f'{float(n)/s:.8f}' for n in attrs['stroke-dasharray'].split())
        ET.SubElement(parent, f'{{{SVG}}}path', {'d': commands, **attrs})

    tr = f'translate({40 - mn[0]*s:.6f},{80 + mx[1]*s:.6f}) scale({s}, {-s})'
    extent_layer = layer('observed-extent', tr)
    for polygon in outlines.extent:
        line(extent_layer, polygon, True, stroke='#888', **{'stroke-dasharray': '4 4'})
    walls = layer('walls', tr)
    for polygon in outlines.walls:
        line(walls, polygon, True, **{'stroke-width': '2', 'stroke-dasharray': '6 3'})
    for name, polygons, color in (('low-clearance', outlines.low_zones, '#b42758'),
                                  ('very-low-clearance', getattr(outlines, 'very_low_zones', []), '#9f1111'),
                                  ('unresolved-roof', outlines.open_zones, '#996900')):
        zone = layer(name, tr)
        for polygon in polygons:
            line(zone, polygon, True, stroke=color, fill=color,
                 **{'fill-opacity': '0.12', 'stroke-dasharray': '3 3'})
    layers = {kind: layer(kind, tr) for kind in
              ('breakdown', 'rubble', 'floor-change', 'ceiling-change', 'slope', 'sediment')}
    for feature in candidates.features:
        group = ET.SubElement(layers[feature.kind], f'{{{SVG}}}g',
                              {'id': feature.id, 'data-review-status': 'candidate'})
        polygon = feature.kind in ('breakdown', 'rubble')
        attrs = {}
        if feature.kind == 'ceiling-change':
            attrs['stroke-dasharray'] = '4 3'
        line(group, feature.points, polygon, **attrs)
        for hole in feature.holes:
            line(group, hole, True)
        if feature.directions is not None:
            last = None
            for point, direction in zip(feature.points, feature.directions):
                if last is None or np.linalg.norm(point - last) >= 0.22:
                    line(group, [point, point + 0.15 * direction])
                    last = point
    # Explicitly empty semantic layers are deliberate: no unsupported material
    # classification or randomized fill is substituted for missing evidence.
    annotations = layer('annotations')
    plan_notes = ET.SubElement(annotations, f'{{{SVG}}}g', {'id': 'plan-annotations'})
    profile_notes = ET.SubElement(annotations, f'{{{SVG}}}g', {'id': 'profile-annotations'})
    section_notes = ET.SubElement(annotations, f'{{{SVG}}}g', {'id': 'section-annotations'})
    text(plan_notes, 40, 28, 'TERRA / CANDIDATE DRAFT', 18)
    frame_label = 'user control frame; provenance unverified' if registered else 'local scan axes; registration unverified'
    text(plan_notes, 40, 49, f'Nominal metres · {frame_label} · NOT VALIDATED FOR NAVIGATION', 11)
    text(plan_notes, 40, 65, 'Dashed: inferred boundary. Pink/red: estimated low/very low clearance. Amber: roof unresolved.', 10)
    if 'vertical' in outlines.stats:
        text(plan_notes, 40, 79, 'Plan unsuitable for this vertical scan — extent only; use profile below.', 12)
    heading_frame = 'control' if registered else 'scan'
    text(profile_notes, 40, profile_y - 20,
         f'PROFILE / projected silhouette · heading {profile.heading_degrees:.1f}° in {heading_frame} frame', 13)
    profile_tr = f'translate({40 - pmn[0]*s:.6f},{profile_y + pmx[1]*s:.6f}) scale({s}, {-s})'
    profile_layer = layer('profile', profile_tr)
    for poly, closed in zip(profile.polylines, profile.closed):
        line(profile_layer, poly, closed)
    section_layer = layer('sections')
    marker_layer = layer('section-locations', tr)
    x = 40.
    text(section_notes, 40, sections_y - 28, 'TRUE MESH CROSS-SECTIONS / gaps stay open', 13)
    for i, section in enumerate(sections):
        q = np.vstack(section.polylines) if section.polylines else np.zeros((1, 2))
        qmn, qmx = q.min(0), q.max(0)
        g = ET.SubElement(section_layer, f'{{{SVG}}}g', {'id': f'section-{i+1}',
             'transform': f'translate({x-qmn[0]*s:.6f},{sections_y+qmx[1]*s:.6f}) scale({s},{-s})'})
        for poly, closed in zip(section.polylines, section.closed):
            line(g, poly, closed)
        area = f'{section.area:.2f} nominal m²' if section.area is not None else 'area unavailable (open/uncertain)'
        text(section_notes, x, sections_y + heights[i] + 20, f'S{i+1}: {area}', 10)
        a = section.origin[:2]
        v = section.horizontal_axis[:2]
        line(marker_layer, [a + qmn[0] * v, a + qmx[0] * v], stroke='#387a99', **{'stroke-dasharray': '3 3'})
        label_pos = np.array([40 + (a[0]-mn[0])*s, 80 + (mx[1]-a[1])*s])
        text(plan_notes, *label_pos, f'S{i+1}', 10)
        x += widths[i]
    # A separate key makes the supported editing vocabulary visible without
    # placing schematic features into the cave or changing inferred geometry.
    legend = layer('symbol-key')
    append_symbol_legend(legend, 40, sections_y + max(heights, default=0) + 64)
    text(annotations, 40, height - 66, 'Candidates are editable suggestions. Raised surfaces are not confirmed rocks; smoothness is not sediment.', 11)
    source_note = 'User-supplied control registration; fit is not independent accuracy.' if registered else 'No measured survey stations supplied.'
    text(annotations, 40, height - 46, source_note + ' See manifest.json for transform and provenance.', 11)
    scale_length = 1.0 if plan_w < 200 else 5.0
    bar = ET.SubElement(annotations, f'{{{SVG}}}path', {'d': f'M 40 {height-26} h {scale_length*s}',
                                                      'stroke': '#111', 'stroke-width': '3'})
    text(annotations, 48 + scale_length*s, height - 22, f'{scale_length:g} nominal m', 10)
    ET.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)
