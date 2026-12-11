"""Tune the sinkhole ranking to one property from the caver's own decisions (no extra input).

Labels come from what the reviewer already does: accept or reject, and field results, which count
three times as much because someone stood there. The tuned model is a small, heavily regularised
correction on top of the shipped model (its log-odds stay as an offset, plus a slope on them and six
key measurements), so a few dozen decisions nudge the ranking rather than replace it. It is used
only when it ranks held-out decisions clearly better than the shipped model (repeated k-fold within
the property); otherwise the shipped ranking stands. Simulated on Virginia (docs/31): looser gates
adopted corrections that made rankings worse; with this one, 80 decisions that follow a real pattern
tuned 7 of 18 properties (mean held-out AUC 0.754 -> 0.781) and coin-flip decisions tuned none.

``decision_log`` writes the same decisions without coordinates or names (measurements only), so
pooled releases of the shared model can learn from every user without collecting cave locations.
"""

from __future__ import annotations

import hashlib
import math
import random
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .ranking import FEATURES

MIN_DECISIONS = 40
MIN_EACH = 8
FIELD_WEIGHT = 3.0
L2 = 10.0         # pull toward "no correction"; inputs are standardised
FOLDS = 5
REPEATS = 3
AUC_GAIN = 0.03   # held-out ranking gain needed before the tuned ranking is used
MIN_AUC = 0.60    # and it must rank the caver's held-out decisions clearly better than chance
# Measurements the correction may reweight (indices into ranking.FEATURES).
TUNED = [FEATURES.index(n) for n in ("depth_m", "mean_depth_m", "log_area", "compactness", "road_m", "flat_frac")]

FIELD_YES = {"cave", "blocked_sink", "sink_no_cave"}
FIELD_NO = {"water", "human_made", "nothing"}


def label_of(c: Dict) -> Optional[Tuple[int, float, str]]:
    """(label, weight, source) from a lead's review state, or None if it carries no signal."""
    field = c.get("field_result")
    if field in FIELD_YES:
        return 1, FIELD_WEIGHT, "field"
    if field in FIELD_NO:
        return 0, FIELD_WEIGHT, "field"
    if c.get("status") == "accepted":
        return 1, 1.0, "review"
    if c.get("status") == "rejected":
        return 0, 1.0, "review"
    return None


def _design(rows_x: np.ndarray, offset: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    """[1, shipped log-odds, standardised key measurements] for the correction."""
    Z = (rows_x[:, TUNED] - mu) / sd
    return np.hstack([np.ones((len(Z), 1)), offset[:, None] / 4.0, Z])


def _loss(A, offset, y, w, beta, reg) -> float:
    z = np.clip(offset + A @ beta, -30, 30)
    return float(np.sum(w * (np.logaddexp(0, z) - y * z)) + 0.5 * np.sum(reg * beta ** 2))


def _fit(A: np.ndarray, offset: np.ndarray, y: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Weighted L2 logistic correction with an offset; damped Newton so it cannot run away."""
    beta = np.zeros(A.shape[1])
    reg = np.full(A.shape[1], L2)
    reg[0] = 1.0
    loss = _loss(A, offset, y, w, beta, reg)
    for _ in range(50):
        p = 1.0 / (1.0 + np.exp(-np.clip(offset + A @ beta, -30, 30)))
        grad = A.T @ (w * (p - y)) + reg * beta
        H = (A * (w * p * (1 - p))[:, None]).T @ A + np.diag(reg)
        step = np.linalg.solve(H, grad)
        t = 1.0
        while t > 1e-4:
            trial = beta - t * step
            new = _loss(A, offset, y, w, trial, reg)
            if new <= loss:
                break
            t /= 2
        else:
            break
        beta, gain, loss = trial, loss - new, new
        if gain < 1e-8:
            break
    return beta


def _logloss(y, z, w) -> float:
    z = np.clip(z, -30, 30)
    return float(np.sum(w * (np.logaddexp(0, z) - y * z)) / np.sum(w))


def _auc(y: np.ndarray, s: np.ndarray, w: np.ndarray) -> float:
    pos, neg = y == 1, y == 0
    if not pos.any() or not neg.any():
        return float("nan")
    wins = (s[pos][:, None] > s[neg][None, :]) + 0.5 * (s[pos][:, None] == s[neg][None, :])
    ww = w[pos][:, None] * w[neg][None, :]
    return float((wins * ww).sum() / ww.sum())


def tune(rows: Sequence[Dict], candidates: Sequence[Dict]) -> Dict:
    """Tuned log-odds per lead id if the caver's decisions clearly improve on the shipped ranking.

    ``rows`` come from ranking.score_rows (id, logit, base features). Returns
    {"used": bool, "decisions": n, "logits": {id: log-odds} (only when used), ...}.
    """
    by_id = {int(c["id"]): c for c in candidates}
    labelled = [(r, label_of(by_id[r["id"]])) for r in rows if r["id"] in by_id]
    labelled = [(r, lab) for r, lab in labelled if lab is not None]
    y = np.array([lab[0] for _, lab in labelled], dtype=float)
    info = {"used": False, "decisions": len(labelled), "logits": {}}
    if len(labelled) < MIN_DECISIONS or y.sum() < MIN_EACH or (len(y) - y.sum()) < MIN_EACH:
        return info
    w = np.array([lab[1] for _, lab in labelled])
    X_all = np.array([r["x"] for r in rows], dtype=float)
    mu, sd = X_all[:, TUNED].mean(axis=0), X_all[:, TUNED].std(axis=0)
    sd[sd < 1e-9] = 1.0
    off = np.array([r["logit"] for r, _ in labelled])
    A = _design(np.array([r["x"] for r, _ in labelled], dtype=float), off, mu, sd)

    base_loss, tuned_loss, base_auc, tuned_auc = [], [], [], []
    for rep in range(REPEATS):
        order = list(range(len(labelled)))
        random.Random(1000 * rep + len(labelled)).shuffle(order)
        held = np.zeros(len(labelled))
        for k in range(FOLDS):
            te = np.array([i for n, i in enumerate(order) if n % FOLDS == k])
            tr = np.array([i for n, i in enumerate(order) if n % FOLDS != k])
            held[te] = off[te] + A[te] @ _fit(A[tr], off[tr], y[tr], w[tr])
        base_loss.append(_logloss(y, off, w))
        tuned_loss.append(_logloss(y, held, w))
        base_auc.append(_auc(y, off, w))
        tuned_auc.append(_auc(y, held, w))
    b_loss, t_loss = float(np.mean(base_loss)), float(np.mean(tuned_loss))
    b_auc, t_auc = float(np.mean(base_auc)), float(np.mean(tuned_auc))
    info["auc"] = {"shipped": round(b_auc, 3), "tuned": round(t_auc, 3)}
    info["logloss"] = {"shipped": round(b_loss, 4), "tuned": round(t_loss, 4)}
    # Gate on ranking, which is what the caver sees. A calibration gain alone is not enough: on
    # coin-flip decisions a flatter model "wins" on log-loss without ranking anything better.
    if not (t_auc >= b_auc + AUC_GAIN and t_auc >= MIN_AUC and t_loss <= b_loss):
        return info
    beta = _fit(A, off, y, w)
    logits_all = np.array([r["logit"] for r in rows])
    z = logits_all + _design(X_all, logits_all, mu, sd) @ beta
    info["used"] = True
    info["logits"] = {r["id"]: float(np.clip(v, -40, 40)) for r, v in zip(rows, z)}
    return info


def decision_log(project_key: str, rows: Sequence[Dict], candidates: Sequence[Dict]) -> List[Dict]:
    """Decisions with measurements only: no coordinates, names, notes or photos.

    ``project_key`` is hashed so records from one property group together without identifying it.
    """
    by_id = {int(c["id"]): c for c in candidates}
    key = hashlib.sha256(project_key.encode()).hexdigest()[:12]
    out = []
    for r in rows:
        c = by_id.get(r["id"])
        lab = label_of(c) if c else None
        if lab is None:
            continue
        out.append({
            "property": key, "label": lab[0], "source": lab[2],
            "status": c.get("status"), "priority": c.get("priority"), "field_result": c.get("field_result"),
            "shipped_logit": round(r["logit"], 4), "algorithm_score": c.get("score"),
            **{name: (None if isinstance(v, float) and math.isnan(v) else round(float(v), 4))
               for name, v in zip(FEATURES, r["x"])},
        })
    return out


def explore_order(ids_by_score: Sequence[int], seed: str, every: int = 10) -> List[int]:
    """Put one lower-ranked lead in every ``every``-th slot (stable per project).

    Reviewers mostly look at the top of the list, so without this the ranking would only ever
    learn from what it already likes.
    """
    ids = list(ids_by_score)
    n = len(ids)
    if n < 2 * every:
        return ids
    rng = random.Random(seed)
    pool = ids[n // 2:]
    rng.shuffle(pool)
    picks = pool[: n // every]
    rest = [i for i in ids if i not in set(picks)]
    out = []
    for slot in range(n):
        if (slot + 1) % every == 0 and picks:
            out.append(picks.pop())
        elif rest:
            out.append(rest.pop(0))
        else:
            out.append(picks.pop())
    return out
