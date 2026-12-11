"""Train and evaluate the dip ranking model on one or more labelled state datasets.

Every evaluation is held out by geography, so a model cannot score well by memorising neighbouring
squares: leave one region out (train on every other region, both states), and train on one state,
test on the other. The baseline is the app's hand-weighted score. Labels come from state sinkhole
inventories (see build_dataset.py), which are incomplete, so absolute precision is a lower bound.

    python scripts/lead_training/train_model.py --data data/private/training/va-pilot \\
        --data data/private/training/ky-pilot [--export src/cavemap/leads/sinkhole_model.json]

Each dataset directory is read from dips_terrain.jsonl if present (add_terrain.py), else dips.jsonl.

``--decisions DIR`` (repeatable) adds cavers' review decisions: the measurements-only
decisions-*.jsonl files every copy of the app writes (cavemap.leads.tuning.decision_log), searched
recursively. They join training with field results weighted x3, and a ship check reports whether
the retrained model beats the shipped one on each caver's property held out, without losing ground
on the held-out map regions.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from cavemap.leads import ranking  # noqa: E402

ALL_FEATURES = ranking.FEATURES + ranking.TERRAIN
GEOLOGY = ["carbonate", "carbonate_dist_m"]
N_GEOLOGY = len(GEOLOGY)
SHIP_GAIN = 0.02      # mean held-out AUC gain on cavers' properties needed to ship a retrained model
SHIP_MAP_LOSS = 0.03  # largest average-precision loss tolerated on the held-out map regions
GBM = dict(max_iter=250, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=30, l2_regularization=1.0,
           random_state=0)


def featurize(r: dict) -> list:
    """The app's base features (cavemap.leads.ranking) plus optional bedrock (Virginia only)."""
    return ranking.features(r) + [np.nan if r.get(k) is None else r[k] for k in GEOLOGY]


def precision_at_k(rows, scores, k=10) -> float:
    """Mean over squares (with >= k dips) of the share of the top k that are mapped sinkholes."""
    by_sq = defaultdict(list)
    for r, s in zip(rows, scores):
        by_sq[r["square"]].append((s, r["label"]))
    vals = [np.mean([l for _, l in sorted(v, key=lambda t: -t[0])[:k]]) for v in by_sq.values() if len(v) >= k]
    return float(np.mean(vals)) if vals else float("nan")


def metrics(rows, y, scores) -> dict:
    return {
        "auc": round(roc_auc_score(y, scores), 3),
        "avg_precision": round(average_precision_score(y, scores), 3),
        "precision_top10": round(precision_at_k(rows, scores, 10), 3),
        "precision_top5": round(precision_at_k(rows, scores, 5), 3),
    }


def load(dirs) -> list:
    rows = []
    for d in dirs:
        path = d / "dips_terrain.jsonl"
        for line in (path if path.exists() else d / "dips.jsonl").open():
            r = json.loads(line)
            r["state"] = d.name.split("-")[0]
            r["group"] = f"{r['state']}:{r['region']}"
            r["square"] = f"{r['state']}:{r['square']}"
            rows.append(r)
    return rows


def load_decisions(dirs) -> list:
    """Cavers' decisions from decision logs; each property is its own group, never split."""
    from cavemap.leads.tuning import FIELD_WEIGHT

    rows = []
    for d in dirs:
        for path in sorted(Path(d).rglob("decisions-*.jsonl")):
            for line in path.open():
                r = json.loads(line)
                rows.append({
                    "_x": [np.nan if r.get(n) is None else float(r[n]) for n in ranking.FEATURES],
                    "label": int(r["label"]), "weight": FIELD_WEIGHT if r.get("source") == "field" else 1.0,
                    "state": "user", "group": f"user:{r['property']}", "square": f"user:{r['property']}",
                    "score": float(r.get("algorithm_score") or 0.0), "shipped_logit": float(r["shipped_logit"]),
                })
    return rows


def matrix(rows, names) -> np.ndarray:
    def vec(r):
        if "_x" in r:  # decision-log rows carry base features only
            return r["_x"] + [np.nan] * (len(names) - len(ranking.FEATURES))
        return ranking.model_features(r, names)
    return np.array([vec(r)[: len(names)] for r in rows], dtype=float)


def fit_logistic(X, y):
    mean = np.nanmean(X, axis=0)
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=3000)).fit(np.where(np.isnan(X), mean, X), y)
    return lambda Z: model.predict_proba(np.where(np.isnan(Z), mean, Z))[:, 1]


def fit_gbm(X, y, w=None):
    return HistGradientBoostingClassifier(**GBM).fit(X, y, sample_weight=w)


def decision_check(map_rows, dec_rows, names) -> dict:
    """Would retraining on cavers' decisions improve the shared model? Everything held out.

    Per caver property: the model trained on maps plus every *other* property vs the shipped
    model's own scores. Per map region: trained with vs without all decisions.
    """
    rows = map_rows + dec_rows
    X = matrix(rows, names)
    y = np.array([r["label"] for r in rows])
    w = np.array([r.get("weight", 1.0) for r in rows])
    groups = np.array([r["group"] for r in rows])
    is_dec = np.array(["_x" in r for r in rows])
    out = {"properties": {}, "map_regions": {}}
    for g in sorted({r["group"] for r in dec_rows}):
        te = groups == g
        if len(set(y[te])) < 2 or te.sum() < 10:
            continue
        te_rows = [r for r, k in zip(rows, te) if k]
        shipped = np.array([r["shipped_logit"] for r in te_rows])
        retrained = fit_gbm(X[~te], y[~te], w[~te]).predict_proba(X[te])[:, 1]
        out["properties"][g] = {"decisions": int(te.sum()),
                                "shipped_auc": round(roc_auc_score(y[te], shipped, sample_weight=w[te]), 3),
                                "retrained_auc": round(roc_auc_score(y[te], retrained, sample_weight=w[te]), 3)}
    for g in sorted({r["group"] for r in map_rows}):
        te = groups == g
        te_rows = [r for r, k in zip(rows, te) if k]
        without = fit_gbm(X[~te & ~is_dec], y[~te & ~is_dec]).predict_proba(X[te])[:, 1]
        with_dec = fit_gbm(X[~te], y[~te], w[~te]).predict_proba(X[te])[:, 1]
        out["map_regions"][g] = {"ap_without_decisions": metrics(te_rows, y[te], without)["avg_precision"],
                                 "ap_with_decisions": metrics(te_rows, y[te], with_dec)["avg_precision"]}
    props, regs = out["properties"].values(), out["map_regions"].values()
    gain = float(np.mean([p["retrained_auc"] - p["shipped_auc"] for p in props])) if props else 0.0
    loss = float(np.mean([r["ap_without_decisions"] - r["ap_with_decisions"] for r in regs])) if regs else 0.0
    better = sum(p["retrained_auc"] > p["shipped_auc"] for p in props)
    out["mean_property_auc_gain"] = round(gain, 3)
    out["properties_improved"] = f"{better} of {len(props)}"
    out["mean_map_ap_loss"] = round(loss, 3)
    # Cavers' decisions are the product's real target; the state maps are a proxy that guards
    # against a retrain that breaks the ranking, so a small loss on them is acceptable.
    out["ship"] = bool(props) and gain >= SHIP_GAIN and better > len(props) / 2 and loss <= SHIP_MAP_LOSS
    return out


def evaluate(rows, y, train_mask, test_mask, X_base, X_all) -> dict:
    te_rows = [r for r, k in zip(rows, test_mask) if k]
    yt, tr = y[test_mask], train_mask
    return {
        "test_dips": int(test_mask.sum()), "test_positive_rate": round(float(yt.mean()), 3),
        "current_score": metrics(te_rows, yt, np.array([r["score"] for r in te_rows])),
        "logistic": metrics(te_rows, yt, fit_logistic(X_base[tr], y[tr])(X_base[test_mask])),
        "boosted_trees": metrics(te_rows, yt, fit_gbm(X_base[tr], y[tr]).predict_proba(X_base[test_mask])[:, 1]),
        "boosted_trees_terrain": metrics(te_rows, yt,
                                         fit_gbm(X_all[tr], y[tr]).predict_proba(X_all[test_mask])[:, 1]),
    }


def export_trees(gbm, names, X, info: dict) -> dict:
    """Serialise a fitted HistGradientBoostingClassifier for cavemap.leads.ranking (pure Python)."""
    trees = []
    for (pred,) in gbm._predictors:
        # Thresholds stay exact: many sit a hair below a rounded data value, and rounding them flips branches.
        trees.append([[int(n["feature_idx"]), float(n["num_threshold"]), int(n["missing_go_to_left"]),
                       int(n["left"]), int(n["right"]), round(float(n["value"]), 6), int(n["is_leaf"])]
                      for n in pred.nodes])
    model = {**info, "kind": "boosted_trees", "features": list(names),
             "baseline": round(float(np.ravel(gbm._baseline_prediction)[0]), 6), "trees": trees}
    # The app must reproduce scikit-learn's scores.
    sk = gbm.predict_proba(X)[:, 1]
    ours = np.array([1.0 / (1.0 + np.exp(-ranking.raw_score(model, list(x)))) for x in X])
    worst = float(np.max(np.abs(sk - ours)))
    if worst > 1e-4:
        raise RuntimeError(f"exported trees disagree with scikit-learn by {worst}")
    return model


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", required=True, type=Path, action="append")
    ap.add_argument("--export", type=Path, help="fit boosted trees on all given data and write them as JSON for "
                                                 "cavemap.leads.ranking")
    ap.add_argument("--terrain", action="store_true", help="include terrain features in the exported model")
    ap.add_argument("--decisions", type=Path, action="append", default=[],
                    help="folder of app decision logs (decisions-*.jsonl, searched recursively)")
    ap.add_argument("--report", type=Path, help="where to write the evaluation report (default: first --data)")
    args = ap.parse_args(argv)

    rows = load(args.data)
    y = np.array([r["label"] for r in rows])
    groups = np.array([r["group"] for r in rows])
    states = np.array([r["state"] for r in rows])
    X_base, X_all = matrix(rows, ranking.FEATURES), matrix(rows, ALL_FEATURES)

    report = {"dips": len(rows), "squares": len({r["square"] for r in rows}), "positives": int(y.sum()),
              "features": ALL_FEATURES, "by_group": {}, "leave_region_out": {}, "cross_state": {}}
    for g in sorted(set(groups)):
        m = groups == g
        report["by_group"][g] = {"dips": int(m.sum()), "positives": int(y[m].sum()),
                                 "squares": len({r["square"] for r, k in zip(rows, m) if k})}
    for g in sorted(set(groups)):
        report["leave_region_out"][g] = evaluate(rows, y, groups != g, groups == g, X_base, X_all)
    if len(set(states)) > 1:
        for s in sorted(set(states)):
            report["cross_state"][f"train_other_test_{s}"] = evaluate(rows, y, states != s, states == s, X_base, X_all)
    summary = defaultdict(list)
    for fold in report["leave_region_out"].values():
        for k in ("current_score", "logistic", "boosted_trees", "boosted_trees_terrain"):
            summary[k].append(fold[k])
    report["leave_region_out_mean"] = {k: {m: round(float(np.mean([f[m] for f in v])), 3) for m in v[0]}
                                       for k, v in summary.items()}

    importances = defaultdict(list)
    for g in sorted(set(groups)):
        tr, te = groups != g, groups == g
        pi = permutation_importance(fit_gbm(X_all[tr], y[tr]), X_all[te], y[te], scoring="average_precision",
                                    n_repeats=5, random_state=0)
        for name, v in zip(ALL_FEATURES, pi.importances_mean):
            importances[name].append(v)
    report["feature_importance_avg_precision_drop"] = dict(sorted(
        ((k, round(float(np.mean(v)), 4)) for k, v in importances.items()), key=lambda t: -t[1]))

    dec_rows = load_decisions(args.decisions) if args.decisions else []
    if dec_rows:
        names = ALL_FEATURES if args.terrain else ranking.FEATURES
        report["decisions"] = {"count": len(dec_rows), "properties": len({r["group"] for r in dec_rows}),
                               "check": decision_check(rows, dec_rows, names)}

    if args.export:
        kind = "boosted_trees_terrain" if args.terrain else "boosted_trees"
        names = ALL_FEATURES if args.terrain else ranking.FEATURES
        X = X_all if args.terrain else X_base
        sources = {"va": "Virginia Energy DGMR sinkhole inventory (2023-07)",
                   "ky": "Kentucky Geological Survey LiDAR-derived sinkhole map"}
        present = sorted(set(states))
        info = {
            "name": "Sinkhole ranking v2 (beta): " + " + ".join({"va": "Virginia", "ky": "Kentucky"}[s] for s in present),
            "fitted": date.today().isoformat(),
            "trained_on": f"{len(rows)} app-detected dips in {report['squares']} squares, labelled by the "
                          + " and the ".join(sources[s] for s in present) + "; see docs/31",
            "meaning": "0-100 ranking of 'looks like a mapped sinkhole'. Not a probability of a cave.",
            "held_out": {"leave_region_out_mean": report["leave_region_out_mean"][kind],
                         "current_score_same_test": report["leave_region_out_mean"]["current_score"]},
        }
        if dec_rows:
            if not report["decisions"]["check"]["ship"]:
                print("ship check failed: cavers' decisions did not improve held-out results; model not written")
                args.export = None
            else:
                info["name"] += f", + {len(dec_rows)} caver decisions"
                info["trained_on"] += (f"; plus {len(dec_rows)} review decisions from "
                                       f"{report['decisions']['properties']} properties (measurements only)")
                info["held_out"]["caver_properties"] = report["decisions"]["check"]["mean_property_auc_gain"]
        if args.export:
            # Typical values per measurement, for the app's plain-language reasons (ranking.explain).
            info["reference"] = [round(float(v), 4) for v in np.nanmedian(X_base, axis=0)]
            all_rows = rows + dec_rows
            X = matrix(all_rows, names)
            yy = np.array([r["label"] for r in all_rows])
            ww = np.array([r.get("weight", 1.0) for r in all_rows])
            model = export_trees(fit_gbm(X, yy, ww), names, X, info)
            args.export.write_text(json.dumps(model, separators=(",", ":")) + "\n")
            print(f"model written to {args.export} ({len(model['trees'])} trees)")

    out = args.report or (args.data[0] / "model_report.json")
    out.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("dips", "squares", "positives", "by_group", "leave_region_out_mean",
                                             "cross_state", "feature_importance_avg_precision_drop",
                                             "decisions") if k in report}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
