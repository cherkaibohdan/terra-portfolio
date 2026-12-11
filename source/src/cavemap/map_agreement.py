"""Fitted footprint agreement with a drawn map, not survey or navigation accuracy.

Read the actual draft SVG's model-coordinate outlines. Keep nominal scale fixed
and reflections disabled by default. Separately fitted scans may be unioned for
an illustrative comparison, but that is not measured scan registration.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi
from scipy.signal import fftconvolve

MAX_RASTER_CELLS = 12_000_000
SVG = '{http://www.w3.org/2000/svg}'
_NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
_TOKENS = re.compile(r'[MLZ]|' + _NUMBER)


def _guard(shape):
    if len(shape) != 2 or min(shape) < 1 or int(shape[0]) * int(shape[1]) > MAX_RASTER_CELLS:
        raise ValueError('comparison raster exceeds cell budget or has invalid dimensions')


def _mask(value):
    value = np.asarray(value)
    _guard(value.shape)
    return value.astype(bool, copy=False)


def extract_draft_polygons(svg_path, layer='walls'):
    """Read Terra's M/L/Z rings in nominal metres, before its display transform.

    This intentionally supports only build_mesh_draft's SVG format. Reject other
    path commands and per-path transforms instead of silently misreading them.
    The plan layer's translate/scale positions the drawing on the page; applying
    it would turn metres into display pixels and invert Y a second time.
    """
    if layer not in ('walls', 'observed-extent'):
        raise ValueError('layer must be walls or observed-extent')
    root = ET.parse(svg_path).getroot()
    groups = [g for g in root.iter(SVG + 'g') if g.get('id') == layer]
    if len(groups) != 1:
        raise ValueError(f'expected exactly one {layer} layer')
    polygons = []
    for element in groups[0]:
        if element.tag != SVG + 'path' or element.get('transform'):
            raise ValueError('unsupported draft layer child or path transform')
        path = element.get('d', '')
        if re.sub(_TOKENS, '', path).strip(' ,\t\r\n'):
            raise ValueError('unsupported draft SVG path syntax')
        tokens = _TOKENS.findall(path)
        if not tokens or tokens[0] != 'M' or tokens[-1] != 'Z':
            raise ValueError('draft ring must be closed with M/L/Z commands')
        points = []
        index = 0
        while index < len(tokens) - 1:
            expected = 'M' if index == 0 else 'L'
            if tokens[index] != expected or index + 2 >= len(tokens) - 1:
                raise ValueError('invalid draft ring coordinates')
            try:
                points.append([float(tokens[index + 1]), float(tokens[index + 2])])
            except ValueError as exc:
                raise ValueError('invalid draft ring coordinates') from exc
            index += 3
        ring = np.asarray(points, dtype=float)
        if len(ring) < 3 or not np.isfinite(ring).all():
            raise ValueError('draft ring must contain at least three finite points')
        polygons.append(ring)
    return polygons


def _disk(radius):
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return x * x + y * y <= radius * radius


def map_mask(image_path, crop, exclude=(), ink=128, open_px=5, keep_frac=0.15,
             radii=(3, 5, 8, 12, 16), settle=0.85):
    """Extract a heuristic *filled footprint*, returning (mask, diagnostics).

    Interior symbols/holes are deliberately filled; this is not obstacle or
    clearance scoring. Diagnostics expose sensitivity to gap-closing choices.
    Exclusions and crops must be inspected alongside the extracted mask.
    """
    with Image.open(image_path) as image:
        gray = np.asarray(image.convert('L')).copy()
    x0, y0, x1, y1 = crop
    if not (0 <= x0 < x1 <= gray.shape[1] and 0 <= y0 < y1 <= gray.shape[0]):
        raise ValueError('crop lies outside image')
    if (not radii or any(int(r) != r or not 0 < r <= 64 for r in radii)
            or list(radii) != sorted(set(radii)) or not 0 < settle <= 1
            or not 0 < keep_frac <= 1 or not 0 <= open_px <= 64):
        raise ValueError('invalid mask extraction parameters')
    for a, b, c, d in exclude:
        if not (0 <= a <= c <= gray.shape[1] and 0 <= b <= d <= gray.shape[0]):
            raise ValueError('exclusion lies outside image')
        gray[b:d, a:c] = 255
    ink_mask = gray[y0:y1, x0:x1] < ink
    _guard(ink_mask.shape)
    masks, areas = [], []
    for radius in radii:
        closed = ndi.binary_closing(np.pad(ink_mask, radius), _disk(radius))
        closed = closed[radius:-radius, radius:-radius]
        filled = ndi.binary_fill_holes(closed)
        if open_px:
            filled = ndi.binary_opening(filled, _disk(open_px))
        labels, count = ndi.label(filled)
        if count:
            sizes = np.bincount(labels.ravel())[1:]
            keep = np.flatnonzero(sizes >= keep_frac * sizes.max()) + 1
            filled = np.isin(labels, keep)
        masks.append(filled)
        areas.append(int(filled.sum()))
    if not max(areas):
        raise ValueError('reference mask is empty; inspect crop and threshold')
    # Freeze the prior extraction rule, exposing its uncertainty rather than
    # optimizing mask morphology for a higher agreement score.
    selected = next(i for i, area in enumerate(areas) if area >= settle * areas[-1])
    diagnostics = {'method': 'filled-ink-footprint-v1', 'selected_close_radius_px': radii[selected],
                   'mask_area_px': areas[selected], 'areas_by_close_radius_px': dict(zip(radii, areas)),
                   'area_spread_fraction_of_max': (max(areas) - min(areas)) / max(areas),
                   'ink_threshold': ink, 'open_radius_px': open_px, 'keep_component_fraction': keep_frac,
                   'settle_fraction': settle, 'interior_holes_filled': True}
    return masks[selected], diagnostics


def rasterize(polygons, px_per_m, angle_deg=0., mirror=False, pad=4):
    """Even-odd rasterization preserves outline rings/holes; Y points up."""
    if not np.isfinite(px_per_m) or px_per_m <= 0 or not np.isfinite(angle_deg):
        raise ValueError('scale must be positive and pose finite')
    if not polygons:
        return np.zeros((1, 1), dtype=bool)
    angle = np.deg2rad(angle_deg)
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    rings = []
    for polygon in polygons:
        points = np.asarray(polygon, dtype=float).copy()
        if points.ndim != 2 or points.shape[1] != 2 or len(points) < 3 or not np.isfinite(points).all():
            raise ValueError('polygons must be finite Nx2 rings')
        if mirror:
            points[:, 0] *= -1
        rings.append(points @ rotation.T * px_per_m)
    points = np.vstack(rings)
    low, high = points.min(0) - pad, points.max(0) + pad
    extent = np.ceil(high - low) + 1
    if not np.isfinite(extent).all() or np.max(extent) > MAX_RASTER_CELLS:
        raise ValueError('comparison raster exceeds cell budget')
    width, height = extent.astype(int)
    _guard((height, width))
    result = np.zeros((height, width), dtype=bool)
    for ring in rings:
        canvas = Image.new('1', (width, height), 0)
        q = ring - low
        # Snap only floating-point noise at integer pixel boundaries; otherwise
        # an equivalent affine expression can move a whole raster edge by 1 px.
        ImageDraw.Draw(canvas).polygon([(float(round(x, 9)), float(round(height - 1 - y, 9))) for x, y in q], fill=1)
        result ^= np.asarray(canvas, dtype=bool)
    return result


def _model_to_reference(polygons, px_per_m, angle_deg, mirror, height, offset, pad=4):
    """SVG matrix(a,b,c,d,e,f): raw model XY to reference image col/row."""
    angle = np.deg2rad(angle_deg)
    rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    if mirror:
        rotation[:, 0] *= -1
    low = (np.vstack(polygons) @ rotation.T * px_per_m).min(0) - pad
    matrix = px_per_m * rotation
    return [float(matrix[0, 0]), float(-matrix[1, 0]), float(matrix[0, 1]), float(-matrix[1, 1]),
            float(offset[1] - low[0]), float(offset[0] + height - 1 + low[1])]


def _best_shift(reference, draft):
    _guard(tuple(a + b - 1 for a, b in zip(reference.shape, draft.shape)))
    correlation = fftconvolve(reference.astype(np.float32), draft[::-1, ::-1].astype(np.float32), mode='full')
    index = np.unravel_index(np.argmax(correlation), correlation.shape)
    overlap = float(np.clip(correlation[index], 0, min(reference.sum(), draft.sum())))
    return overlap, tuple(int(k - n + 1) for k, n in zip(index, draft.shape))


def _metrics(reference, draft):
    intersection = int((reference & draft).sum())
    nr, nd = int(reference.sum()), int(draft.sum())
    union = nr + nd - intersection
    result = {'iou': intersection / union if union else 0.,
              'precision': intersection / nd if nd else 0., 'recall': intersection / nr if nr else 0.,
              'f1': 2 * intersection / (nr + nd) if nr + nd else 0.,
              'reference_area_px': nr, 'draft_area_px': nd, 'intersection_area_px': intersection,
              'union_area_px': union, 'boundary_mean_px': None, 'boundary_p95_px': None}
    if nr and nd:
        reference_edge = reference & ~ndi.binary_erosion(reference)
        draft_edge = draft & ~ndi.binary_erosion(draft)
        # Each direction receives half the weight, independent of perimeter.
        forward = ndi.distance_transform_edt(~reference_edge)[draft_edge]
        reverse = ndi.distance_transform_edt(~draft_edge)[reference_edge]
        result['boundary_mean_px'] = float((forward.mean() + reverse.mean()) / 2)
        # Equal-direction weighted empirical 95th percentile.
        distances = np.concatenate((forward, reverse))
        weights = np.concatenate((np.full(len(forward), 0.5 / len(forward)),
                                  np.full(len(reverse), 0.5 / len(reverse))))
        order = np.argsort(distances)
        result['boundary_p95_px'] = float(distances[order[min(np.searchsorted(np.cumsum(weights[order]), .95),
                                                             len(distances) - 1)]])
    return result


def aggregate(reference, placements):
    """Union complete placed masks, counting overlapping outside pixels once.

    Returns metrics, reference canvas, draft canvas, and the reference origin
    (row, column) in that canvas. Negative original-map offsets are supported.
    """
    reference = _mask(reference)
    placements = [(_mask(draft), tuple(offset)) for draft, offset in placements]
    if any(len(offset) != 2 or any(not isinstance(v, (int, np.integer)) for v in offset)
           for _, offset in placements):
        raise ValueError('placements require integer row/column offsets')
    low = [min([0] + [offset[i] for _, offset in placements]) for i in range(2)]
    high = [max([reference.shape[i]] + [offset[i] + draft.shape[i] for draft, offset in placements])
            for i in range(2)]
    shape = tuple(high[i] - low[i] for i in range(2))
    _guard(shape)
    origin = tuple(-v for v in low)
    reference_canvas = np.zeros(shape, dtype=bool)
    draft_canvas = np.zeros(shape, dtype=bool)
    r, c = origin
    reference_canvas[r:r + reference.shape[0], c:c + reference.shape[1]] = reference
    for draft, offset in placements:
        r, c = (offset[i] - low[i] for i in range(2))
        draft_canvas[r:r + draft.shape[0], c:c + draft.shape[1]] |= draft
    return _metrics(reference_canvas, draft_canvas), reference_canvas, draft_canvas, origin


def fit(reference, polygons, px_per_m, mirrors=(False,), scales=(1.,), step=3., keep=3, target=220):
    """Optimize pose against this same reference: descriptive fitted agreement.

    Returns metrics, pose, rendered draft mask, and its (row,col) offset relative
    to the original reference. No reflection or scale change unless requested.
    """
    reference = _mask(reference)
    if not reference.any() or not polygons:
        raise ValueError('fit requires nonempty reference and draft polygons')
    if (not 0 < step <= 360 or not 1 <= keep <= 20 or target < 10 or len(scales) == 0 or len(mirrors) == 0
            or any(not np.isfinite(s) or s <= 0 for s in scales)):
        raise ValueError('invalid fit search parameters')
    factor = max(1, int(np.ceil(max(reference.shape) / target)))
    height, width = (int(np.ceil(n / factor)) * factor for n in reference.shape)
    padded = np.pad(reference, ((0, height-reference.shape[0]), (0, width-reference.shape[1])))
    coarse = padded.reshape(height // factor, factor, width // factor, factor).mean(axis=(1, 3)) > .5
    if not coarse.any():
        coarse = padded.reshape(height // factor, factor, width // factor, factor).any(axis=(1, 3))
    candidates = []
    for scale in scales:
        for mirror in mirrors:
            for angle in np.arange(0., 360., step):
                draft = rasterize(polygons, px_per_m * scale / factor, angle, mirror, pad=2)
                overlap, _ = _best_shift(coarse, draft)
                iou = overlap / max(int(coarse.sum()) + int(draft.sum()) - overlap, 1)
                candidates.append((iou, scale, bool(mirror), float(angle)))
    candidates.sort(key=lambda row: -row[0])
    seeds = []
    for candidate in candidates:
        if all(candidate[1:3] != seed[1:3] or min(abs(candidate[3]-seed[3]), 360-abs(candidate[3]-seed[3])) > 2*step
               for seed in seeds):
            seeds.append(candidate)
        if len(seeds) == keep:
            break
    best = None
    for _, scale, mirror, angle in seeds:
        for refined in np.arange(angle-step, angle+step+.01, .5):
            refined = float(refined % 360)
            draft = rasterize(polygons, px_per_m * scale, refined, mirror)
            overlap, offset = _best_shift(reference, draft)
            iou = overlap / max(int(reference.sum()) + int(draft.sum()) - overlap, 1)
            if best is None or iou > best[0]:
                pose = {'scale_ratio': float(scale), 'mirror': mirror, 'angle_deg': float(refined % 360)}
                best = iou, pose, draft, offset
    _, pose, draft, offset = best
    pose['model_to_reference_px'] = _model_to_reference(polygons, px_per_m * pose['scale_ratio'],
                                                       pose['angle_deg'], pose['mirror'], draft.shape[0], offset)
    metrics, _, _, _ = aggregate(reference, [(draft, offset)])
    return metrics, pose, draft, offset


def fit_complementary(reference, polygons, px_per_m, existing_placements, **fit_options):
    """Explore a competing placement against still-unexplained reference area.

    A small scan can fit wholly inside an unrelated large chamber, so independently
    maximizing each scan's overlap can hide alternative passage coverage. This
    diagnostic keeps existing placements fixed and fits only the supplied scan to
    the unexplained reference. It does not prove the scans join or share a level.
    In particular, genuine overlapping scans need not cover different areas.

    Returns full-union metrics, diagnostic pose, draft mask and offset. Preserve
    the original independent fit alongside this hypothesis; never present the
    change in overlap as a measured geometry/accuracy improvement.
    """
    reference = _mask(reference)
    placements = list(existing_placements)
    if not placements:
        raise ValueError('complementary fit requires existing placements')
    _, M, D, origin = aggregate(reference, placements)
    row, col = origin
    unexplained = (M & ~D)[row:row + reference.shape[0], col:col + reference.shape[1]]
    if not unexplained.any():
        raise ValueError('no unexplained reference area for a complementary fit')
    _, pose, draft, offset = fit(unexplained, polygons, px_per_m, **fit_options)
    pose['objective'] = 'previously-unexplained-reference'
    pose['registration_status'] = 'unverified-hypothesis'
    metrics, _, _, _ = aggregate(reference, placements + [(draft, offset)])
    return metrics, pose, draft, offset
