"""Geometry metrics against a declared, independently selected reference scope.

Networks must be passed as lists of real branch polylines. Stacking branches into
one array creates false legs and cannot be detected after topology is discarded.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree


def _points(value, name, minimum=1):
    try:
        value = np.asarray(value)
        if np.iscomplexobj(value) or not np.issubdtype(value.dtype, np.number):
            raise ValueError
        value = value.astype(float, copy=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite (N, 3) array") from exc
    if value.ndim != 2 or value.shape[1] != 3 or len(value) < minimum:
        raise ValueError(f"{name} must have shape (N, 3) with at least {minimum} points")
    if not np.isfinite(value).all():
        raise ValueError(f"{name} contains non-finite coordinates")
    return value


def _paths(value, name):
    try:
        array = np.asarray(value)
    except (TypeError, ValueError):
        array = None  # Ragged branch lengths are normal for a network.
    if array is not None and array.ndim == 2:
        candidates = [array]
    else:
        try:
            candidates = list(value)
        except TypeError as exc:
            raise ValueError(f"{name} must be a polyline or a nonempty list of branch polylines") from exc
    if not candidates:
        raise ValueError(f"{name} must contain at least one branch")
    paths = []
    for i, candidate in enumerate(candidates):
        path = _points(candidate, f"{name} branch {i}", minimum=2)
        lengths = np.linalg.norm(np.diff(path, axis=0), axis=1)
        if not np.isfinite(lengths).all():
            raise ValueError(f"{name} branch {i} has non-finite segment lengths")
        # Repeated stations contribute neither length nor geometric support.
        path = path[np.r_[True, lengths > 0]]
        if len(path) < 2:
            raise ValueError(f"{name} branch {i} has zero length")
        paths.append(path)
    return paths


def _sample(paths, step, max_samples):
    """Arc-length-weighted stations, plus only the actual sampled segments."""
    counts = []
    total = 0
    for path in paths:
        lengths = np.linalg.norm(np.diff(path, axis=0), axis=1)
        raw_counts = np.maximum(1, np.ceil(lengths / step))
        if not np.isfinite(raw_counts).all() or np.any(raw_counts > max_samples):
            raise ValueError("centerline evaluation exceeds max_samples; increase sample_step or restrict the declared scope")
        n = raw_counts.astype(np.int64)
        total += int(n.sum()) + 1
        if total > max_samples:
            raise ValueError("centerline evaluation exceeds max_samples; increase sample_step or restrict the declared scope")
        counts.append(n)
    points, weights, starts, ends = [], [], [], []
    for path, counts_for_path in zip(paths, counts):
        samples = [path[:1]]
        for a, b, count in zip(path[:-1], path[1:], counts_for_path):
            samples.append(a + (b - a) * (np.arange(1, count + 1) / count)[:, None])
        sampled = np.vstack(samples)
        lengths = np.linalg.norm(np.diff(sampled, axis=0), axis=1)
        if np.any(lengths == 0):
            raise ValueError("sample_step is below coordinate precision; use a local coordinate frame or larger step")
        weight = np.zeros(len(sampled))
        weight[:-1] += lengths / 2
        weight[1:] += lengths / 2
        points.append(sampled)
        weights.append(weight)
        starts.append(sampled[:-1])
        ends.append(sampled[1:])
    return np.vstack(points), np.concatenate(weights), np.vstack(starts), np.vstack(ends)


def _nearest_segments(points, starts, ends):
    """Exact distance at each sample to the union of actual target segments.

    A midpoint tree prunes candidates. Any potentially closer segment midpoint
    lies within the current distance bound plus half the maximum segment length.
    Interpolation of the target thus causes no nearest-vertex distance bias.
    """
    delta = ends - starts
    norm2 = np.einsum("ij,ij->i", delta, delta)
    midpoints = starts + 0.5 * delta
    tree = cKDTree(midpoints)
    half_length = 0.5 * float(np.sqrt(norm2.max()))
    result = np.empty(len(points))
    # Bound even the worst-case radius query before it builds Python neighbor
    # lists (coincident segments can otherwise multiply into huge allocations).
    batch_size = min(256, max(1, 2_000_000 // len(starts)))
    comparisons = 0
    for offset in range(0, len(points), batch_size):
        batch = points[offset:offset + batch_size]
        _, nearest = tree.query(batch)
        relative = batch - starts[nearest]
        fraction = np.clip(np.einsum("ij,ij->i", relative, delta[nearest]) / norm2[nearest], 0, 1)
        bound = np.linalg.norm(relative - fraction[:, None] * delta[nearest], axis=1)
        candidates = tree.query_ball_point(batch, np.nextafter(bound + half_length, np.inf))
        counts = np.fromiter((len(c) for c in candidates), dtype=np.int64)
        comparisons += int(counts.sum())
        if comparisons > 20_000_000:
            raise ValueError("centerline evaluation has too many coincident segment candidates; simplify duplicate geometry")
        rows = np.repeat(np.arange(len(batch)), counts)
        indices = np.concatenate(candidates).astype(np.int64, copy=False)
        relative = batch[rows] - starts[indices]
        fraction = np.clip(np.einsum("ij,ij->i", relative, delta[indices]) / norm2[indices], 0, 1)
        distances = np.linalg.norm(relative - fraction[:, None] * delta[indices], axis=1)
        best = bound.copy()
        np.minimum.at(best, rows, distances)
        result[offset:offset + len(batch)] = best
    return result


def _percentile(values, weights, percentile):
    order = np.argsort(values)
    values, weights = values[order], weights[order]
    centers = np.cumsum(weights) - weights / 2
    return float(np.interp(percentile / 100 * weights.sum(), centers, values))


def centerline_error(est, ref, *, sample_step: float = 0.1, max_samples: int = 500_000) -> dict:
    """Compare polylines or lists of branch arrays without joining branches.

    Distances are exact point-to-segment distances sampled at gaps no larger than
    ``sample_step`` metres and weighted by represented arc length. Percentiles,
    coverage, and maxima are sampled estimates. Both scopes must have positive
    length. This checks geometric support, not whether junction topology agrees.

    Legacy ``mean_dist_m``/``p95_dist_m``/``max_dist_m`` remain estimate-to-reference
    metrics. The ``ref_*`` and ``symmetric_*`` distances expose omitted geometry;
    symmetric statistics give each direction equal total weight. Both coverage
    percentages include distances equal to 1 m.
    """
    if (isinstance(sample_step, (bool, np.bool_)) or not isinstance(sample_step, (int, float, np.integer, np.floating))
            or not np.isfinite(sample_step) or sample_step <= 0):
        raise ValueError("sample_step must be finite and positive")
    if isinstance(max_samples, bool) or not isinstance(max_samples, (int, np.integer)) or max_samples < 2:
        raise ValueError("max_samples must be an integer of at least 2")
    e, ew, es, ee = _sample(_paths(est, "est"), sample_step, max_samples)
    r, rw, rs, re = _sample(_paths(ref, "ref"), sample_step, max_samples)
    d_er = _nearest_segments(e, rs, re)
    d_re = _nearest_segments(r, es, ee)
    est_length, ref_length = float(ew.sum()), float(rw.sum())
    symmetric_dist = np.r_[d_er, d_re]
    symmetric_weight = np.r_[ew / (2 * est_length), rw / (2 * ref_length)]
    return {
        "est_length_m": est_length,
        "ref_length_m": ref_length,
        "length_error_pct": float(100 * (est_length - ref_length) / ref_length),
        "mean_dist_m": float(np.average(d_er, weights=ew)),
        "p95_dist_m": _percentile(d_er, ew, 95),
        "max_dist_m": float(d_er.max()),
        "ref_mean_dist_m": float(np.average(d_re, weights=rw)),
        "ref_p95_dist_m": _percentile(d_re, rw, 95),
        "ref_max_dist_m": float(d_re.max()),
        "symmetric_mean_dist_m": float(np.average(symmetric_dist, weights=symmetric_weight)),
        "symmetric_p95_dist_m": _percentile(symmetric_dist, symmetric_weight, 95),
        "symmetric_max_dist_m": float(symmetric_dist.max()),
        "est_coverage_pct_within_1m": float(100 * np.average(d_er <= 1.0, weights=ew)),
        "ref_coverage_pct_within_1m": float(100 * np.average(d_re <= 1.0, weights=rw)),
        "sample_step_m": float(sample_step),
    }


def dimension_error(est_centers: np.ndarray, est_vals: np.ndarray,
                    ref_centerline: np.ndarray, ref_vals: np.ndarray) -> dict:
    """Compare positive measured dimensions to the nearest reference sample.

    This is a station-sampled comparison, not a clearance or survey accuracy
    certificate. Non-finite, missing, and non-positive dimensions are rejected.
    """
    est_centers = _points(est_centers, "est_centers")
    ref_centerline = _points(ref_centerline, "ref_centerline")
    est_vals, ref_vals = np.asarray(est_vals), np.asarray(ref_vals)
    for name, values, count in (("est_vals", est_vals, len(est_centers)),
                                 ("ref_vals", ref_vals, len(ref_centerline))):
        if (values.shape != (count,) or np.iscomplexobj(values) or not np.issubdtype(values.dtype, np.number)
                or not np.isfinite(values).all() or np.any(values <= 0)):
            raise ValueError(f"{name} must have one finite positive dimension per station")
    est_vals, ref_vals = est_vals.astype(float), ref_vals.astype(float)
    idx = cKDTree(ref_centerline).query(est_centers)[1]
    err = est_vals - ref_vals[idx]
    rel = err / ref_vals[idx]
    return {
        "mean_abs_err_m": float(np.abs(err).mean()),
        "mean_rel_err_pct": float(100 * np.abs(rel).mean()),
        "p95_rel_err_pct": float(100 * np.percentile(np.abs(rel), 95)),
    }
