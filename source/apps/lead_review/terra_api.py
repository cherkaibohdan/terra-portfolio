"""Terra explorer API: caves, trips, surveys, sharing, plus the lead-review extras.

Kept transport-free like `Api`: `route()` takes (method, path parts, query,
payload) and returns a Response, so tests drive it without HTTP.
"""

from __future__ import annotations

import base64
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence
from xml.sax.saxutils import escape

from cavemap.leads.context import (
    ROAD_FLAG_M,
    candidate_context,
    fetch_context,
    imagery_png,
    load_context,
    save_context,
)
from cavemap.leads.gaia import kmz_to_kml
from cavemap.leads.known import known_cave_check
from cavemap.leads.store import FIELD_RESULTS
from cavemap.terra.store import (
    ACCESS_LEVELS,
    HAZARDS,
    SHARE_PRECISIONS,
    SITE_KINDS,
    TRIP_STATES,
    TerraStore,
    fuzz_coordinate,
)
from cavemap.terra.survey import SurveyError, local_to_lonlat, process_survey
from cavemap.terra.weather import WeatherCache, flood_prone

MAX_SURVEY_BYTES = 8 * 1024 * 1024
SCAN_SUFFIXES = (".glb", ".gltf", ".obj", ".stl", ".ply")
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class Response:
    body: object
    status: int = 200
    content_type: str = "application/json"
    filename: str = ""


def _b64(data: str) -> bytes:
    data = data or ""
    if data.lstrip().startswith("data:") and "," in data[:200]:
        data = data.split(",", 1)[1]
    try:
        return base64.b64decode(data, validate=False)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"could not decode upload: {exc}") from exc


def _metres(lon1, lat1, lon2, lat2) -> float:
    dy = (lat2 - lat1) * 111_320.0
    dx = (lon2 - lon1) * 111_320.0 * math.cos(math.radians((lat1 + lat2) / 2.0))
    return math.hypot(dx, dy)


class TerraApi:
    def __init__(self, lead_api, terra: TerraStore, run_scans: bool = True):
        self.leads = lead_api
        self.store = lead_api.store
        self.terra = terra
        self.aerial_dir = self.store.root / "aerial"
        self.aerial_dir.mkdir(exist_ok=True)
        self.weather = WeatherCache(terra.root / "weather")
        self.scan_dir = terra.root / "scans"
        self.scan_dir.mkdir(exist_ok=True)
        self.run_scans = run_scans
        import threading

        self._scan_lock = threading.Lock()
        # A server restart interrupts any running job; say so rather than spin forever.
        for job in terra.list_scan_jobs():
            if job["status"] in ("queued", "running"):
                terra.update_scan_job(job["id"], status="failed", message="Interrupted by a restart; upload again.")

    # --- scans: phone LiDAR mesh -> editable draft map -----------------------

    def save_scan_upload(self, site_id: int, filename: str, stream, length: int) -> Dict:
        if self.terra.get_site(site_id) is None:
            raise KeyError(f"no cave {site_id}")
        suffix = Path(filename).suffix.lower()
        if suffix not in SCAN_SUFFIXES:
            raise ValueError(f"scan must be one of {', '.join(SCAN_SUFFIXES)} (mesh exports from Polycam, Scaniverse, 3d Scanner App)")
        job_id = self.terra.create_scan_job(site_id, filename, length)
        job_dir = self.scan_dir / f"job{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)
        target = job_dir / f"scan{suffix}"
        remaining = length
        with open(target, "wb") as handle:
            while remaining > 0:
                chunk = stream.read(min(1 << 20, remaining))
                if not chunk:
                    break
                handle.write(chunk)
                remaining -= len(chunk)
        if remaining:
            self.terra.update_scan_job(job_id, status="failed", message="upload was cut off")
            raise ValueError("upload was cut off")
        self.terra.update_scan_job(job_id, out_dir=str(job_dir))
        if self.run_scans:
            import threading

            threading.Thread(target=self._run_scan, args=(job_id, target, job_dir / "out"), daemon=True).start()
        return self.terra.get_scan_job(job_id)

    def _run_scan(self, job_id: int, scan: Path, out: Path) -> None:
        import subprocess
        import sys as _sys

        with self._scan_lock:  # one heavy job at a time on a laptop
            self.terra.update_scan_job(job_id, status="running", message="Building draft map…")
            try:
                proc = subprocess.run(
                    [_sys.executable, str(REPO_ROOT / "scripts" / "run_mesh_draft.py"), str(scan), str(out)],
                    capture_output=True, text=True, timeout=1800,
                )
            except subprocess.TimeoutExpired:
                self.terra.update_scan_job(job_id, status="failed", message="Took longer than 30 minutes",
                                           finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                return
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            if proc.returncode != 0 or not (out / "draft.svg").exists():
                message = (proc.stderr or proc.stdout or "draft failed").strip().splitlines()[-1:] or ["draft failed"]
                self.terra.update_scan_job(job_id, status="failed", message=message[0][:400], finished_at=stamp)
                return
            summary = {}
            try:
                summary = json.loads(proc.stdout)
            except ValueError:
                pass
            self.terra.update_scan_job(job_id, status="done", message="Draft ready for review",
                                       summary=summary, finished_at=stamp)
            try:
                scan.unlink()  # the raw mesh is large; the draft and review page are kept
            except OSError:
                pass

    def scan_file(self, job_id: int, name: str) -> Response:
        job = self.terra.get_scan_job(job_id)
        allowed = {"draft.svg": "image/svg+xml", "review.html": "text/html; charset=utf-8",
                   "manifest.json": "application/json", "features.json": "application/json"}
        if not job or name not in allowed:
            raise KeyError("no such scan output")
        path = Path(job["out_dir"] or "") / "out" / name
        if not path.is_file():
            raise KeyError("scan output not ready")
        return Response(path.read_bytes(), 200, allowed[name])

    # --- context for lead projects ------------------------------------------

    def context_path(self, project_id: int) -> Path:
        return self.store.dem_dir / f"project-{project_id}-context.json"

    def apply_context(self, project_id: int, bbox=None, context: Optional[Dict] = None, refresh=False) -> Dict:
        """Attach road distance and mapped-water hints to every pin in a project."""
        path = self.context_path(project_id)
        notices: List[str] = []
        if context is None and not refresh:
            context = load_context(path)
        if context is None and bbox is not None:
            try:
                context = fetch_context(bbox)
            except Exception as exc:  # network trouble must never break detection
                notices.append(f"Road and water context unavailable: {exc}")
                context = None
            if context is not None:
                save_context(context, path)
                if context.get("errors"):
                    notices.append("Some map context layers failed: " + "; ".join(context["errors"][:3]))
        elif context is not None:
            save_context(context, path)
        if context is None:
            self.leads.rerank(project_id)
            return {"context": False, "notices": notices}
        rows = []
        for candidate in self.store.list_candidates(project_id):
            hint = candidate_context(candidate["lon"], candidate["lat"], context)
            rows.append({"id": candidate["id"], **hint})
        self.store.set_context(rows)
        self.leads.rerank(project_id)  # road distance is a ranking feature
        return {
            "context": True,
            "roads": len(context.get("roads", [])),
            "water": len(context.get("water", [])),
            "notices": notices,
        }

    def map_context(self, project_id: int) -> Dict:
        context = load_context(self.context_path(project_id)) or {}
        return {
            "roads": context.get("roads", []),
            "water": context.get("water", []),
            "source": context.get("source"),
            "fetched_at": context.get("fetched_at"),
        }

    def aerial(self, candidate_id: int, span_m: float = 220.0) -> bytes:
        """Aerial photo centred on the lead, covering ``span_m`` of ground like the terrain view."""
        candidate = self.store.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        span = int(round(min(1200.0, max(60.0, span_m))))
        cached = self.aerial_dir / f"cand{candidate_id}-{candidate['lon']:.6f}-{candidate['lat']:.6f}-{span}m.jpg"
        if cached.exists():
            return cached.read_bytes()
        blob = imagery_png(candidate["lon"], candidate["lat"], span_m=span)
        cached.write_bytes(blob)
        return blob

    def bulk_reject(self, project_id: int, payload: Dict) -> Dict:
        which = payload.get("filter", "ids")
        candidates = [
            c for c in self.store.list_candidates(project_id)
            if c["status"] == "unreviewed" and c["origin"] == "detector"
        ]
        if which == "water":
            ids = [c["id"] for c in candidates if c.get("water_mapped") or c.get("likely_water")]
            note = "Bulk rejected: mapped water / flat water surface"
        elif which == "road":
            limit = float(payload.get("road_m", ROAD_FLAG_M))
            ids = [c["id"] for c in candidates if c.get("road_m") is not None and c["road_m"] <= limit]
            note = f"Bulk rejected: within {limit:.0f} m of a mapped road (likely embankment)"
        elif which == "below_score":
            limit = float(payload.get("score", 40))
            ids = [c["id"] for c in candidates if (c.get("score") or 0) < limit]
            note = f"Bulk rejected: algorithm score below {limit:.0f}"
        else:
            ids = [int(i) for i in payload.get("ids", [])]
            note = payload.get("note", "Bulk rejected")
        changed = self.store.bulk_reject(project_id, ids, note)
        result = self.leads.project(project_id)
        result["bulk"] = {"filter": which, "rejected": changed}
        return result

    def field_result(self, candidate_id: int, payload: Dict) -> Dict:
        result = payload.get("result") or None
        candidate = self.store.record_field_result(candidate_id, result, payload.get("notes"))
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        return {"candidate": candidate, "summary": self.store.summary(candidate["project_id"])}

    def promote(self, candidate_id: int, payload: Dict) -> Dict:
        """Turn a reviewed lead into a cave record (keeps the link both ways)."""
        candidate = self.store.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        if candidate.get("site_id") and self.terra.get_site(candidate["site_id"]):
            return {"site": self.site(candidate["site_id"]), "created": False}
        project = self.store.get_project(candidate["project_id"]) or {}
        kind = "cave" if candidate.get("field_result") == "cave" or candidate.get("known_kind") == "confirmed_cave" else "lead"
        if candidate.get("field_result") in ("sink_no_cave", "blocked_sink"):
            kind = "sink"
        default_name = candidate.get("source_name") or f"{project.get('name', 'Property')} lead {candidate['local_id']:03d}"
        description_bits = []
        if candidate.get("depth_m"):
            description_bits.append(
                f"Surface depression {candidate['depth_m']:.1f} m deep, {candidate.get('area_m2') or 0:.0f} m² (LiDAR)."
            )
        if candidate.get("notes"):
            description_bits.append(candidate["notes"])
        if candidate.get("field_notes"):
            description_bits.append(candidate["field_notes"])
        site_id = self.terra.create_site(
            {
                "name": payload.get("name") or default_name,
                "kind": payload.get("kind") or kind,
                "lon": candidate["lon"],
                "lat": candidate["lat"],
                "elevation_m": candidate.get("floor_elev_m"),
                "access": payload.get("access") or "permission",
                "region": project.get("name", ""),
                "description": " ".join(description_bits),
                "source": "lead-review",
                "candidate_id": candidate_id,
                "tags": ["lidar-lead"],
            }
        )
        self.store.link_site(candidate_id, site_id)
        if candidate.get("image_path"):
            src = self.store.uploads / candidate["image_path"]
            if src.exists():
                self.terra.add_media(site_id, src.name, src.read_bytes(), "photo", "From lead review")
        return {"site": self.site(site_id), "created": True}

    def import_project_file(self, project_id: int, payload: Dict) -> Dict:
        text = payload.get("text")
        name = (payload.get("filename") or "").lower()
        if not text and payload.get("data_base64"):
            blob = _b64(payload["data_base64"])
            if name.endswith(".kmz") or blob[:2] == b"PK":
                text = kmz_to_kml(blob)
            else:
                text = blob.decode("utf-8", "replace")
        result = self.leads.import_file(project_id, {"text": text or ""})
        if result.get("kind") == "points":
            self.apply_context(project_id)
            result = {**self.leads.project(project_id), "imported": result["imported"]}
        return result

    # --- sites ------------------------------------------------------------

    def site(self, site_id: int) -> Dict:
        site = self.terra.get_site(site_id)
        if site is None:
            raise KeyError(f"no cave {site_id}")
        surveys = self.terra.list_surveys(site_id)
        for survey in surveys:
            survey["result"]["geo"] = self._survey_geo(site, survey["result"])
        candidate = self.store.get_candidate(site["candidate_id"]) if site.get("candidate_id") else None
        return {
            **site,
            "scans": self.terra.list_scan_jobs(site_id),
            "cave_leads": self.terra.list_cave_leads(site_id),
            "media": self.terra.list_media(site_id),
            "trips": self.terra.list_trips(site_id=site_id),
            "surveys": surveys,
            "lead": candidate,
            "nearby": self._nearby(site),
        }

    def _nearby(self, site: Dict, limit: int = 6) -> List[Dict]:
        if site.get("lon") is None or site.get("lat") is None:
            return []
        rows = []
        for other in self.terra.list_sites():
            if other["id"] == site["id"] or other.get("lon") is None:
                continue
            distance = _metres(site["lon"], site["lat"], other["lon"], other["lat"])
            rows.append({"id": other["id"], "name": other["name"], "kind": other["kind"],
                         "distance_m": round(distance)})
        rows.sort(key=lambda r: r["distance_m"])
        return rows[:limit]

    @staticmethod
    def _survey_geo(site: Dict, result: Dict) -> Optional[Dict]:
        """Centerline and walls in lon/lat, anchored at the cave's entrance coordinate."""
        if site.get("lon") is None or site.get("lat") is None:
            return None
        lon0, lat0 = site["lon"], site["lat"]
        stations = {s["name"]: local_to_lonlat(s["e"], s["n"], lon0, lat0) for s in result["stations"]}
        lines = [
            [stations[leg["from"]], stations[leg["to"]]]
            for leg in result["legs"]
            if leg["from"] in stations and leg["to"] in stations and not leg.get("surface")
        ]
        walls = [
            [local_to_lonlat(*w["left"], lon0, lat0), local_to_lonlat(*w["right"], lon0, lat0)]
            for w in result.get("walls", [])
        ]
        return {"lines": lines, "walls": walls}

    def survey_export(self, survey_id: int, fmt: str) -> Response:
        """Centerline (and stations) in lon/lat for Google Earth (KML) or Gaia (GPX)."""
        survey = self.terra.get_survey(survey_id)
        if survey is None:
            raise KeyError(f"no survey {survey_id}")
        site = self.terra.get_site(survey["site_id"])
        if not site or site.get("lon") is None or site.get("lat") is None:
            raise ValueError("add the cave's entrance coordinates first; the survey is placed from them")
        result = survey["result"]
        lon0, lat0 = site["lon"], site["lat"]
        base = site.get("elevation_m")
        stations = {s["name"]: s for s in result["stations"]}

        def ll(name):
            st = stations[name]
            lon, lat = local_to_lonlat(st["e"], st["n"], lon0, lat0)
            return lon, lat, (base + st["z"]) if base is not None else st["z"]

        legs = [leg for leg in result["legs"] if leg["from"] in stations and leg["to"] in stations]
        title = f"{site['name']} — {survey['name']}"
        stem = "".join(c if c.isalnum() else "-" for c in site["name"]).strip("-").lower() or "cave"
        if fmt == "kml":
            mode = "absolute" if base is not None else "clampToGround"
            parts = [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
                f"<name>{escape(title)}</name>",
                '<Style id="leg"><LineStyle><color>ff7f47e8</color><width>3</width></LineStyle></Style>',
                '<Style id="st"><IconStyle><scale>0.4</scale></IconStyle><LabelStyle><scale>0.6</scale></LabelStyle></Style>',
                "<Placemark><name>Centerline</name><styleUrl>#leg</styleUrl><MultiGeometry>",
            ]
            for leg in legs:
                a, b = ll(leg["from"]), ll(leg["to"])
                parts.append(
                    f"<LineString><altitudeMode>{mode}</altitudeMode><coordinates>"
                    f"{a[0]:.7f},{a[1]:.7f},{a[2]:.2f} {b[0]:.7f},{b[1]:.7f},{b[2]:.2f}</coordinates></LineString>"
                )
            parts.append("</MultiGeometry></Placemark><Folder><name>Stations</name><visibility>0</visibility>")
            for name in stations:
                lon, lat, alt = ll(name)
                parts.append(
                    f"<Placemark><name>{escape(name.split('.')[-1])}</name><visibility>0</visibility><styleUrl>#st</styleUrl>"
                    f"<Point><altitudeMode>{mode}</altitudeMode><coordinates>{lon:.7f},{lat:.7f},{alt:.2f}</coordinates></Point></Placemark>"
                )
            parts.append("</Folder></Document></kml>")
            return Response("\n".join(parts), 200, "application/vnd.google-earth.kml+xml", f"{stem}-survey.kml")
        # GPX: one track segment per leg, which Gaia draws as the survey line.
        parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<gpx version="1.1" creator="Terra" xmlns="http://www.topografix.com/GPX/1/1">',
            f"<trk><name>{escape(title)}</name>",
        ]
        for leg in legs:
            a, b = ll(leg["from"]), ll(leg["to"])
            parts.append(
                f'<trkseg><trkpt lat="{a[1]:.7f}" lon="{a[0]:.7f}"><ele>{a[2]:.2f}</ele></trkpt>'
                f'<trkpt lat="{b[1]:.7f}" lon="{b[0]:.7f}"><ele>{b[2]:.2f}</ele></trkpt></trkseg>'
            )
        parts.append("</trk></gpx>")
        return Response("\n".join(parts), 200, "application/gpx+xml", f"{stem}-survey.gpx")

    def survey_thumb(self, site_id: int) -> Response:
        """A small plan-view thumbnail of the latest survey, used as a cave's cover when it has no photo."""
        surveys = self.terra.list_surveys(site_id)
        if not surveys:
            raise KeyError("no survey")
        result = surveys[0]["result"]
        pts = {s["name"]: (s["e"], s["n"]) for s in result["stations"]}
        xs = [p[0] for p in pts.values()]
        ys = [p[1] for p in pts.values()]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
        size, pad = 200.0, 16.0
        scale = (size - 2 * pad) / span
        ox = pad + ((size - 2 * pad) - (max(xs) - min(xs)) * scale) / 2
        oy = pad + ((size - 2 * pad) - (max(ys) - min(ys)) * scale) / 2

        def xy(name):
            x, y = pts[name]
            return f"{ox + (x - min(xs)) * scale:.1f},{oy + (max(ys) - y) * scale:.1f}"

        lines = "".join(
            f'<line x1="{xy(l["from"]).split(",")[0]}" y1="{xy(l["from"]).split(",")[1]}" '
            f'x2="{xy(l["to"]).split(",")[0]}" y2="{xy(l["to"]).split(",")[1]}"/>'
            for l in result["legs"] if l["from"] in pts and l["to"] in pts
        )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size:.0f} {size:.0f}">'
            f'<rect width="100%" height="100%" fill="#0f1418"/>'
            f'<g stroke="#e8477f" stroke-width="2.4" stroke-linecap="round">{lines}</g></svg>'
        )
        return Response(svg, 200, "image/svg+xml")

    def create_site(self, payload: Dict) -> Dict:
        return self.site(self.terra.create_site(payload))

    def update_site(self, site_id: int, payload: Dict) -> Dict:
        if self.terra.get_site(site_id) is None:
            raise KeyError(f"no cave {site_id}")
        self.terra.update_site(site_id, payload)
        return self.site(site_id)

    def delete_site(self, site_id: int) -> Dict:
        import shutil

        for job in self.terra.list_scan_jobs(site_id):
            if job.get("out_dir"):
                shutil.rmtree(job["out_dir"], ignore_errors=True)
        site = self.terra.get_site(site_id)
        if site and site.get("candidate_id"):
            self.store.link_site(site["candidate_id"], None)
        self.terra.delete_site(site_id)
        return {"deleted": site_id}

    def add_media(self, site_id: int, payload: Dict) -> Dict:
        if self.terra.get_site(site_id) is None:
            raise KeyError(f"no cave {site_id}")
        blob = _b64(payload.get("data_base64", ""))
        filename = payload.get("filename") or "photo.jpg"
        kind = payload.get("kind") or ("map" if filename.lower().endswith((".pdf", ".svg")) else "photo")
        self.terra.add_media(site_id, filename, blob, kind, payload.get("caption", ""),
                             payload.get("trip_id") or None)
        return self.site(site_id)

    def add_survey(self, site_id: int, payload: Dict) -> Dict:
        site = self.terra.get_site(site_id)
        if site is None:
            raise KeyError(f"no cave {site_id}")
        text = payload.get("text")
        if text is None:
            blob = _b64(payload.get("data_base64", ""))
            if len(blob) > MAX_SURVEY_BYTES:
                raise ValueError("survey file is too large")
            text = blob.decode("utf-8", "replace")
        filename = payload.get("filename") or "survey.svx"
        try:
            result = process_survey(text, filename, payload.get("anchor") or None)
        except SurveyError as exc:
            raise ValueError(f"could not read survey: {exc}") from exc
        self.terra.add_survey(site_id, filename, result["format"], text.encode("utf-8"), result,
                              result.get("anchor"))
        # Fill in the cave's headline numbers from the survey when they are blank
        # or came from an earlier survey; never overwrite a hand-entered value
        # unless asked.
        updates = {}
        if payload.get("update_stats", True):
            if not site.get("length_m") or payload.get("overwrite"):
                updates["length_m"] = result["stats"]["length_m"]
            if not site.get("depth_m") or payload.get("overwrite"):
                updates["depth_m"] = result["stats"]["depth_m"]
            if site.get("survey_state") == "unsurveyed":
                updates["survey_state"] = "partial"
        if updates:
            self.terra.update_site(site_id, updates)
        return self.site(site_id)

    # --- trips ------------------------------------------------------------

    def trip(self, trip_id: int) -> Dict:
        trip = self.terra.get_trip(trip_id)
        if trip is None:
            raise KeyError(f"no trip {trip_id}")
        return trip

    # --- sharing ----------------------------------------------------------

    def share_features(self, ids: Sequence[int], precision_m: float) -> List[Dict]:
        sites = [s for s in self.terra.list_sites() if not ids or s["id"] in ids]
        features = []
        for site in sites:
            if site.get("lon") is None or site.get("lat") is None:
                continue
            effective = float(precision_m)
            # Sensitive and closed caves never leave at better than 1 km, whatever was asked.
            if site["access"] in ("sensitive", "closed"):
                effective = max(effective, 1000.0)
            lon, lat = fuzz_coordinate(site["lon"], site["lat"], effective)
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                    "properties": {
                        "name": site["name"],
                        "kind": site["kind"],
                        "access": site["access"],
                        "access_notes": site["access_notes"],
                        "hazards": site["hazards"],
                        "length_m": site["length_m"],
                        "depth_m": site["depth_m"],
                        "description": site["description"],
                        "gear": site["gear"],
                        "location_precision_m": effective,
                        "terra_pack": 1,
                    },
                }
            )
        return features

    def share_geojson(self, ids: Sequence[int], precision_m: float) -> str:
        return json.dumps(
            {
                "type": "FeatureCollection",
                "name": "Terra cave pack",
                "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "features": self.share_features(ids, precision_m),
            },
            indent=1,
        )

    def share_gpx(self, ids: Sequence[int], precision_m: float) -> str:
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<gpx version="1.1" creator="Terra" xmlns="http://www.topografix.com/GPX/1/1">',
        ]
        for feature in self.share_features(ids, precision_m):
            lon, lat = feature["geometry"]["coordinates"]
            props = feature["properties"]
            desc = f"{props['kind']} | access: {props['access']}"
            if props["hazards"]:
                desc += " | hazards: " + ", ".join(props["hazards"])
            if props["location_precision_m"]:
                desc += f" | location approximate to {props['location_precision_m']:.0f} m"
            lines.append(
                f'  <wpt lat="{lat:.6f}" lon="{lon:.6f}"><name>{escape(props["name"])}</name>'
                f"<desc>{escape(desc)}</desc><sym>Cave</sym></wpt>"
            )
        lines.append("</gpx>")
        return "\n".join(lines) + "\n"

    def import_pack(self, payload: Dict) -> Dict:
        text = payload.get("text") or _b64(payload.get("data_base64", "")).decode("utf-8", "replace")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValueError("a cave pack is a GeoJSON file exported from Terra") from exc
        added, skipped = 0, 0
        existing = {(s["name"].lower(), round(s["lon"] or 0, 3), round(s["lat"] or 0, 3))
                    for s in self.terra.list_sites()}
        for feature in data.get("features", []):
            geometry = feature.get("geometry") or {}
            props = feature.get("properties") or {}
            if geometry.get("type") != "Point" or not props.get("name"):
                skipped += 1
                continue
            lon, lat = geometry["coordinates"][:2]
            key = (props["name"].lower(), round(lon, 3), round(lat, 3))
            if key in existing:
                skipped += 1
                continue
            self.terra.create_site(
                {
                    "name": props["name"],
                    "kind": props.get("kind") if props.get("kind") in SITE_KINDS else "cave",
                    "lon": lon,
                    "lat": lat,
                    "access": props.get("access") if props.get("access") in ACCESS_LEVELS else "permission",
                    "access_notes": props.get("access_notes") or "",
                    "hazards": [h for h in props.get("hazards") or [] if h in HAZARDS],
                    "length_m": props.get("length_m"),
                    "depth_m": props.get("depth_m"),
                    "description": props.get("description") or "",
                    "gear": props.get("gear") or "",
                    "source": "pack",
                    "tags": ["imported"]
                    + (["approximate-location"] if props.get("location_precision_m") else []),
                }
            )
            existing.add(key)
            added += 1
        return {"added": added, "skipped": skipped}

    def load_sample_book(self) -> Dict:
        """Fictional caves, a survey and trips, so the app can be explored before real data."""
        from datetime import timedelta

        from cavemap.terra.sample import sample_book, sample_survey
        from cavemap.terra.store import parse_time

        existing = {s["name"] for s in self.terra.list_sites()}
        book = sample_book()
        ids: Dict[str, int] = {}
        for site in book["sites"]:
            key = site.pop("key")
            match = next((s for s in self.terra.list_sites() if s["name"] == site["name"]), None)
            if match:
                ids[key] = match["id"]
                continue
            ids[key] = self.terra.create_site({**site, "source": "sample"})
        if "Fern Hollow Cave (sample)" not in existing:
            text = sample_survey()
            result = process_survey(text, "fern-hollow-sample.svx")
            self.terra.add_survey(ids["fern"], "fern-hollow-sample.svx", result["format"], text.encode(), result,
                                  result.get("anchor"))
            self.terra.update_site(ids["fern"], {"length_m": result["stats"]["length_m"],
                                                 "depth_m": result["stats"]["depth_m"]})
            for lead in (
                {"station": "24", "description": "Pit continues past the ledge, rocks fall a long way", "needs": "60 m rope", "priority": 1},
                {"station": "b6", "description": "Tight crawl with a strong cold draught", "needs": "dig", "priority": 2},
                {"station": "x2", "description": "Aven above the oxbow", "needs": "bolt climb", "priority": 4},
            ):
                self.terra.add_cave_lead(ids["fern"], lead)
            for trip in book["trips"]:
                start = parse_time(trip["start"])
                callout = trip.get("callout_hours", 10)
                trip_id = self.terra.create_trip({
                    "site_id": ids[trip["site"]],
                    "title": trip["title"],
                    "objective": trip.get("objective", ""),
                    "team": trip["team"],
                    "planned_start": start.isoformat(),
                    "callout_at": (start + timedelta(hours=callout)).isoformat(),
                    "surface_contact": trip.get("surface", ""),
                    "gear": trip.get("gear", []),
                })
                if not trip.get("planned"):
                    self.terra.set_trip_state(trip_id, "underground", trip["start"])
                    self.terra.set_trip_state(trip_id, "out", trip["out"])
                    self.terra.update_trip(trip_id, {
                        "report": trip.get("report", ""),
                        "discoveries": trip.get("discoveries", ""),
                        "surveyed_m": trip.get("surveyed_m"),
                    })
        return {"sites": len(ids)}

    # --- dashboard --------------------------------------------------------

    def dashboard(self) -> Dict:
        sites = self.terra.list_sites()
        trips = self.terra.list_trips()
        projects = self.store.list_projects()
        return {
            "alerts": self.terra.active_alerts(),
            "underground": [t for t in trips if t["state"] == "underground"],
            "upcoming": [t for t in trips if t["state"] == "planned"][:5],
            "recent_trips": [t for t in trips if t["state"] == "out"][:5],
            "sites": len(sites),
            "favorites": [s for s in sites if s["favorite"]][:6],
            "recent_sites": sites[:6],
            "projects": [
                {k: p[k] for k in ("id", "name", "total", "accepted", "rejected", "is_demo")}
                for p in projects
            ],
            "logbook": self.terra.logbook(),
        }

    def config(self) -> Dict:
        return {
            "site_kinds": SITE_KINDS,
            "access_levels": ACCESS_LEVELS,
            "hazards": HAZARDS,
            "trip_states": TRIP_STATES,
            "field_results": FIELD_RESULTS,
            "share_precisions": SHARE_PRECISIONS,
            "road_flag_m": ROAD_FLAG_M,
        }

    # --- routing ----------------------------------------------------------

    def route(self, method: str, parts: List[str], query: Dict, payload: Dict) -> Optional[Response]:
        """Return a Response for Terra routes, or None if the path is not ours."""
        if not parts or parts[0] != "api":
            return None
        q = lambda key, default="": (query.get(key) or [default])[0]  # noqa: E731
        head = parts[1] if len(parts) > 1 else ""
        n = len(parts)

        if head == "terra" and n == 3 and parts[2] == "config" and method == "GET":
            return Response(self.config())
        if head == "dashboard" and method == "GET":
            return Response(self.dashboard())
        if head == "alerts" and method == "GET":
            return Response({"alerts": self.terra.active_alerts()})
        if head == "logbook" and method == "GET":
            return Response(self.terra.logbook())

        if head == "sites":
            if n == 2 and method == "GET":
                return Response({"sites": self.terra.list_sites(q("q"), q("kind"), q("access"))})
            if n == 2 and method == "POST":
                return Response(self.create_site(payload), 201)
            site_id = int(parts[2])
            if n == 3 and method == "GET":
                return Response(self.site(site_id))
            if n == 3 and method == "POST":
                return Response(self.update_site(site_id, payload))
            if n == 3 and method == "DELETE":
                return Response(self.delete_site(site_id))
            if n == 4 and parts[3] == "leads" and method == "POST":
                if self.terra.get_site(site_id) is None:
                    raise KeyError(f"no cave {site_id}")
                self.terra.add_cave_lead(site_id, payload)
                return Response(self.site(site_id), 201)
            if n == 4 and parts[3] == "thumb.svg" and method == "GET":
                return self.survey_thumb(site_id)
            if n == 4 and parts[3] == "weather" and method == "GET":
                site = self.terra.get_site(site_id)
                if site is None:
                    raise KeyError(f"no cave {site_id}")
                data = self.weather.get(site, refresh=q("refresh") == "1")
                return Response({**data, "flood_prone": flood_prone(site)})
            if n == 4 and parts[3] == "media" and method == "POST":
                return Response(self.add_media(site_id, payload))
            if n == 4 and parts[3] == "surveys" and method == "POST":
                return Response(self.add_survey(site_id, payload))
            if n == 4 and parts[3] == "delete" and method == "POST":
                return Response(self.delete_site(site_id))

        if head == "cave-leads" and n == 4 and method == "POST":
            lead = self.terra.get_cave_lead(int(parts[2]))
            if lead is None:
                raise KeyError("no such lead")
            if parts[3] == "delete":
                self.terra.delete_cave_lead(lead["id"])
            else:
                self.terra.update_cave_lead(lead["id"], payload)
            return Response(self.site(lead["site_id"]))

        if head == "scans" and n >= 3:
            job_id = int(parts[2])
            if n == 3 and method == "GET":
                job = self.terra.get_scan_job(job_id)
                if job is None:
                    raise KeyError(f"no scan {job_id}")
                return Response(job)
            if n == 4 and parts[3] == "delete" and method == "POST":
                job = self.terra.delete_scan_job(job_id)
                if job and job.get("out_dir"):
                    import shutil

                    shutil.rmtree(job["out_dir"], ignore_errors=True)
                return Response(self.site(job["site_id"]) if job else {"deleted": True})
            if n == 4 and method == "GET":
                return self.scan_file(job_id, parts[3])

        if head == "media" and n == 4 and parts[3] == "delete" and method == "POST":
            item = self.terra.get_media(int(parts[2]))
            self.terra.delete_media(int(parts[2]))
            return Response(self.site(item["site_id"]) if item and item.get("site_id") else {"deleted": True})

        if head == "survey-preview" and method == "POST":
            try:
                return Response(process_survey(payload.get("text", ""), payload.get("filename") or "entry.svx"))
            except SurveyError as exc:
                raise ValueError(str(exc)) from exc

        if head == "surveys" and n >= 3:
            survey_id = int(parts[2])
            if n == 3 and method == "GET":
                survey = self.terra.get_survey(survey_id)
                if survey is None:
                    raise KeyError(f"no survey {survey_id}")
                return Response(survey)
            if n == 4 and parts[3] in ("centerline.kml", "centerline.gpx") and method == "GET":
                return self.survey_export(survey_id, parts[3].rsplit(".", 1)[1])
            if n == 4 and parts[3] == "delete" and method == "POST":
                survey = self.terra.get_survey(survey_id)
                self.terra.delete_survey(survey_id)
                return Response(self.site(survey["site_id"]) if survey else {"deleted": True})

        if head == "trips":
            if n == 2 and method == "GET":
                site = q("site")
                return Response({"trips": self.terra.list_trips(int(site) if site else None, q("state"))})
            if n == 2 and method == "POST":
                return Response(self.trip(self.terra.create_trip(payload)), 201)
            trip_id = int(parts[2])
            if n == 3 and method == "GET":
                return Response(self.trip(trip_id))
            if n == 3 and method == "POST":
                self.trip(trip_id)
                self.terra.update_trip(trip_id, payload)
                return Response(self.trip(trip_id))
            if n == 4 and parts[3] == "state" and method == "POST":
                self.trip(trip_id)
                self.terra.set_trip_state(trip_id, payload.get("state", ""), payload.get("at"))
                return Response(self.trip(trip_id))
            if n == 4 and parts[3] == "delete" and method == "POST":
                self.terra.delete_trip(trip_id)
                return Response({"deleted": trip_id})

        if head == "share":
            ids = [int(v) for v in q("ids").split(",") if v.strip().isdigit()]
            precision = float(q("precision", "0") or 0)
            if n == 3 and parts[2] == "caves.geojson" and method == "GET":
                return Response(self.share_geojson(ids, precision), 200, "application/geo+json",
                                "terra-cave-pack.geojson")
            if n == 3 and parts[2] == "caves.gpx" and method == "GET":
                return Response(self.share_gpx(ids, precision), 200, "application/gpx+xml",
                                "terra-caves.gpx")
            if n == 3 and parts[2] == "import" and method == "POST":
                return Response(self.import_pack(payload))

        if head == "sample-book" and method == "POST":
            return Response(self.load_sample_book())

        if head == "demo" and method == "GET":
            result = self.leads.ensure_demo(force_new=q("new") == "1")
            project_id = result["project"]["id"]
            demo_context = Path(__file__).resolve().parent / "demo" / "demo_context.json"
            if not self.context_path(project_id).exists() and demo_context.exists():
                self.apply_context(project_id, context=load_context(demo_context))
                result = self.leads.project(project_id)
            return Response(result)

        if head == "projects" and n >= 4:
            project_id = int(parts[2])
            tail = parts[3]
            if tail == "detect" and method == "POST":
                result = self.leads.detect(project_id, payload)
                project = self.store.get_project(project_id)
                from cavemap.leads.geo import polygon_bbox

                info = self.apply_context(project_id, polygon_bbox(project["boundary"]).buffered(200.0))
                fresh = self.leads.project(project_id)
                fresh["detection"] = result.get("detection", {})
                fresh["detection"].setdefault("notices", []).extend(info.get("notices", []))
                return Response(fresh)
            if tail == "known-check" and method == "GET":
                rows = self.store.list_candidates(project_id)
                return Response(known_cave_check(rows, float(q("radius", "40") or 40)))
            if tail == "manual" and method == "POST":
                lon, lat = float(payload["lon"]), float(payload["lat"])
                self.store.add_points(project_id, [{
                    "lon": lon, "lat": lat, "status": "accepted", "priority": int(payload.get("priority") or 3),
                    "notes": payload.get("notes") or "Added by hand: the detector did not flag this spot.",
                    "name": payload.get("name") or "My lead",
                }], origin="manual")
                self.apply_context(project_id)
                return Response(self.leads.project(project_id), 201)
            if tail == "order" and method == "POST":
                self.store.set_manual_order(project_id, [int(i) for i in payload.get("ids", [])])
                return Response(self.leads.project(project_id))
            if tail == "stats" and method == "GET":
                return Response(self.store.review_stats(project_id))
            if tail == "context" and method == "GET":
                return Response(self.map_context(project_id))
            if tail == "context" and method == "POST":
                project = self.store.get_project(project_id)
                if not project:
                    raise KeyError(f"no project {project_id}")
                from cavemap.leads.geo import polygon_bbox

                info = self.apply_context(project_id, polygon_bbox(project["boundary"]).buffered(200.0), refresh=True)
                return Response({**self.leads.project(project_id), "context": info})
            if tail == "bulk-reject" and method == "POST":
                return Response(self.bulk_reject(project_id, payload))
            if tail == "import" and method == "POST":
                return Response(self.import_project_file(project_id, payload))

        if head == "candidates" and n == 4:
            candidate_id = int(parts[2])
            if parts[3] == "aerial.jpg" and method == "GET":
                return Response(self.aerial(candidate_id, float(q("span", "220"))), 200, "image/jpeg")
            if parts[3] == "field" and method == "POST":
                return Response(self.field_result(candidate_id, payload))
            if parts[3] == "promote" and method == "POST":
                return Response(self.promote(candidate_id, payload))
        return None
