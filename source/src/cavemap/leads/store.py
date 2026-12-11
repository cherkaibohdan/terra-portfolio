"""SQLite persistence for lead review.

One file holds projects, candidates and review decisions. A connection is opened
per operation so the threaded HTTP server can use the store without a shared
cursor. Boundaries and candidate coordinates are private property data, so the
default location is under `data/private/`, which git ignores.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from .depressions import Candidate

STATUSES = ("unreviewed", "accepted", "rejected")

# What was actually on the ground. Kept apart from the algorithm score and the
# human priority so the three can be compared later (handoff section 6).
FIELD_RESULTS = (
    "cave",               # open cave or enterable entrance
    "blocked_sink",       # real sink, plugged or diggable: still a lead
    "sink_no_cave",       # natural sink, no passage
    "water",              # pond, stock tank, flooded hollow
    "human_made",         # quarry, borrow pit, ditch, foundation
    "nothing",            # nothing notable on the ground
    "not_accessible",     # could not reach or no permission
)

# Where an imported pin came from in the user's own records (e.g. Gaia colour).
KNOWN_KINDS = ("confirmed_cave", "possible_cave", "other")

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    is_demo       INTEGER NOT NULL DEFAULT 0,
    boundary_json TEXT NOT NULL,
    dem_path      TEXT,
    dem_cell_m    REAL,
    dem_source    TEXT,
    dem_fetched_at TEXT,
    params_json   TEXT,
    notes         TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS candidates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id    INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    local_id      INTEGER NOT NULL,
    lon           REAL NOT NULL,
    lat           REAL NOT NULL,
    depth_m       REAL,
    mean_depth_m  REAL,
    area_m2       REAL,
    width_m       REAL,
    compactness   REAL,
    depth_ratio   REAL,
    score         REAL,
    score_parts   TEXT,
    rim_elev_m    REAL,
    floor_elev_m  REAL,
    origin        TEXT NOT NULL DEFAULT 'detector',
    status        TEXT NOT NULL DEFAULT 'unreviewed',
    priority      INTEGER,
    notes         TEXT NOT NULL DEFAULT '',
    image_path    TEXT,
    reviewed_at   TEXT
);
CREATE INDEX IF NOT EXISTS candidates_project ON candidates(project_id);
"""

# Columns added after the first prototype. Existing databases are upgraded in
# place on open, so Ryan's earlier reviews are never lost to a schema change.
CANDIDATE_COLUMNS = (
    ("flat_floor_m2", "REAL"),
    ("likely_water", "INTEGER NOT NULL DEFAULT 0"),
    ("field_result", "TEXT"),
    ("field_checked_at", "TEXT"),
    ("field_notes", "TEXT NOT NULL DEFAULT ''"),
    ("known_kind", "TEXT"),
    ("source_name", "TEXT"),
    ("source_rating", "TEXT"),
    ("source_rating_value", "REAL"),
    ("source_color", "TEXT"),
    ("site_id", "INTEGER"),
    ("road_m", "REAL"),
    ("road_kind", "TEXT"),
    ("water_mapped", "INTEGER"),
    ("manual_rank", "INTEGER"),
    ("outline_json", "TEXT"),
    ("sinkhole_score", "REAL"),
    ("sinkhole_model", "TEXT"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return cleaned[:60] or "file"


class LeadStore:
    """Projects, candidates and review state."""

    def __init__(self, root: Path | str = Path("data/private/lead-review")):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.uploads = self.root / "uploads"
        self.uploads.mkdir(exist_ok=True)
        self.dem_dir = self.root / "dem"
        self.dem_dir.mkdir(exist_ok=True)
        self.db_path = self.root / "leads.db"
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            existing = {row[1] for row in conn.execute("PRAGMA table_info(candidates)")}
            for name, decl in CANDIDATE_COLUMNS:
                if name not in existing:
                    conn.execute(f"ALTER TABLE candidates ADD COLUMN {name} {decl}")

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

    # --- projects ---------------------------------------------------------

    def create_project(
        self,
        name: str,
        boundary: Sequence[Sequence[float]],
        *,
        is_demo: bool = False,
        dem_path: Optional[str] = None,
        dem_cell_m: Optional[float] = None,
        dem_source: Optional[str] = None,
        dem_fetched_at: Optional[str] = None,
        params: Optional[Dict] = None,
        notes: str = "",
    ) -> int:
        with self._connect() as conn:
            cursor = conn.execute(
                "INSERT INTO projects (name, created_at, is_demo, boundary_json, dem_path,"
                " dem_cell_m, dem_source, dem_fetched_at, params_json, notes)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    name.strip() or "Untitled property",
                    _now(),
                    1 if is_demo else 0,
                    json.dumps([[float(x), float(y)] for x, y in boundary]),
                    dem_path,
                    dem_cell_m,
                    dem_source,
                    dem_fetched_at,
                    json.dumps(params or {}),
                    notes,
                ),
            )
            return int(cursor.lastrowid)

    def update_project_dem(
        self,
        project_id: int,
        dem_path: str,
        dem_cell_m: float,
        dem_source: str,
        dem_fetched_at: str,
        params: Optional[Dict] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET dem_path=?, dem_cell_m=?, dem_source=?, dem_fetched_at=?,"
                " params_json=COALESCE(?, params_json) WHERE id=?",
                (
                    dem_path,
                    dem_cell_m,
                    dem_source,
                    dem_fetched_at,
                    json.dumps(params) if params is not None else None,
                    project_id,
                ),
            )

    def list_projects(self) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT p.*,"
                " (SELECT COUNT(*) FROM candidates c WHERE c.project_id=p.id) AS total,"
                " (SELECT COUNT(*) FROM candidates c WHERE c.project_id=p.id AND c.status='accepted') AS accepted,"
                " (SELECT COUNT(*) FROM candidates c WHERE c.project_id=p.id AND c.status='rejected') AS rejected"
                " FROM projects p ORDER BY p.id DESC"
            ).fetchall()
        return [self._project_row(r) for r in rows]

    def get_project(self, project_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        return self._project_row(row) if row else None

    def rename_project(self, project_id: int, name: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE projects SET name=? WHERE id=?", (name.strip(), project_id))

    def delete_project(self, project_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM candidates WHERE project_id=?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id=?", (project_id,))

    @staticmethod
    def _project_row(row: sqlite3.Row) -> Dict:
        data = dict(row)
        data["boundary"] = json.loads(data.pop("boundary_json") or "[]")
        data["params"] = json.loads(data.pop("params_json") or "{}")
        data["is_demo"] = bool(data.get("is_demo"))
        return data

    # --- candidates -------------------------------------------------------

    def replace_candidates(self, project_id: int, candidates: Iterable[Candidate]) -> int:
        """Swap in a fresh detector run, keeping reviews of unchanged pins.

        A re-run on the same DEM should not silently erase Ryan's decisions, so a
        review is carried over when a new candidate lands within half a metre of
        a previously reviewed one.
        """
        previous = [c for c in self.list_candidates(project_id) if c["origin"] == "detector"]
        with self._connect() as conn:
            # Imported pins (Ryan's own Gaia records) are not detector output and
            # must survive a re-run; only the detector's previous pins are replaced.
            conn.execute(
                "DELETE FROM candidates WHERE project_id=? AND origin='detector'", (project_id,)
            )
            inserted = 0
            for candidate in candidates:
                carried = _nearest_reviewed(previous, candidate.lon, candidate.lat)
                conn.execute(
                    "INSERT INTO candidates (project_id, local_id, lon, lat, depth_m, mean_depth_m,"
                    " area_m2, width_m, compactness, depth_ratio, score, score_parts, rim_elev_m,"
                    " floor_elev_m, origin, status, priority, notes, image_path, reviewed_at,"
                    " flat_floor_m2, likely_water, field_result, field_checked_at, field_notes,"
                    " site_id, outline_json)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        project_id,
                        candidate.local_id,
                        candidate.lon,
                        candidate.lat,
                        candidate.depth_m,
                        candidate.mean_depth_m,
                        candidate.area_m2,
                        candidate.width_m,
                        candidate.compactness,
                        candidate.depth_ratio,
                        candidate.score,
                        json.dumps(candidate.score_parts),
                        candidate.rim_elev_m,
                        candidate.floor_elev_m,
                        "detector",
                        carried["status"] if carried else "unreviewed",
                        carried["priority"] if carried else None,
                        carried["notes"] if carried else "",
                        carried["image_path"] if carried else None,
                        carried["reviewed_at"] if carried else None,
                        getattr(candidate, "flat_floor_m2", None),
                        1 if getattr(candidate, "likely_water", False) else 0,
                        carried.get("field_result") if carried else None,
                        carried.get("field_checked_at") if carried else None,
                        (carried.get("field_notes") or "") if carried else "",
                        carried.get("site_id") if carried else None,
                        json.dumps(getattr(candidate, "outline", []) or []),
                    ),
                )
                inserted += 1
        return inserted

    def add_points(
        self,
        project_id: int,
        points: Sequence[Dict],
        origin: str = "import",
    ) -> int:
        """Append imported waypoints (for example Ryan's existing Gaia pins)."""
        with self._connect() as conn:
            start = conn.execute(
                "SELECT COALESCE(MAX(local_id), 0) FROM candidates WHERE project_id=?",
                (project_id,),
            ).fetchone()[0]
            for offset, point in enumerate(points, start=1):
                conn.execute(
                    "INSERT INTO candidates (project_id, local_id, lon, lat, score, origin,"
                    " status, priority, notes, depth_m, area_m2, known_kind, source_name,"
                    " source_rating, source_rating_value, source_color)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        project_id,
                        int(start) + offset,
                        float(point["lon"]),
                        float(point["lat"]),
                        point.get("score"),
                        origin,
                        point.get("status", "unreviewed"),
                        point.get("priority"),
                        point.get("notes", "") or "",
                        point.get("depth_m"),
                        point.get("area_m2"),
                        point.get("known_kind"),
                        point.get("name"),
                        point.get("rating"),
                        point.get("rating_value"),
                        point.get("color"),
                    ),
                )
        return len(points)

    def list_candidates(
        self,
        project_id: int,
        status: Optional[str] = None,
        sort: str = "score",
    ) -> List[Dict]:
        order = {
            "score": "score DESC NULLS LAST, depth_m DESC",
            "priority": "CASE WHEN manual_rank IS NULL THEN 1 ELSE 0 END, manual_rank ASC,"
                        " CASE WHEN priority IS NULL THEN 9 ELSE priority END ASC, score DESC",
            "depth": "depth_m DESC NULLS LAST",
            "unreviewed": "CASE status WHEN 'unreviewed' THEN 0 WHEN 'accepted' THEN 1 ELSE 2 END, score DESC",
            "id": "local_id ASC",
        }.get(sort, "score DESC")
        query = "SELECT * FROM candidates WHERE project_id=?"
        args: List = [project_id]
        if status:
            query += " AND status=?"
            args.append(status)
        query += f" ORDER BY {order}"
        with self._connect() as conn:
            rows = conn.execute(query, args).fetchall()
        return [self._candidate_row(r) for r in rows]

    def get_candidate(self, candidate_id: int) -> Optional[Dict]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM candidates WHERE id=?", (candidate_id,)).fetchone()
        return self._candidate_row(row) if row else None

    @staticmethod
    def _candidate_row(row: sqlite3.Row) -> Dict:
        data = dict(row)
        try:
            data["score_parts"] = json.loads(data.get("score_parts") or "{}")
        except json.JSONDecodeError:
            data["score_parts"] = {}
        if "likely_water" in data:
            data["likely_water"] = bool(data["likely_water"])
        if "outline_json" in data:
            try:
                data["outline"] = json.loads(data.pop("outline_json") or "[]")
            except json.JSONDecodeError:
                data["outline"] = []
        if data.get("water_mapped") is not None:
            data["water_mapped"] = bool(data["water_mapped"])
        return data

    def review_candidate(
        self,
        candidate_id: int,
        *,
        status: Optional[str] = None,
        priority: Optional[int] = None,
        notes: Optional[str] = None,
        image_path: Optional[str] = None,
        clear_priority: bool = False,
    ) -> Optional[Dict]:
        """Record a human decision. Setting a priority implies acceptance."""
        if status is not None and status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {status!r}")
        if priority is not None and not 1 <= int(priority) <= 5:
            raise ValueError("priority must be 1-5")
        fields: List[str] = []
        args: List = []
        if priority is not None:
            fields.append("priority=?")
            args.append(int(priority))
            if status is None:
                status = "accepted"
        elif clear_priority:
            fields.append("priority=NULL")
        if status is not None:
            fields.append("status=?")
            args.append(status)
            if status == "rejected":
                fields.append("priority=NULL")
        if notes is not None:
            fields.append("notes=?")
            args.append(notes)
        if image_path is not None:
            fields.append("image_path=?")
            args.append(image_path)
        if not fields:
            return self.get_candidate(candidate_id)
        fields.append("reviewed_at=?")
        args.append(_now())
        args.append(candidate_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE candidates SET {', '.join(fields)} WHERE id=?", args)
        return self.get_candidate(candidate_id)

    def record_field_result(
        self,
        candidate_id: int,
        result: Optional[str],
        notes: Optional[str] = None,
        checked_at: Optional[str] = None,
    ) -> Optional[Dict]:
        """Record what was found on the ground, separately from the review."""
        if result is not None and result not in FIELD_RESULTS:
            raise ValueError(f"field result must be one of {FIELD_RESULTS}, got {result!r}")
        fields = ["field_result=?", "field_checked_at=?"]
        args: List = [result, (checked_at or _now()) if result else None]
        if notes is not None:
            fields.append("field_notes=?")
            args.append(notes)
        args.append(candidate_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE candidates SET {', '.join(fields)} WHERE id=?", args)
        return self.get_candidate(candidate_id)

    def bulk_reject(self, project_id: int, candidate_ids: Sequence[int], note: str = "") -> int:
        """Reject several unreviewed detector pins at once (e.g. obvious ponds)."""
        if not candidate_ids:
            return 0
        marks = ",".join("?" for _ in candidate_ids)
        with self._connect() as conn:
            cursor = conn.execute(
                f"UPDATE candidates SET status='rejected', priority=NULL, reviewed_at=?,"
                f" notes=CASE WHEN notes='' THEN ? ELSE notes END"
                f" WHERE project_id=? AND status='unreviewed' AND id IN ({marks})",
                [_now(), note, project_id, *[int(i) for i in candidate_ids]],
            )
            return int(cursor.rowcount)

    def set_context(self, rows: Sequence[Dict]) -> None:
        """Store road distance / mapped-water hints: rows of {id, road_m, road_kind, water_mapped}."""
        with self._connect() as conn:
            conn.executemany(
                "UPDATE candidates SET road_m=?, road_kind=?, water_mapped=? WHERE id=?",
                [
                    (
                        r.get("road_m"),
                        r.get("road_kind"),
                        None if r.get("water_mapped") is None else (1 if r["water_mapped"] else 0),
                        int(r["id"]),
                    )
                    for r in rows
                ],
            )

    def set_sinkhole_scores(self, scores: Dict[int, float], model_name: Optional[str] = None) -> None:
        """Store the trained sinkhole ranking (cavemap.leads.ranking), keyed by candidate id.

        ``model_name`` records which model produced the scores, so a refitted model re-scores old projects.
        """
        with self._connect() as conn:
            conn.executemany("UPDATE candidates SET sinkhole_score=?, sinkhole_model=? WHERE id=?",
                             [(v, model_name, int(k)) for k, v in scores.items()])

    def stretch_detector_latitudes(self, project_id: int, centre: float, stretch: float) -> int:
        """Move detector pins with their corrected DEM (see dem.fix_legacy_extent)."""
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE candidates SET lat = ? + (lat - ?) * ? WHERE project_id=? AND origin='detector'",
                (centre, centre, stretch, project_id),
            )
            return int(cursor.rowcount)

    def review_stats(self, project_id: int, idle_gap_s: float = 300.0) -> Dict:
        """Evidence for the business question: how long does review take, and what was found?

        Active review time is the sum of gaps between consecutive review actions
        shorter than `idle_gap_s` (a coffee break is not review time). It is
        approximate: `reviewed_at` is the last time a pin was touched.
        """
        everything = self.list_candidates(project_id)
        manual = sum(1 for c in everything if c["origin"] == "manual")
        rows = [c for c in everything if c["origin"] == "detector"]
        stamps = sorted(
            datetime.fromisoformat(c["reviewed_at"]) for c in rows if c.get("reviewed_at")
        )
        active = 0.0
        sessions = 1 if stamps else 0
        gaps = []
        for a, b in zip(stamps, stamps[1:]):
            gap = (b - a).total_seconds()
            if gap <= idle_gap_s:
                active += gap
                gaps.append(gap)
            elif gap > 1800:
                sessions += 1
        if stamps:
            # The first decision of each session took time too: count a typical gap.
            typical = sorted(gaps)[len(gaps) // 2] if gaps else 20.0
            active += typical * sessions
        reviewed = sum(1 for c in rows if c["status"] != "unreviewed")
        field: Dict[str, int] = {}
        for c in rows:
            if c.get("field_result"):
                field[c["field_result"]] = field.get(c["field_result"], 0) + 1
        checked = sum(field.values())
        positives = field.get("cave", 0) + field.get("blocked_sink", 0)

        def mean(values):
            values = [v for v in values if v is not None]
            return round(sum(values) / len(values), 1) if values else None

        high = mean([c["score"] for c in rows if c.get("priority") in (1, 2)])
        low = mean([c["score"] for c in rows if c.get("priority") in (4, 5)])
        rejected = mean([c["score"] for c in rows if c["status"] == "rejected"])
        return {
            "detector_leads": len(rows),
            "reviewed": reviewed,
            "active_seconds": round(active),
            "seconds_per_lead": round(active / reviewed, 1) if reviewed else None,
            "projected_total_seconds": round(active / reviewed * len(rows)) if reviewed else None,
            "sessions": sessions,
            "field": field,
            "field_checked": checked,
            "field_positive": positives,
            "field_hit_rate": round(positives / checked, 3) if checked else None,
            "mean_score_priority_1_2": high,
            "mean_score_priority_4_5": low,
            "mean_score_rejected": rejected,
            "manual_leads": manual,
        }

    def set_manual_order(self, project_id: int, ordered_ids: Sequence[int]) -> None:
        """The operator's own field order for accepted leads (used for the GPX list)."""
        with self._connect() as conn:
            conn.execute("UPDATE candidates SET manual_rank=NULL WHERE project_id=?", (project_id,))
            conn.executemany(
                "UPDATE candidates SET manual_rank=? WHERE id=? AND project_id=?",
                [(rank, int(cid), project_id) for rank, cid in enumerate(ordered_ids)],
            )

    def link_site(self, candidate_id: int, site_id: Optional[int]) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE candidates SET site_id=? WHERE id=?", (site_id, candidate_id))

    def save_image(self, candidate_id: int, filename: str, blob: bytes) -> str:
        """Store an uploaded photo next to the database and link it."""
        suffix = Path(_safe_name(filename)).suffix.lower() or ".jpg"
        if suffix not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic"}:
            suffix = ".jpg"
        name = f"cand{candidate_id}-{int(time.time())}{suffix}"
        (self.uploads / name).write_bytes(blob)
        self.review_candidate(candidate_id, image_path=name)
        return name

    def summary(self, project_id: int) -> Dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM candidates WHERE project_id=? GROUP BY status",
                (project_id,),
            ).fetchall()
            with_notes = conn.execute(
                "SELECT COUNT(*) FROM candidates WHERE project_id=? AND notes<>''", (project_id,)
            ).fetchone()[0]
            with_images = conn.execute(
                "SELECT COUNT(*) FROM candidates WHERE project_id=? AND image_path IS NOT NULL",
                (project_id,),
            ).fetchone()[0]
        counts = {status: 0 for status in STATUSES}
        for row in rows:
            counts[row["status"]] = int(row["n"])
        counts["total"] = sum(counts[s] for s in STATUSES)
        counts["with_notes"] = int(with_notes)
        counts["with_images"] = int(with_images)
        with self._connect() as conn:
            extra = conn.execute(
                "SELECT"
                " SUM(CASE WHEN likely_water=1 AND origin='detector' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN likely_water=1 AND status='unreviewed' AND origin='detector' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN field_result IS NOT NULL THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN origin<>'detector' THEN 1 ELSE 0 END)"
                " FROM candidates WHERE project_id=?",
                (project_id,),
            ).fetchone()
        counts["likely_water"] = int(extra[0] or 0)
        counts["likely_water_unreviewed"] = int(extra[1] or 0)
        counts["field_checked"] = int(extra[2] or 0)
        counts["imported"] = int(extra[3] or 0)
        return counts


def _nearest_reviewed(previous: Sequence[Dict], lon: float, lat: float) -> Optional[Dict]:
    """Find a reviewed pin within ~0.5 m of (lon, lat)."""
    tolerance = 0.5 / 111_000.0
    best = None
    best_distance = tolerance
    for row in previous:
        if row["status"] == "unreviewed" and not row["notes"] and not row["image_path"]:
            continue
        distance = max(abs(row["lon"] - lon), abs(row["lat"] - lat))
        if distance <= best_distance:
            best, best_distance = row, distance
    return best
