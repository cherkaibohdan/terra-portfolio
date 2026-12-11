"""Persistence tests: review decisions must survive a restart."""

from __future__ import annotations

from cavemap.leads.depressions import Candidate
from cavemap.leads.store import LeadStore

BOUNDARY = [(-98.31, 30.196), (-98.287, 30.196), (-98.287, 30.214), (-98.31, 30.214)]


def _candidate(local_id: int, lon: float, lat: float, score: float = 50.0) -> Candidate:
    return Candidate(
        local_id=local_id,
        lon=lon,
        lat=lat,
        depth_m=1.5 + local_id * 0.1,
        mean_depth_m=0.8,
        area_m2=120.0,
        width_m=12.0,
        compactness=0.8,
        depth_ratio=0.12,
        score=score,
        score_parts={"depth": 12.0, "shape": 20.0, "size": 20.0, "steepness": 7.0},
        rim_elev_m=400.0,
        floor_elev_m=398.5,
    )


def test_reviews_survive_a_restart(tmp_path):
    store = LeadStore(tmp_path / "leads")
    project_id = store.create_project("Test ranch", BOUNDARY)
    store.replace_candidates(
        project_id, [_candidate(i, -98.30 + i * 0.001, 30.20, 60 - i) for i in range(1, 13)]
    )
    rows = store.list_candidates(project_id)
    assert len(rows) == 12

    store.review_candidate(rows[0]["id"], priority=1, notes="deep sink by the fence line")
    store.review_candidate(rows[1]["id"], priority=3)
    store.review_candidate(rows[2]["id"], status="rejected", notes="stock tank")
    store.save_image(rows[0]["id"], "entrance.jpg", b"\xff\xd8\xff\xd9")

    # A brand new store object on the same directory stands in for a restart.
    reopened = LeadStore(tmp_path / "leads")
    persisted = {row["local_id"]: row for row in reopened.list_candidates(project_id)}

    first = persisted[rows[0]["local_id"]]
    assert first["status"] == "accepted"
    assert first["priority"] == 1
    assert first["notes"] == "deep sink by the fence line"
    assert first["image_path"] and (reopened.uploads / first["image_path"]).exists()
    assert persisted[rows[1]["local_id"]]["priority"] == 3
    rejected = persisted[rows[2]["local_id"]]
    assert rejected["status"] == "rejected" and rejected["priority"] is None

    summary = reopened.summary(project_id)
    assert {k: summary[k] for k in ("unreviewed", "accepted", "rejected", "total", "with_notes", "with_images")} == {
        "unreviewed": 9,
        "accepted": 2,
        "rejected": 1,
        "total": 12,
        "with_notes": 2,
        "with_images": 1,
    }


def test_setting_a_priority_accepts_and_rejecting_clears_priority(tmp_path):
    store = LeadStore(tmp_path / "leads")
    project_id = store.create_project("Test ranch", BOUNDARY)
    store.replace_candidates(project_id, [_candidate(1, -98.30, 30.20)])
    candidate_id = store.list_candidates(project_id)[0]["id"]

    accepted = store.review_candidate(candidate_id, priority=2)
    assert accepted["status"] == "accepted" and accepted["priority"] == 2

    rejected = store.review_candidate(candidate_id, status="rejected")
    assert rejected["status"] == "rejected" and rejected["priority"] is None
    assert rejected["reviewed_at"]


def test_rerunning_the_detector_keeps_existing_reviews(tmp_path):
    store = LeadStore(tmp_path / "leads")
    project_id = store.create_project("Test ranch", BOUNDARY)
    store.replace_candidates(project_id, [_candidate(1, -98.3000, 30.2000), _candidate(2, -98.2990, 30.2000)])
    rows = store.list_candidates(project_id, sort="id")
    store.review_candidate(rows[0]["id"], priority=1, notes="keep me")

    # Same pin, renumbered, plus a new one.
    store.replace_candidates(
        project_id,
        [_candidate(1, -98.2990, 30.2000), _candidate(2, -98.3000, 30.2000), _candidate(3, -98.2980, 30.2000)],
    )
    after = {(round(r["lon"], 4), round(r["lat"], 4)): r for r in store.list_candidates(project_id)}
    carried = after[(-98.3, 30.2)]
    assert carried["priority"] == 1 and carried["notes"] == "keep me"
    assert after[(-98.299, 30.2)]["status"] == "unreviewed"
    assert store.summary(project_id)["total"] == 3


def test_invalid_review_values_are_rejected(tmp_path):
    store = LeadStore(tmp_path / "leads")
    project_id = store.create_project("Test ranch", BOUNDARY)
    store.replace_candidates(project_id, [_candidate(1, -98.30, 30.20)])
    candidate_id = store.list_candidates(project_id)[0]["id"]
    for bad in ({"status": "maybe"}, {"priority": 0}, {"priority": 9}):
        try:
            store.review_candidate(candidate_id, **bad)
        except ValueError:
            continue
        raise AssertionError(f"expected ValueError for {bad}")


def test_imported_points_append_after_detector_candidates(tmp_path):
    store = LeadStore(tmp_path / "leads")
    project_id = store.create_project("Test ranch", BOUNDARY)
    store.replace_candidates(project_id, [_candidate(1, -98.30, 30.20), _candidate(2, -98.299, 30.20)])
    store.add_points(
        project_id,
        [{"lon": -98.2985, "lat": 30.2015, "notes": "Gaia pin: possible entrance"}],
        origin="import",
    )
    rows = store.list_candidates(project_id, sort="id")
    assert [row["local_id"] for row in rows] == [1, 2, 3]
    assert rows[2]["origin"] == "import"
    assert rows[2]["notes"].startswith("Gaia pin")


def test_review_stats_measure_active_time_and_hit_rate(tmp_path):
    from datetime import datetime, timedelta, timezone

    from cavemap.leads.depressions import Candidate
    from cavemap.leads.store import LeadStore

    store = LeadStore(tmp_path)
    pid = store.create_project("p", [(-98.3, 30.2), (-98.29, 30.2), (-98.29, 30.21)])
    pins = [Candidate(local_id=i, lon=-98.3 + i * 1e-3, lat=30.2, depth_m=1, mean_depth_m=1, area_m2=50,
                      width_m=8, compactness=1, depth_ratio=.1, score=80 - i * 5) for i in range(1, 7)]
    store.replace_candidates(pid, pins)
    rows = store.list_candidates(pid, sort="id")
    t0 = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
    # 4 decisions 20 s apart, a 2-hour break, 2 more 30 s apart.
    times = [t0, t0 + timedelta(seconds=20), t0 + timedelta(seconds=40), t0 + timedelta(seconds=60),
             t0 + timedelta(hours=2), t0 + timedelta(hours=2, seconds=30)]
    with store._connect() as conn:
        for row, when, prio in zip(rows, times, (1, 2, None, 4, 5, None)):
            status = "accepted" if prio else "rejected"
            conn.execute("UPDATE candidates SET status=?, priority=?, reviewed_at=? WHERE id=?",
                         (status, prio, when.isoformat(), row["id"]))
    store.record_field_result(rows[0]["id"], "cave")
    store.record_field_result(rows[1]["id"], "water")
    stats = store.review_stats(pid)
    assert stats["reviewed"] == 6 and stats["sessions"] == 2
    assert stats["active_seconds"] == 60 + 30 + 2 * 20  # gaps plus one typical decision per session
    assert stats["field_checked"] == 2 and stats["field_hit_rate"] == 0.5
    assert stats["mean_score_priority_1_2"] > stats["mean_score_priority_4_5"]


def test_manual_order_drives_priority_sort(tmp_path):
    from cavemap.leads.depressions import Candidate
    from cavemap.leads.store import LeadStore

    store = LeadStore(tmp_path)
    pid = store.create_project("p", [(-98.3, 30.2), (-98.29, 30.2), (-98.29, 30.21)])
    store.replace_candidates(pid, [Candidate(local_id=i, lon=-98.3 + i * 1e-3, lat=30.2, depth_m=1, mean_depth_m=1,
                                             area_m2=50, width_m=8, compactness=1, depth_ratio=.1, score=90 - i)
                                   for i in range(1, 4)])
    rows = store.list_candidates(pid, sort="id")
    for row in rows:
        store.review_candidate(row["id"], priority=2)
    store.set_manual_order(pid, [rows[2]["id"], rows[0]["id"], rows[1]["id"]])
    ordered = [r["local_id"] for r in store.list_candidates(pid, status="accepted", sort="priority")]
    assert ordered == [3, 1, 2]
