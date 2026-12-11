"""Caves, trips with call-out times, media, logbook and coordinate fuzzing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from cavemap.terra.store import TerraStore, fuzz_coordinate, trip_timing


@pytest.fixture()
def store(tmp_path):
    return TerraStore(tmp_path)


def test_site_crud_and_search(store):
    site_id = store.create_site(
        {"name": "Fern Pit", "kind": "pit", "lon": -98.3, "lat": 30.2, "access": "permission",
         "hazards": ["vertical", "loose_rock"], "tags": "hill country, rigging", "depth_m": 42}
    )
    site = store.get_site(site_id)
    assert site["hazards"] == ["vertical", "loose_rock"]
    assert site["tags"] == ["hill country", "rigging"]
    store.update_site(site_id, {"favorite": True, "access": "sensitive"})
    assert store.get_site(site_id)["favorite"] is True
    assert [s["id"] for s in store.list_sites("fern")] == [site_id]
    assert store.list_sites("nothing-like-this") == []
    with pytest.raises(ValueError):
        store.update_site(site_id, {"access": "open-to-all"})
    with pytest.raises(ValueError):
        store.create_site({"name": "x", "hazards": ["dragons"]})
    with pytest.raises(ValueError):
        store.create_site({"name": "x", "lat": 123})


def test_trip_lifecycle_callout_and_logbook(store):
    site_id = store.create_site({"name": "Wet Cave", "depth_m": 30})
    start = datetime.now(timezone.utc) - timedelta(hours=5)
    trip_id = store.create_trip(
        {"title": "Push the sump", "site_id": site_id, "team": ["Ryan", "Ian"],
         "planned_start": start.isoformat(), "callout_at": (start + timedelta(hours=4)).isoformat(),
         "surface_contact": "Bohdan 555-0100"}
    )
    store.set_trip_state(trip_id, "underground", at=start.isoformat())
    trip = store.get_trip(trip_id)
    assert trip["overdue"] is True and trip["state"] == "underground"
    assert [a["id"] for a in store.active_alerts()] == [trip_id]
    store.set_trip_state(trip_id, "out")
    store.update_trip(trip_id, {"surveyed_m": 85.5, "report": "Sump still going."})
    trip = store.get_trip(trip_id)
    assert trip["overdue"] is False and trip["duration_h"] == pytest.approx(5.0, abs=0.05)
    assert store.active_alerts() == []
    book = store.logbook()
    assert book["trips"] == 1 and book["caves_visited"] == 1
    assert book["surveyed_m"] == 85.5
    assert book["deepest_cave"]["name"] == "Wet Cave"
    with pytest.raises(ValueError):
        store.create_trip({"title": "bad", "planned_start": "2026-10-03T10:00",
                           "callout_at": "2026-10-03T09:00"})


def test_callout_soon_window():
    now = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
    trip = {"state": "underground", "entered_at": "2026-10-03T08:00+00:00",
            "callout_at": "2026-10-03T12:30+00:00"}
    timing = trip_timing(trip, now)
    assert timing["callout_soon"] and not timing["overdue"]
    assert timing["minutes_to_callout"] == 30


def test_media_and_delete_cascade(store):
    site_id = store.create_site({"name": "Photo Cave"})
    item = store.add_media(site_id, "entrance.jpg", b"\xff\xd8fakejpeg", caption="Entrance")
    assert (store.media_dir / item["path"]).exists()
    assert store.list_sites()[0]["cover"] == item["path"]
    store.delete_site(site_id)
    assert not (store.media_dir / item["path"]).exists()
    assert store.list_media(site_id) == []


def test_fuzzing_snaps_to_grid_and_is_stable():
    lon, lat = -98.31234, 30.20567
    a = fuzz_coordinate(lon, lat, 1000)
    b = fuzz_coordinate(lon + 0.0001, lat + 0.0001, 1000)
    assert a == b  # nearby points land in the same cell: cannot be averaged back
    assert abs(a[1] - lat) < 1000 / 111_320.0
    assert fuzz_coordinate(lon, lat, 0) == (lon, lat)


def test_cave_leads_lifecycle(store):
    site_id = store.create_site({"name": "Lead Cave"})
    lead = store.add_cave_lead(site_id, {"station": "23", "description": "Going passage, strong draught",
                                         "needs": "ladder", "priority": 1})
    store.add_cave_lead(site_id, {"description": "Aven, maybe 10 m", "priority": 4})
    with pytest.raises(ValueError):
        store.add_cave_lead(site_id, {"description": ""})
    assert [l["priority"] for l in store.list_cave_leads(site_id)] == [1, 4]
    pushed = store.update_cave_lead(lead["id"], {"status": "pushed", "outcome": "40 m to a sump"})
    assert pushed["status"] == "pushed" and pushed["closed_at"]
    assert [l["status"] for l in store.list_cave_leads(site_id)] == ["open", "pushed"]
    with pytest.raises(ValueError):
        store.update_cave_lead(lead["id"], {"status": "maybe"})
