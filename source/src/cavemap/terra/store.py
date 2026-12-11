"""Terra explorer records: caves (sites), trips, media and surveys.

One SQLite file shared with the lead-review store, so a lead can be promoted to
a cave without crossing databases. Everything stays local and private by
default; sharing is an explicit export with a precision the owner chooses.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

SITE_KINDS = ("cave", "pit", "sink", "spring", "mine", "tunnel", "lead", "other")
ACCESS_LEVELS = ("public", "permission", "permit", "restricted", "sensitive", "closed")
HAZARDS = (
    "vertical",
    "squeeze",
    "water",
    "flooding",
    "bad_air",
    "loose_rock",
    "exposure",
    "wildlife",
    "bats",
    "cold",
    "mud",
    "dive",
)
SURVEY_STATES = ("unsurveyed", "partial", "surveyed")
TRIP_STATES = ("planned", "underground", "out", "cancelled")
MEDIA_KINDS = ("photo", "map", "scan", "document", "survey")

# Coordinate precision options for sharing, in metres. 0 = exact.
SHARE_PRECISIONS = (0, 100, 1000, 10000)
LEAD_STATES = ("open", "pushed", "dead")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'cave',
    lon           REAL,
    lat           REAL,
    elevation_m   REAL,
    access        TEXT NOT NULL DEFAULT 'permission',
    access_notes  TEXT NOT NULL DEFAULT '',
    owner_contact TEXT NOT NULL DEFAULT '',
    region        TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL DEFAULT '',
    entrance_notes TEXT NOT NULL DEFAULT '',
    gear          TEXT NOT NULL DEFAULT '',
    hazards_json  TEXT NOT NULL DEFAULT '[]',
    tags_json     TEXT NOT NULL DEFAULT '[]',
    length_m      REAL,
    depth_m       REAL,
    survey_state  TEXT NOT NULL DEFAULT 'unsurveyed',
    rigging       TEXT NOT NULL DEFAULT '',
    favorite      INTEGER NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT 'manual',
    candidate_id  INTEGER,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trips (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id       INTEGER REFERENCES sites(id) ON DELETE SET NULL,
    title         TEXT NOT NULL,
    objective     TEXT NOT NULL DEFAULT '',
    team_json     TEXT NOT NULL DEFAULT '[]',
    planned_start TEXT,
    callout_at    TEXT,
    surface_contact TEXT NOT NULL DEFAULT '',
    state         TEXT NOT NULL DEFAULT 'planned',
    entered_at    TEXT,
    exited_at     TEXT,
    report        TEXT NOT NULL DEFAULT '',
    surveyed_m    REAL,
    discoveries   TEXT NOT NULL DEFAULT '',
    gear_json     TEXT NOT NULL DEFAULT '[]',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id       INTEGER REFERENCES sites(id) ON DELETE CASCADE,
    trip_id       INTEGER REFERENCES trips(id) ON DELETE SET NULL,
    kind          TEXT NOT NULL DEFAULT 'photo',
    path          TEXT NOT NULL,
    original_name TEXT NOT NULL DEFAULT '',
    caption       TEXT NOT NULL DEFAULT '',
    bytes         INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS surveys (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id       INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    format        TEXT NOT NULL,
    source_path   TEXT NOT NULL,
    anchor_station TEXT,
    result_json   TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id       INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    filename      TEXT NOT NULL,
    bytes         INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'queued',
    message       TEXT NOT NULL DEFAULT '',
    out_dir       TEXT,
    summary_json  TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    finished_at   TEXT
);
CREATE TABLE IF NOT EXISTS cave_leads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id       INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    station       TEXT NOT NULL DEFAULT '',
    description   TEXT NOT NULL,
    needs         TEXT NOT NULL DEFAULT '',
    priority      INTEGER NOT NULL DEFAULT 3,
    status        TEXT NOT NULL DEFAULT 'open',
    outcome       TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    closed_at     TEXT
);
CREATE INDEX IF NOT EXISTS trips_site ON trips(site_id);
CREATE INDEX IF NOT EXISTS media_site ON media(site_id);
CREATE INDEX IF NOT EXISTS surveys_site ON surveys(site_id);
"""

SITE_FIELDS = (
    "name",
    "kind",
    "lon",
    "lat",
    "elevation_m",
    "access",
    "access_notes",
    "owner_contact",
    "region",
    "description",
    "entrance_notes",
    "gear",
    "length_m",
    "depth_m",
    "survey_state",
    "rigging",
    "favorite",
    "source",
    "candidate_id",
)
TRIP_FIELDS = (
    "site_id",
    "title",
    "objective",
    "planned_start",
    "callout_at",
    "surface_contact",
    "report",
    "surveyed_m",
    "discoveries",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_time(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO time; naive values are taken as UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return cleaned[:60] or "file"


def _clean_list(values, allowed: Optional[Iterable[str]] = None) -> List[str]:
    if values is None:
        return []
    if isinstance(values, str):
        values = [v.strip() for v in values.split(",")]
    out: List[str] = []
    allowed_set = set(allowed) if allowed is not None else None
    for value in values:
        text = str(value).strip()
        if not text or text in out:
            continue
        if allowed_set is not None and text not in allowed_set:
            raise ValueError(f"unknown value {text!r}; expected one of {sorted(allowed_set)}")
        out.append(text[:80])
    return out


class TerraStore:
    """Caves, trips, media and surveys for one explorer (or one team machine)."""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.media_dir = self.root / "media"
        self.media_dir.mkdir(exist_ok=True)
        self.survey_dir = self.root / "surveys"
        self.survey_dir.mkdir(exist_ok=True)
        self.db_path = self.root / "leads.db"
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # --- sites ------------------------------------------------------------

    def _validate_site(self, data: Dict) -> Dict:
        out: Dict = {}
        for key in SITE_FIELDS:
            if key not in data:
                continue
            value = data[key]
            if key in ("lon", "lat", "elevation_m", "length_m", "depth_m"):
                value = None if value in (None, "") else float(value)
            elif key in ("favorite",):
                value = 1 if value else 0
            elif key == "candidate_id":
                value = None if value in (None, "") else int(value)
            else:
                value = "" if value is None else str(value).strip()
            out[key] = value
        if "kind" in out and out["kind"] not in SITE_KINDS:
            raise ValueError(f"kind must be one of {SITE_KINDS}")
        if "access" in out and out["access"] not in ACCESS_LEVELS:
            raise ValueError(f"access must be one of {ACCESS_LEVELS}")
        if "survey_state" in out and out["survey_state"] not in SURVEY_STATES:
            raise ValueError(f"survey_state must be one of {SURVEY_STATES}")
        if out.get("lat") is not None and not -90 <= out["lat"] <= 90:
            raise ValueError("latitude must be between -90 and 90")
        if out.get("lon") is not None and not -180 <= out["lon"] <= 180:
            raise ValueError("longitude must be between -180 and 180")
        if "name" in out and not out["name"]:
            raise ValueError("a cave needs a name")
        if "hazards" in data:
            out["hazards_json"] = json.dumps(_clean_list(data["hazards"], HAZARDS))
        if "tags" in data:
            out["tags_json"] = json.dumps(_clean_list(data["tags"]))
        return out

    def create_site(self, data: Dict) -> int:
        fields = self._validate_site({"name": data.get("name") or "Unnamed cave", **data})
        stamp = now_iso()
        fields.setdefault("hazards_json", "[]")
        fields.setdefault("tags_json", "[]")
        fields["created_at"] = stamp
        fields["updated_at"] = stamp
        cols = ",".join(fields)
        marks = ",".join("?" for _ in fields)
        with self._connect() as conn:
            cursor = conn.execute(f"INSERT INTO sites ({cols}) VALUES ({marks})", list(fields.values()))
            return int(cursor.lastrowid)

    def update_site(self, site_id: int, data: Dict) -> Optional[Dict]:
        fields = self._validate_site(data)
        if fields:
            fields["updated_at"] = now_iso()
            sets = ",".join(f"{k}=?" for k in fields)
            with self._connect() as conn:
                conn.execute(f"UPDATE sites SET {sets} WHERE id=?", [*fields.values(), site_id])
        return self.get_site(site_id)

    def delete_site(self, site_id: int) -> None:
        media = self.list_media(site_id)
        surveys = self.list_surveys(site_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM sites WHERE id=?", (site_id,))
        for item in media:
            (self.media_dir / item["path"]).unlink(missing_ok=True)
        for item in surveys:
            Path(item["source_path"]).unlink(missing_ok=True)

    @staticmethod
    def _site_row(row: sqlite3.Row) -> Dict:
        data = dict(row)
        data["hazards"] = json.loads(data.pop("hazards_json") or "[]")
        data["tags"] = json.loads(data.pop("tags_json") or "[]")
        data["favorite"] = bool(data.get("favorite"))
        return data

    def get_site(self, site_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
        return self._site_row(row) if row else None

    def list_sites(self, query: str = "", kind: str = "", access: str = "") -> List[Dict]:
        sql = (
            "SELECT s.*,"
            " (SELECT COUNT(*) FROM trips t WHERE t.site_id=s.id AND t.state='out') AS trip_count,"
            " (SELECT MAX(COALESCE(t.exited_at, t.planned_start)) FROM trips t"
            "   WHERE t.site_id=s.id AND t.state='out') AS last_visit,"
            " (SELECT COUNT(*) FROM media m WHERE m.site_id=s.id) AS media_count,"
            " (SELECT COUNT(*) FROM surveys v WHERE v.site_id=s.id) AS survey_count,"
            " (SELECT m.path FROM media m WHERE m.site_id=s.id AND m.kind='photo'"
            "   ORDER BY m.id DESC LIMIT 1) AS cover"
            " FROM sites s WHERE 1=1"
        )
        args: List = []
        if query:
            sql += " AND (s.name LIKE ? OR s.region LIKE ? OR s.description LIKE ? OR s.tags_json LIKE ?)"
            like = f"%{query}%"
            args += [like, like, like, like]
        if kind:
            sql += " AND s.kind=?"
            args.append(kind)
        if access:
            sql += " AND s.access=?"
            args.append(access)
        sql += " ORDER BY s.favorite DESC, s.updated_at DESC"
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._site_row(r) for r in rows]

    # --- media ------------------------------------------------------------

    def add_media(
        self,
        site_id: Optional[int],
        filename: str,
        blob: bytes,
        kind: str = "photo",
        caption: str = "",
        trip_id: Optional[int] = None,
    ) -> Dict:
        if kind not in MEDIA_KINDS:
            raise ValueError(f"media kind must be one of {MEDIA_KINDS}")
        if not blob:
            raise ValueError("empty upload")
        safe = _safe_name(filename)
        suffix = Path(safe).suffix.lower() or ".bin"
        name = f"s{site_id or 0}-{int(time.time() * 1000)}{suffix}"
        (self.media_dir / name).write_bytes(blob)
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO media (site_id, trip_id, kind, path, original_name, caption, bytes,"
                " created_at) VALUES (?,?,?,?,?,?,?,?)",
                (site_id, trip_id, kind, name, filename[:200], caption[:500], len(blob), now_iso()),
            )
            media_id = int(cursor.lastrowid)
        return self.get_media(media_id)

    def get_media(self, media_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM media WHERE id=?", (media_id,)).fetchone()
        return dict(row) if row else None

    def list_media(self, site_id: int) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM media WHERE site_id=? ORDER BY id DESC", (site_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_media(self, media_id: int) -> None:
        item = self.get_media(media_id)
        if not item:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM media WHERE id=?", (media_id,))
        (self.media_dir / item["path"]).unlink(missing_ok=True)

    # --- trips ------------------------------------------------------------

    def _validate_trip(self, data: Dict) -> Dict:
        out: Dict = {}
        for key in TRIP_FIELDS:
            if key not in data:
                continue
            value = data[key]
            if key == "site_id":
                value = None if value in (None, "") else int(value)
            elif key == "surveyed_m":
                value = None if value in (None, "") else float(value)
            elif key in ("planned_start", "callout_at"):
                if value in (None, ""):
                    value = None
                else:
                    parsed = parse_time(value)
                    if parsed is None:
                        raise ValueError(f"{key} is not a valid date/time")
                    value = parsed.isoformat(timespec="minutes")
            else:
                value = "" if value is None else str(value).strip()
            out[key] = value
        if "title" in out and not out["title"]:
            raise ValueError("a trip needs a title")
        if "team" in data:
            out["team_json"] = json.dumps(_clean_list(data["team"]))
        if "gear" in data:
            out["gear_json"] = json.dumps(_clean_list(data["gear"]))
        start = parse_time(out.get("planned_start"))
        callout = parse_time(out.get("callout_at"))
        if start and callout and callout <= start:
            raise ValueError("call-out time must be after the planned start")
        return out

    def create_trip(self, data: Dict) -> int:
        fields = self._validate_trip({"title": data.get("title") or "Trip", **data})
        stamp = now_iso()
        fields.setdefault("team_json", "[]")
        fields.setdefault("gear_json", "[]")
        fields["created_at"] = stamp
        fields["updated_at"] = stamp
        cols = ",".join(fields)
        marks = ",".join("?" for _ in fields)
        with self._connect() as conn:
            cursor = conn.execute(f"INSERT INTO trips ({cols}) VALUES ({marks})", list(fields.values()))
            return int(cursor.lastrowid)

    def update_trip(self, trip_id: int, data: Dict) -> Optional[Dict]:
        fields = self._validate_trip(data)
        if fields:
            fields["updated_at"] = now_iso()
            sets = ",".join(f"{k}=?" for k in fields)
            with self._connect() as conn:
                conn.execute(f"UPDATE trips SET {sets} WHERE id=?", [*fields.values(), trip_id])
        return self.get_trip(trip_id)

    def set_trip_state(self, trip_id: int, state: str, at: Optional[str] = None) -> Optional[Dict]:
        """Move a trip through planned -> underground -> out (or cancelled)."""
        if state not in TRIP_STATES:
            raise ValueError(f"state must be one of {TRIP_STATES}")
        trip = self.get_trip(trip_id)
        if trip is None:
            return None
        stamp = (parse_time(at) or datetime.now(timezone.utc)).isoformat(timespec="minutes")
        fields = {"state": state, "updated_at": now_iso()}
        if state == "underground":
            fields["entered_at"] = stamp
            fields["exited_at"] = None
        elif state == "out":
            fields["exited_at"] = stamp
            if not trip.get("entered_at"):
                fields["entered_at"] = trip.get("planned_start") or stamp
        sets = ",".join(f"{k}=?" for k in fields)
        with self._connect() as conn:
            conn.execute(f"UPDATE trips SET {sets} WHERE id=?", [*fields.values(), trip_id])
        return self.get_trip(trip_id)

    def delete_trip(self, trip_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM trips WHERE id=?", (trip_id,))

    @staticmethod
    def _trip_row(row: sqlite3.Row, now: Optional[datetime] = None) -> Dict:
        data = dict(row)
        data["team"] = json.loads(data.pop("team_json") or "[]")
        data["gear"] = json.loads(data.pop("gear_json") or "[]")
        data.update(trip_timing(data, now))
        return data

    def get_trip(self, trip_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT t.*, s.name AS site_name, s.lon AS site_lon, s.lat AS site_lat"
                " FROM trips t LEFT JOIN sites s ON s.id=t.site_id WHERE t.id=?",
                (trip_id,),
            ).fetchone()
        return self._trip_row(row) if row else None

    def list_trips(self, site_id: Optional[int] = None, state: str = "") -> List[Dict]:
        sql = (
            "SELECT t.*, s.name AS site_name, s.lon AS site_lon, s.lat AS site_lat"
            " FROM trips t LEFT JOIN sites s ON s.id=t.site_id WHERE 1=1"
        )
        args: List = []
        if site_id is not None:
            sql += " AND t.site_id=?"
            args.append(site_id)
        if state:
            sql += " AND t.state=?"
            args.append(state)
        sql += (
            " ORDER BY CASE t.state WHEN 'underground' THEN 0 WHEN 'planned' THEN 1 ELSE 2 END,"
            " COALESCE(t.exited_at, t.planned_start, t.created_at) DESC"
        )
        now = datetime.now(timezone.utc)
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [self._trip_row(r, now) for r in rows]

    def active_alerts(self, now: Optional[datetime] = None) -> List[Dict]:
        """Trips that are underground past (or close to) their call-out time."""
        alerts = []
        for trip in self.list_trips(state="underground"):
            timing = trip_timing(trip, now)
            if timing["overdue"] or timing["callout_soon"]:
                alerts.append({**trip, **timing})
        return alerts

    # --- surveys ----------------------------------------------------------

    def add_survey(
        self,
        site_id: int,
        name: str,
        fmt: str,
        source_bytes: bytes,
        result: Dict,
        anchor_station: Optional[str] = None,
    ) -> Dict:
        safe = _safe_name(name)
        path = self.survey_dir / f"site{site_id}-{int(time.time() * 1000)}-{safe}"
        path.write_bytes(source_bytes)
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO surveys (site_id, name, format, source_path, anchor_station,"
                " result_json, created_at) VALUES (?,?,?,?,?,?,?)",
                (site_id, name[:200], fmt, str(path), anchor_station, json.dumps(result), now_iso()),
            )
            survey_id = int(cursor.lastrowid)
        return self.get_survey(survey_id)

    def get_survey(self, survey_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM surveys WHERE id=?", (survey_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["result"] = json.loads(data.pop("result_json"))
        return data

    def list_surveys(self, site_id: int) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM surveys WHERE site_id=? ORDER BY id DESC", (site_id,)
            ).fetchall()
        return [self.get_survey(int(r["id"])) for r in rows]

    def delete_survey(self, survey_id: int) -> None:
        item = self.get_survey(survey_id)
        if not item:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM surveys WHERE id=?", (survey_id,))
        Path(item["source_path"]).unlink(missing_ok=True)

    # --- leads inside a cave (unexplored passage) --------------------------

    def add_cave_lead(self, site_id: int, data: Dict) -> Dict:
        description = str(data.get("description") or "").strip()
        if not description:
            raise ValueError("describe the lead (what you saw and where)")
        priority = int(data.get("priority") or 3)
        if not 1 <= priority <= 5:
            raise ValueError("priority must be 1-5")
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO cave_leads (site_id, station, description, needs, priority, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (site_id, str(data.get("station") or "").strip()[:60], description[:1000],
                 str(data.get("needs") or "").strip()[:300], priority, now_iso()),
            )
            lead_id = int(cursor.lastrowid)
        return self.get_cave_lead(lead_id)

    def get_cave_lead(self, lead_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cave_leads WHERE id=?", (lead_id,)).fetchone()
        return dict(row) if row else None

    def update_cave_lead(self, lead_id: int, data: Dict) -> Optional[Dict]:
        fields: Dict = {}
        for key in ("station", "description", "needs", "outcome"):
            if key in data:
                fields[key] = str(data[key] or "").strip()
        if "priority" in data:
            fields["priority"] = int(data["priority"])
            if not 1 <= fields["priority"] <= 5:
                raise ValueError("priority must be 1-5")
        if "status" in data:
            if data["status"] not in LEAD_STATES:
                raise ValueError(f"status must be one of {LEAD_STATES}")
            fields["status"] = data["status"]
            fields["closed_at"] = None if data["status"] == "open" else now_iso()
        if fields:
            sets = ",".join(f"{k}=?" for k in fields)
            with self._connect() as conn:
                conn.execute(f"UPDATE cave_leads SET {sets} WHERE id=?", [*fields.values(), lead_id])
        return self.get_cave_lead(lead_id)

    def delete_cave_lead(self, lead_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM cave_leads WHERE id=?", (lead_id,))

    def list_cave_leads(self, site_id: int) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cave_leads WHERE site_id=? ORDER BY"
                " CASE status WHEN 'open' THEN 0 WHEN 'pushed' THEN 1 ELSE 2 END, priority, id",
                (site_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # --- scans ------------------------------------------------------------

    def create_scan_job(self, site_id: int, filename: str, size: int) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO scan_jobs (site_id, filename, bytes, created_at) VALUES (?,?,?,?)",
                (site_id, filename[:200], size, now_iso()),
            )
            return int(cursor.lastrowid)

    def update_scan_job(self, job_id: int, **fields) -> None:
        if "summary" in fields:
            fields["summary_json"] = json.dumps(fields.pop("summary"))
        if not fields:
            return
        sets = ",".join(f"{k}=?" for k in fields)
        with self._connect() as conn:
            conn.execute(f"UPDATE scan_jobs SET {sets} WHERE id=?", [*fields.values(), job_id])

    def get_scan_job(self, job_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM scan_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["summary"] = json.loads(data.pop("summary_json") or "{}")
        return data

    def list_scan_jobs(self, site_id: Optional[int] = None, status: str = "") -> List[Dict]:
        sql = "SELECT id FROM scan_jobs WHERE 1=1"
        args: List = []
        if site_id is not None:
            sql += " AND site_id=?"
            args.append(site_id)
        if status:
            sql += " AND status=?"
            args.append(status)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC", args).fetchall()
        return [self.get_scan_job(int(r["id"])) for r in rows]

    def delete_scan_job(self, job_id: int) -> Optional[Dict]:
        job = self.get_scan_job(job_id)
        with self._connect() as conn:
            conn.execute("DELETE FROM scan_jobs WHERE id=?", (job_id,))
        return job

    # --- logbook ----------------------------------------------------------

    def logbook(self) -> Dict:
        """Personal totals across finished trips."""
        trips = self.list_trips(state="out")
        hours = 0.0
        surveyed = 0.0
        sites = set()
        by_year: Dict[str, Dict[str, float]] = {}
        longest = None
        for trip in trips:
            duration = trip.get("duration_h") or 0.0
            hours += duration
            surveyed += float(trip.get("surveyed_m") or 0.0)
            if trip.get("site_id"):
                sites.add(trip["site_id"])
            year = (trip.get("exited_at") or trip.get("planned_start") or "")[:4] or "unknown"
            bucket = by_year.setdefault(year, {"trips": 0, "hours": 0.0, "surveyed_m": 0.0})
            bucket["trips"] += 1
            bucket["hours"] = round(bucket["hours"] + duration, 1)
            bucket["surveyed_m"] = round(bucket["surveyed_m"] + float(trip.get("surveyed_m") or 0), 1)
            if longest is None or duration > (longest.get("duration_h") or 0):
                longest = trip
        all_sites = self.list_sites()
        deepest = max(
            (s for s in all_sites if s.get("depth_m") and s["id"] in sites),
            key=lambda s: s["depth_m"],
            default=None,
        )
        return {
            "trips": len(trips),
            "hours_underground": round(hours, 1),
            "surveyed_m": round(surveyed, 1),
            "caves_visited": len(sites),
            "caves_recorded": len(all_sites),
            "by_year": dict(sorted(by_year.items(), reverse=True)),
            "longest_trip": None
            if longest is None
            else {"id": longest["id"], "title": longest["title"], "hours": longest.get("duration_h")},
            "deepest_cave": None
            if deepest is None
            else {"id": deepest["id"], "name": deepest["name"], "depth_m": deepest["depth_m"]},
            "recent": trips[:8],
        }


def trip_timing(trip: Dict, now: Optional[datetime] = None) -> Dict:
    """Duration, call-out countdown and overdue state for a trip."""
    now = now or datetime.now(timezone.utc)
    entered = parse_time(trip.get("entered_at"))
    exited = parse_time(trip.get("exited_at"))
    callout = parse_time(trip.get("callout_at"))
    duration_h = None
    if entered and exited:
        duration_h = round(max(0.0, (exited - entered).total_seconds() / 3600.0), 2)
    elif entered and trip.get("state") == "underground":
        duration_h = round(max(0.0, (now - entered).total_seconds() / 3600.0), 2)
    minutes_to_callout = None
    overdue = False
    callout_soon = False
    if callout and trip.get("state") in ("planned", "underground"):
        minutes_to_callout = int((callout - now).total_seconds() // 60)
        if trip.get("state") == "underground":
            overdue = minutes_to_callout < 0
            callout_soon = 0 <= minutes_to_callout <= 60
    return {
        "duration_h": duration_h,
        "minutes_to_callout": minutes_to_callout,
        "overdue": overdue,
        "callout_soon": callout_soon,
    }


def fuzz_coordinate(lon: float, lat: float, precision_m: float, salt: str = "") -> tuple:
    """Snap a coordinate to a grid of `precision_m` so shared copies hide the entrance.

    Snapping (rather than random jitter) means repeated exports cannot be
    averaged back to the true point.
    """
    if not precision_m:
        return lon, lat
    import math

    lat_step = precision_m / 111_320.0
    snapped_lat = (math.floor(lat / lat_step) + 0.5) * lat_step
    # Longitude cell width from the snapped latitude, so every point in a cell
    # shares one grid and lands on the same output.
    lon_step = precision_m / (111_320.0 * max(0.05, math.cos(math.radians(snapped_lat))))
    snapped_lon = (math.floor(lon / lon_step) + 0.5) * lon_step
    return round(snapped_lon, 6), round(snapped_lat, 6)


def default_callout(start: datetime, hours: float = 8.0) -> datetime:
    return start + timedelta(hours=hours)
