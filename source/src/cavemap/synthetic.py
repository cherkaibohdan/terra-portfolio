"""Synthetic cave passage generator with known ground truth.

Builds a smooth 3D centerline, sweeps a varying elliptical cross-section along it,
samples the tube surface as a point cloud (walls, floor, ceiling), adds sensor noise
and floor rubble, and returns both the cloud and the true centerline for scoring.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.interpolate import CubicSpline


@dataclass
class SyntheticCave:
    points: np.ndarray        # (N,3) point cloud
    centerline: np.ndarray    # (M,3) ground-truth centerline, ~0.25 m spacing
    widths: np.ndarray        # (M,) true passage width at each centerline sample
    heights: np.ndarray       # (M,) true passage height


def _frames(cl: np.ndarray):
    """Tangent, and two perpendicular unit vectors along a polyline (parallel transport)."""
    t = np.gradient(cl, axis=0)
    t /= np.linalg.norm(t, axis=1)[:, None]
    n = np.zeros_like(t)
    b = np.zeros_like(t)
    up = np.array([0.0, 0.0, 1.0])
    n0 = np.cross(t[0], up)
    if np.linalg.norm(n0) < 1e-6:
        n0 = np.array([1.0, 0.0, 0.0])
    n[0] = n0 / np.linalg.norm(n0)
    b[0] = np.cross(t[0], n[0])
    for i in range(1, len(cl)):
        # rotate previous normal to stay perpendicular to new tangent
        ni = n[i - 1] - np.dot(n[i - 1], t[i]) * t[i]
        n[i] = ni / np.linalg.norm(ni)
        b[i] = np.cross(t[i], n[i])
    return t, n, b


def make_cave(
    length_m: float = 120.0,
    n_points: int = 400_000,
    noise_m: float = 0.02,
    seed: int = 0,
    wiggle: float = 1.0,
) -> SyntheticCave:
    rng = np.random.default_rng(seed)

    # Control points: a meandering passage that also gains/loses elevation.
    k = max(6, int(length_m / 15))
    s = np.linspace(0, length_m, k)
    x = s
    y = np.cumsum(rng.normal(0, 6.0 * wiggle, k))
    z = np.cumsum(rng.normal(0, 1.5 * wiggle, k))
    ctrl = np.column_stack([x, y, z])
    u = np.linspace(0, 1, k)
    spline = CubicSpline(u, ctrl, axis=0)

    # Dense centerline at ~0.25 m spacing
    dense_u = np.linspace(0, 1, 4000)
    dense = spline(dense_u)
    seg = np.linalg.norm(np.diff(dense, axis=0), axis=1)
    arclen = np.concatenate([[0], np.cumsum(seg)])
    target = np.arange(0, arclen[-1], 0.25)
    cl = np.column_stack([np.interp(target, arclen, dense[:, i]) for i in range(3)])
    m = len(cl)

    # Slowly varying width (2-8 m) and height (1-6 m), with a couple of constrictions
    def smooth_noise(scale, lo, hi):
        base = rng.normal(0, 1, m // 40 + 2)
        prof = np.interp(np.linspace(0, 1, m), np.linspace(0, 1, len(base)), base)
        prof = (prof - prof.min()) / (prof.max() - prof.min() + 1e-9)
        return lo + prof * (hi - lo)

    widths = smooth_noise(1, 2.0, 8.0)
    heights = smooth_noise(1, 1.0, 6.0)
    for c in rng.integers(m // 5, 4 * m // 5, size=2):  # constrictions
        w = np.exp(-((np.arange(m) - c) / 15.0) ** 2)
        widths = widths * (1 - 0.6 * w)
        heights = heights * (1 - 0.5 * w)

    t, n, b = _frames(cl)
    # b is roughly "up" perpendicular; make sure it points upward
    flip = b[:, 2] < 0
    b[flip] *= -1

    # Sample points: choose a centerline index and an angle around the ellipse
    idx = rng.integers(0, m, n_points)
    theta = rng.uniform(0, 2 * np.pi, n_points)
    # Cave cross-sections are not perfect ellipses: flatten the floor, roughen walls
    a = widths[idx] / 2
    c = heights[idx] / 2
    r_jit = 1 + rng.normal(0, 0.06, n_points)  # wall roughness
    px = a * np.cos(theta) * r_jit
    pz = c * np.sin(theta) * r_jit
    floor = pz < -0.6 * c
    pz[floor] = -0.6 * c[floor] + rng.normal(0, 0.05, floor.sum())  # flat-ish floor
    pts = cl[idx] + px[:, None] * n[idx] + pz[:, None] * b[idx]
    pts += rng.normal(0, noise_m, pts.shape)

    # Floor rubble: small blobs above the floor
    n_rubble = n_points // 50
    ridx = rng.integers(0, m, n_rubble)
    rx = rng.uniform(-0.4, 0.4, n_rubble) * widths[ridx]
    rz = -0.6 * heights[ridx] / 2 + rng.uniform(0.0, 0.5, n_rubble)
    rubble = cl[ridx] + rx[:, None] * n[ridx] + rz[:, None] * b[ridx]
    pts = np.vstack([pts, rubble])

    # floor is flattened at -0.6c, so the real generated height is 0.8 * nominal
    return SyntheticCave(points=pts, centerline=cl, widths=widths, heights=heights * 0.8)
