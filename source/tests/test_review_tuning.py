import random

import numpy as np

from cavemap.leads import ranking, tuning


def _rows_and_cands(n=120, seed=0, rule=None):
    """Synthetic leads: the shipped logit tracks depth; the caver's rule may disagree."""
    rng = random.Random(seed)
    rows, cands = [], []
    for i in range(n):
        depth = rng.uniform(0.6, 6.0)
        road = rng.uniform(0.0, 500.0)
        x = [depth, depth / 2, 2.5, 20.0, 0.7, 0.1, 0.0, 0.0, road, 0.0, 0.0, 120.0, 2.0]
        rows.append({"id": i + 1, "logit": depth - 3.0, "x": x})
        status = "unreviewed"
        if rule is not None and i < 80:
            status = "accepted" if rule(depth, road, rng) else "rejected"
        cands.append({"id": i + 1, "status": status, "field_result": None, "lon": -86.0, "lat": 37.0,
                      "notes": "secret", "origin": "detector"})
    return rows, cands


def test_labels_come_from_reviews_and_field_results():
    assert tuning.label_of({"status": "unreviewed"}) is None
    assert tuning.label_of({"status": "accepted"}) == (1, 1.0, "review")
    assert tuning.label_of({"status": "rejected"}) == (0, 1.0, "review")
    # Field results outrank the screen decision and count more.
    assert tuning.label_of({"status": "accepted", "field_result": "water"}) == (0, tuning.FIELD_WEIGHT, "field")
    assert tuning.label_of({"status": "rejected", "field_result": "blocked_sink"})[0] == 1
    assert tuning.label_of({"status": "accepted", "field_result": "not_accessible"}) == (1, 1.0, "review")


def test_tuning_follows_a_caver_who_disagrees_with_the_shipped_model():
    # This caver rejects anything within 150 m of a road, however deep: the shipped logit ignores roads.
    rows, cands = _rows_and_cands(rule=lambda depth, road, rng: road > 150 and depth > 1.5)
    out = tuning.tune(rows, cands)
    assert out["used"] and out["decisions"] == 80
    assert out["auc"]["tuned"] > out["auc"]["shipped"]
    near_road = [r["id"] for r in rows if r["x"][8] < 100 and r["x"][0] > 4]
    far = [r["id"] for r in rows if r["x"][8] > 300 and r["x"][0] > 4]
    assert np.mean([out["logits"][i] for i in far]) > np.mean([out["logits"][i] for i in near_road])


def test_tuning_keeps_the_shipped_model_without_enough_or_useful_decisions():
    rows, cands = _rows_and_cands(rule=lambda depth, road, rng: depth > 3)
    for c in cands[20:]:
        c["status"] = "unreviewed"
    assert tuning.tune(rows, cands) == {"used": False, "decisions": 20, "logits": {}}
    # Decisions that already agree with the shipped ranking give it nothing to fix.
    rows, cands = _rows_and_cands(rule=lambda depth, road, rng: depth > 3)
    assert tuning.tune(rows, cands)["used"] is False


def test_decision_log_has_measurements_only():
    rows, cands = _rows_and_cands(rule=lambda depth, road, rng: depth > 3)
    log = tuning.decision_log("7:2026-10-05", rows, cands)
    assert len(log) == 80
    keys = set(log[0])
    assert not keys & {"lon", "lat", "notes", "name", "id", "image_path"}
    assert set(ranking.FEATURES) <= keys and {"label", "source", "property", "shipped_logit"} <= keys
    assert len({r["property"] for r in log}) == 1 and "7:" not in log[0]["property"]


def test_trainer_reads_app_decision_logs(tmp_path):
    import importlib.util
    import json
    import sys
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "train_model", Path(__file__).resolve().parents[1] / "scripts" / "lead_training" / "train_model.py")
    train = importlib.util.module_from_spec(spec)
    sys.modules["train_model"] = train
    spec.loader.exec_module(train)

    rows, cands = _rows_and_cands(rule=lambda depth, road, rng: depth > 3)
    cands[0]["field_result"] = "cave"
    log = tuning.decision_log("p1", rows, cands)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / f"decisions-{log[0]['property']}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in log))
    loaded = train.load_decisions([tmp_path])
    assert len(loaded) == 80 and {r["group"] for r in loaded} == {f"user:{log[0]['property']}"}
    assert sorted({r["weight"] for r in loaded}) == [1.0, tuning.FIELD_WEIGHT]
    X = train.matrix(loaded, train.ALL_FEATURES)
    assert X.shape == (80, len(train.ALL_FEATURES))
    assert np.allclose(X[:, : len(ranking.FEATURES)], np.array([r["x"] for r in rows[:80]]), atol=1e-3)
    assert np.isnan(X[:, len(ranking.FEATURES):]).all()  # no terrain in decision logs


def test_reasons_name_what_moved_the_score():
    model = ranking.load_model()
    assert len(model["reference"]) == len(ranking.FEATURES)
    # A deep, round, large bowl far from roads among other dips vs. a shallow ditch beside a highway.
    bowl = {"depth_m": 4.0, "mean_depth_m": 1.8, "area_m2": 2500, "width_m": 56, "compactness": 0.9,
            "depth_ratio": 0.07, "flat_floor_m2": 0, "road_m": 450, "road_kind": "local",
            "nn_dist_m": 60, "dips_within_250m": 6}
    ditch = {"depth_m": 0.7, "mean_depth_m": 0.3, "area_m2": 60, "width_m": 9, "compactness": 0.2,
             "depth_ratio": 0.08, "flat_floor_m2": 30, "road_m": 6, "road_kind": "highway",
             "nn_dist_m": 500, "dips_within_250m": 0}
    good = ranking.explain(model, ranking.features(bowl))
    bad = ranking.explain(model, ranking.features(ditch))
    assert good["for"] and bad["against"]
    assert all(r["effect"] > 0 for r in good["for"]) and all(r["effect"] < 0 for r in bad["against"])
    assert len(good["for"]) <= 3 and len(bad["against"]) <= 2
    words = " ".join(r["text"] for r in bad["against"])
    assert any(w in words for w in ("highway", "small", "shallow", "elongated", "no other dips", "flat floor"))
    # The effects explain the gap between the two scores in the right direction.
    assert ranking.raw_score(model, ranking.features(bowl)) > ranking.raw_score(model, ranking.features(ditch))


def test_explore_order_mixes_in_low_ranked_leads_stably():
    ids = list(range(1, 101))
    order = tuning.explore_order(ids, seed="project-3")
    assert sorted(order) == ids and order == tuning.explore_order(ids, seed="project-3")
    slots = order[9::10]
    assert len(slots) == 10 and all(i > 50 for i in slots)   # every 10th slot is from the bottom half
    assert order[:9] == list(range(1, 10))                    # the rest keeps model order
    assert tuning.explore_order(ids[:15], seed="x") == ids[:15]  # short lists are left alone
