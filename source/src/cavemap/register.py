"""Register a scan to an existing survey.

Two modes:
  1. Station-based (preferred): the user supplies matched pairs (scan point -> survey station), for
     example by clicking flagged stations in the cloud, or by dwell events in the SLAM trajectory.
     We solve a similarity transform (rotation, translation, optional uniform scale) by Umeyama and
     report per-station residuals. Scale is allowed because phone LiDAR shows 2-5% scale drift.
     Degenerate controls (repeated, collinear, collapsed, non-finite) raise ValueError.
  2. Geometry-only (fallback): align our extracted centerline to the survey centerline with
     PCA initialisation + point-to-point ICP. Reported separately and labeled as such, because the
     fit itself is not independent evidence of accuracy.

Non-rigid (piecewise) correction of drifted SLAM scans is the next step and is not implemented.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree


@dataclass
class Transform:
    R: np.ndarray       # 3x3
    t: np.ndarray       # 3
    s: float            # uniform scale
    residuals: np.ndarray | None = None   # per control point, meters
    method: str = "stations"

    def apply(self, pts: np.ndarray) -> np.ndarray:
        return (self.s * (pts @ self.R.T)) + self.t

    @property
    def rms(self) -> float:
        return float(np.sqrt(np.mean(self.residuals ** 2))) if self.residuals is not None else float("nan")

    def report(self) -> dict:
        yaw = float(np.degrees(np.arctan2(self.R[1, 0], self.R[0, 0])))
        return {
            "method": self.method, "scale": round(self.s, 5), "scale_pct": round(100 * (self.s - 1), 2),
            "yaw_deg": round(yaw, 3), "translation_m": self.t.round(3).tolist(),
            "n_control": int(len(self.residuals)) if self.residuals is not None else 0,
            "rms_m": round(self.rms, 3),
            "max_m": round(float(self.residuals.max()), 3) if self.residuals is not None else None,
            "residuals_m": self.residuals.round(3).tolist() if self.residuals is not None else None,
        }


def _fit_similarity(src: np.ndarray, dst: np.ndarray, with_scale: bool) -> Transform:
    """Umeyama (1991) least-squares fit. Checks only that the result is finite with positive scale."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    xs, xd = src - mu_s, dst - mu_d
    var_s = (xs ** 2).sum() / len(src)
    if not var_s > 0:
        raise ValueError("source points have zero spread; transform is undefined")
    cov = xd.T @ xs / len(src)
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    s = float((D * np.diag(S)).sum() / var_s) if with_scale else 1.0
    t = mu_d - s * R @ mu_s
    if not (np.isfinite(s) and s > 0 and np.all(np.isfinite(R)) and np.all(np.isfinite(t))):
        raise ValueError(f"fit produced a degenerate transform (scale={s}); controls do not constrain it")
    T = Transform(R=R, t=t, s=s, method="stations" + ("+scale" if with_scale else ""))
    T.residuals = np.linalg.norm(T.apply(src) - dst, axis=1)
    return T


def _check_controls(P: np.ndarray, name: str, min_spread_ratio: float, dup_tol: float) -> None:
    """Raise ValueError unless P holds distinct, finite, non-collinear points."""
    if not np.all(np.isfinite(P)):
        raise ValueError(f"{name} controls contain non-finite coordinates")
    dists = np.linalg.norm(P[:, None, :] - P[None, :, :], axis=2)
    i, j = np.nonzero(np.triu(dists <= dup_tol, k=1))
    if len(i):
        raise ValueError(f"{name} controls {int(i[0])} and {int(j[0])} are repeated points; "
                         "each control must be a distinct station")
    sv = np.linalg.svd(P - P.mean(0), compute_uv=False)
    if sv[1] / sv[0] < min_spread_ratio:
        raise ValueError(f"{name} controls are collinear or nearly collinear (spread ratio {sv[1] / sv[0]:.2g}"
                         f" < {min_spread_ratio}); roll about their line is unconstrained. "
                         "Add a control off the line.")


def umeyama(src: np.ndarray, dst: np.ndarray, with_scale: bool = True,
            min_spread_ratio: float = 0.01, dup_tol: float = 1e-6) -> Transform:
    """Least-squares similarity transform mapping src -> dst (Umeyama 1991).

    Both sets must be (N, 3) with N >= 3 distinct, finite, non-collinear points (planar is fine).
    `min_spread_ratio` is the smallest accepted ratio of the second to the first singular value of the
    centred controls. Degenerate controls raise ValueError instead of returning a fit whose residuals
    look perfect. Fit residuals are not independent accuracy evidence; hold out check stations.
    """
    if not np.isfinite(min_spread_ratio) or not 0 < min_spread_ratio <= 1:
        raise ValueError("min_spread_ratio must be finite and in (0, 1]")
    if not np.isfinite(dup_tol) or dup_tol < 0:
        raise ValueError("dup_tol must be finite and nonnegative")
    src = np.asarray(src, float); dst = np.asarray(dst, float)
    if src.ndim != 2 or src.shape[1] != 3 or src.shape != dst.shape:
        raise ValueError(f"src and dst must both be (N, 3) arrays, got {src.shape} and {dst.shape}")
    if len(src) < 3:
        raise ValueError(f"need at least 3 matched stations, got {len(src)}")
    _check_controls(src, "source", min_spread_ratio, dup_tol)
    _check_controls(dst, "destination", min_spread_ratio, dup_tol)
    return _fit_similarity(src, dst, with_scale)


def icp_polyline(src_line: np.ndarray, dst_line: np.ndarray, iters: int = 50, with_scale: bool = False,
                 step: float = 0.5, min_corr: int = 3) -> Transform:
    """Geometry-only fallback: align one polyline to another. PCA init, then point-to-point ICP.

    Trimming keeps correspondences at or below the 90th-percentile distance, so tied distances (for
    example already-aligned lines) survive. Raises ValueError for invalid input or if fewer than
    `min_corr` correspondences remain. For a straight line, roll about the line is unconstrained.
    """
    if not np.isfinite(step) or step <= 0:
        raise ValueError("ICP step must be finite and positive")
    if isinstance(iters, bool) or not isinstance(iters, (int, np.integer)) or iters < 1:
        raise ValueError("ICP iters must be a positive integer")
    if isinstance(min_corr, bool) or not isinstance(min_corr, (int, np.integer)) or min_corr < 3:
        raise ValueError("ICP min_corr must be an integer at least 3")
    src_line = np.asarray(src_line, float); dst_line = np.asarray(dst_line, float)
    for name, P in (("source", src_line), ("destination", dst_line)):
        if P.ndim != 2 or P.shape[1] != 3 or len(P) < 2 or not np.all(np.isfinite(P)):
            raise ValueError(f"{name} polyline must be a finite (N>=2, 3) array, got shape {P.shape}")
        if np.max(np.linalg.norm(P - P[0], axis=1)) <= 1e-9:
            raise ValueError(f"{name} polyline has no spatial extent")

    def densify(p):
        out = [p[0]]
        for a, b in zip(p[:-1], p[1:]):
            n = max(1, int(np.linalg.norm(b - a) / step))
            out.extend(a + (b - a) * np.linspace(0, 1, n + 1)[1:, None])
        return np.array(out)

    A, B = densify(src_line), densify(dst_line)
    if min(len(A), len(B)) < min_corr:
        raise ValueError(f"polylines too short: need at least {min_corr} points after densifying")
    # PCA initialisation: align principal axes and centroids, try both directions of the main axis
    def pca_frame(P):
        c = P.mean(0); w, v = np.linalg.eigh(np.cov((P - c).T)); return c, v[:, ::-1]
    ca, va = pca_frame(A); cb, vb = pca_frame(B)
    treeB = cKDTree(B)
    best = None
    for flip in (1, -1):
        va_f = va.copy(); va_f[:, 0] *= flip; va_f[:, 2] = np.cross(va_f[:, 0], va_f[:, 1])
        R0 = vb @ va_f.T
        if np.linalg.det(R0) < 0:
            R0[:, 2] *= -1
        cur = Transform(R=R0, t=cb - R0 @ ca, s=1.0, method="icp")
        for _ in range(iters):
            d, idx = treeB.query(cur.apply(A))
            if d.max() <= 1e-9:
                break  # already aligned
            keep = d <= np.percentile(d, 90)  # trim outliers / unmatched ends; ties are kept
            if keep.sum() < min_corr:
                raise ValueError(f"only {int(keep.sum())} ICP correspondences after trimming; need {min_corr}")
            T = _fit_similarity(A[keep], B[idx[keep]], with_scale=with_scale)
            converged = np.allclose(T.t, cur.t, atol=1e-4) and np.allclose(T.R, cur.R, atol=1e-6)
            cur = T
            if converged:
                break
        d, _ = treeB.query(cur.apply(A))
        cur.residuals = d
        cur.method = "icp_geometry_only"
        if best is None or cur.rms < best.rms:
            best = cur
    return best
