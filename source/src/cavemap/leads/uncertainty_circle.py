"""Estimate a candidate search circle from a blurry map and reviewed control points."""
import math

import numpy as np
from scipy.spatial import Delaunay, QhullError


def metric(value, label, lower, upper):
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise ValueError(f'{label} must be between {lower} and {upper}')
    return value


def circle(document):
    """Fit a local affine transform and include cross-validated fit and input uncertainty."""
    pins = document.get('controls')
    if not isinstance(pins, list) or not 4 <= len(pins) <= 40 or any(not isinstance(p, dict) for p in pins):
        raise ValueError('Supply 4–40 geographically spread image control points')
    pixels = np.array([[metric(p.get(axis), f'Control {axis}', 0, 100000) for axis in ('x', 'y')]
                       for p in pins], dtype=float)
    geo = np.array([[metric(p.get(key), f'Control {key}', -limit, limit)
                     for key, limit in [('lat', 80), ('lon', 180)]] for p in pins], dtype=float)
    if len(np.unique(pixels, axis=0)) != len(pins):
        raise ValueError('Control pixels must be distinct')
    pin = document.get('pin')
    if not isinstance(pin, dict):
        raise ValueError('Supply the pin centre and pixel uncertainty')
    target = np.array([metric(pin.get(axis), f'Pin {axis}', 0, 100000) for axis in ('x', 'y')])
    blur = metric(pin.get('uncertainty_px'), 'Pin uncertainty in pixels', 0.5, 10000)
    anchor_error = metric(document.get('control_accuracy_m'), 'Control-coordinate uncertainty in metres', 1, 50000)
    try:
        within_controls = Delaunay(pixels).find_simplex(target) >= 0
    except QhullError as error:
        raise ValueError('Control points must cover an area, rather than a line') from error
    if not within_controls:
        raise ValueError('The pin must be inside the area bounded by the reviewed control points')

    origin = geo.mean(axis=0)
    degrees_to_m = np.array([111_195.0, 111_195.0 * math.cos(math.radians(origin[0]))])
    local = (geo - origin) * degrees_to_m
    if np.max(np.linalg.norm(local, axis=1)) > 30_000:
        raise ValueError('Use a local map with controls within 30 km of their average location')
    centre = pixels.mean(axis=0)
    scale = np.max(np.linalg.norm(pixels - centre, axis=1))
    xy = (pixels - centre) / scale
    design = np.column_stack([xy, np.ones(len(pins))])

    def fit(deck, points):
        transform, _, rank, singular = np.linalg.lstsq(deck, points, rcond=None)
        if rank < 3 or singular[-1] / singular[0] < 0.005:
            raise ValueError('Spread the control points further across the map')
        return transform

    transform = fit(design, local)
    meters_per_pixel = np.linalg.svd(transform[:2] / scale, compute_uv=False)
    if meters_per_pixel[-1] <= 0 or meters_per_pixel[0] / meters_per_pixel[-1] > 15:
        raise ValueError('The control points imply a distorted transform. Recheck the map orientation and match points')
    omissions = []
    for row in range(len(design)):
        keep = np.arange(len(design)) != row
        predicted = design[row] @ fit(design[keep], local[keep])
        omissions.append(float(np.linalg.norm(predicted - local[row])))
    held_out_error = max(omissions)
    estimate = np.append((target - centre) / scale, 1) @ transform / degrees_to_m + origin
    radius = math.ceil(blur * meters_per_pixel[0] + anchor_error + held_out_error + 1)
    if radius > 50000:
        raise ValueError('The resulting uncertainty exceeds 50 km. Review the controls and pin')
    return {
        'lat': round(float(estimate[0]), 6),
        'lon': round(float(estimate[1]), 6),
        'radius_m': radius,
        'uncertainty_method': (
            f'Image affine fit from {len(pins)} reviewed controls. Radius adds '
            f'{blur * meters_per_pixel[0]:.1f} m pin blur, {anchor_error:g} m control-coordinate uncertainty, '
            f'{held_out_error:.1f} m maximum held-out control error and 1 m for rounding. '
            'This estimates a search area. Independently verify the landmarks and map scale.'
        ),
        'maximum_held_out_control_error_m': round(held_out_error, 2),
    }
