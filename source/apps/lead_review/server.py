"""Terra LiDAR Lead Review - local prototype server.

Standard-library HTTP server plus a small JSON API over `cavemap.leads`. No
accounts, no framework, no external services: this is a private working tool for
one caver reviewing one property at a time.

    python apps/lead_review/server.py            # then open http://127.0.0.1:8765

Everything the operator creates lives under `data/private/lead-review/`, which
git ignores, because property boundaries and candidate coordinates are private.
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")
import sys
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from cavemap.leads import exchange  # noqa: E402
from cavemap.leads.dem import (  # noqa: E402
    DemUnavailable,
    candidate_chip_png,
    fetch_dem,
    fetch_dem_tiled,
    fix_legacy_extent,
    hillshade_png,
    load_dem,
    save_dem,
    usgs_tile_template,
    HILLSHADE_RULES,
)
from cavemap.leads.depressions import (  # noqa: E402
    DetectionParams,
    depression_depth,
    detect_depressions,
)
from cavemap.leads.geo import close_ring, polygon_area_m2, polygon_bbox  # noqa: E402
from cavemap.leads.ranking import FEATURES as RANK_FEATURES  # noqa: E402
from cavemap.leads.ranking import load_model as load_sinkhole_model  # noqa: E402
from cavemap.leads.ranking import explain as explain_rank  # noqa: E402
from cavemap.leads.ranking import score_rows, to_score  # noqa: E402
from cavemap.leads.ranking import terrain_stats  # noqa: E402
from cavemap.leads.store import LeadStore  # noqa: E402
from cavemap.leads.tuning import MIN_DECISIONS, decision_log, explore_order, tune  # noqa: E402
from cavemap.terra.store import TerraStore  # noqa: E402

sys.path.insert(0, str(APP_DIR))
from terra_api import Response, TerraApi  # noqa: E402

STATIC_DIR = APP_DIR / "static"
DEMO_DIR = APP_DIR / "demo"
DEMO_DEM = DEMO_DIR / "demo_property_dem.npz"
DEMO_META = DEMO_DIR / "demo_project.json"
MAX_BODY_BYTES = 24 * 1024 * 1024
MAX_SCAN_BYTES = 600 * 1024 * 1024

_state_lock = threading.Lock()
_hillshade_cache: Dict[int, Tuple[float, bytes]] = {}
_depth_cache: Dict[int, Tuple[float, object]] = {}
# Model inputs per lead from the last ranking, so "why" answers without recomputing neighbours.
_features_cache: Dict[int, Dict[int, List[float]]] = {}


class Api:
    """The product logic behind the HTTP layer, kept transport-free for tests."""

    def __init__(self, store: LeadStore):
        self.store = store

    # --- projects ---------------------------------------------------------

    def config(self) -> Dict:
        return {
            "usgs_hillshade_rules": HILLSHADE_RULES,
            "tile_templates": {
                key: usgs_tile_template(key) for key in HILLSHADE_RULES
            },
            "disclaimer": (
                "Candidates are terrain depressions detected in public bare-earth LiDAR. "
                "They are leads for human review, not verified cave entrances. The "
                "algorithm score ranks leads; it is not a cave probability."
            ),
            "demo_available": DEMO_DEM.exists(),
        }

    def create_project(self, payload: Dict) -> Dict:
        boundary = close_ring(payload.get("boundary") or [])
        if len(boundary) < 3:
            raise ValueError("a property boundary needs at least three points")
        project_id = self.store.create_project(
            payload.get("name") or "Untitled property",
            boundary,
            is_demo=bool(payload.get("is_demo")),
            notes=payload.get("notes", ""),
        )
        return self.project(project_id)

    def project(self, project_id: int) -> Dict:
        project = self.store.get_project(project_id)
        if not project:
            raise KeyError(f"no project {project_id}")
        notices = []
        if project.get("dem_path") and Path(project["dem_path"]).exists():
            fixed = fix_legacy_extent(project["dem_path"])
            if fixed:
                moved = self.store.stretch_detector_latitudes(project_id, *fixed)
                notices.append(
                    f"Corrected the position of {moved} leads from an older elevation download "
                    f"(north-south scale was off by {abs(fixed[1] - 1) * 100:.0f}%). Reviews were kept."
                )
                _hillshade_cache.pop(project_id, None)
                _depth_cache.pop(project_id, None)
        # Re-rank on every open: picks up a new shipped model and the caver's latest decisions,
        # without reshuffling the list while they are reviewing.
        ranking = self.rerank(project_id)
        candidates = self.store.list_candidates(project_id, sort="score")
        position = {cid: n for n, cid in enumerate(ranking.get("explore_order") or [])}
        for c in candidates:
            c["model_rank"] = position.get(c["id"])
        boundary = project["boundary"]
        bbox = polygon_bbox(boundary) if len(boundary) >= 3 else None
        dem_bounds = None
        if project.get("dem_path") and Path(project["dem_path"]).exists():
            try:
                grid = load_dem(project["dem_path"])
                dem_bounds = {
                    "south": grid.bbox.south,
                    "west": grid.bbox.west,
                    "north": grid.bbox.north,
                    "east": grid.bbox.east,
                    "cell_m": grid.cell_m,
                    "rows": int(grid.shape[0]),
                    "cols": int(grid.shape[1]),
                }
            except (OSError, ValueError):
                dem_bounds = None
        return {
            "project": {
                **{k: v for k, v in project.items() if k != "dem_path"},
                "has_dem": bool(project.get("dem_path") and Path(project["dem_path"]).exists()),
                "area_m2": round(polygon_area_m2(boundary), 1) if len(boundary) >= 3 else 0.0,
                "bbox": None
                if bbox is None
                else {"west": bbox.west, "south": bbox.south, "east": bbox.east, "north": bbox.north},
                "dem_bounds": dem_bounds,
            },
            "summary": self.store.summary(project_id),
            "candidates": candidates,
            "ranking": {k: v for k, v in ranking.items() if k != "explore_order"},
            "notices": notices,
        }

    def _terrain(self, project_id: int, candidates: List[Dict]) -> Dict[int, Dict]:
        """Terrain-position features for the ranking, from the project's cached elevation grid."""
        pins = [c for c in candidates if c.get("origin") == "detector"]
        try:
            path, grid = self._project_dem(project_id)
        except (KeyError, OSError, ValueError):
            return {}
        stamp = path.stat().st_mtime
        cached = _depth_cache.get(project_id)
        if cached and cached[0] == stamp:
            depth = cached[1]
        else:
            depth = depression_depth(grid.elev)
            _depth_cache[project_id] = (stamp, depth)
        stats = terrain_stats(grid, depth, [(c["lon"], c["lat"]) for c in pins])
        return {int(c["id"]): s for c, s in zip(pins, stats)}

    def rerank(self, project_id: int) -> Dict:
        """Refresh the trained sinkhole ranking, tuned to this property's decisions when that helps.

        It depends on neighbours, road context and the caver's reviews. Also writes the decisions,
        measurements only, to training/ for pooled releases of the shared model.
        """
        try:
            model = load_sinkhole_model()
            if model is None:
                return {}
            candidates = self.store.list_candidates(project_id)
            uses_terrain = len(model["features"]) > len(RANK_FEATURES)
            terrain = self._terrain(project_id, candidates) if uses_terrain else None
            rows = score_rows(candidates, model, terrain)
            _features_cache[project_id] = {r["id"]: r["x"] for r in rows}
            tuned = tune(rows, candidates)
        except (ValueError, OSError, ArithmeticError) as exc:  # ranking must never break review
            print(f"sinkhole ranking unavailable: {exc}", file=sys.stderr)
            return {}
        if not rows:
            return {"model": model.get("name"), "tuned": False, "decisions": 0, "needed": MIN_DECISIONS}
        logits = tuned["logits"] if tuned["used"] else {r["id"]: r["logit"] for r in rows}
        name = model.get("name")
        if tuned["used"]:
            name = f"{name}, tuned to {tuned['decisions']} of your decisions"
        self.store.set_sinkhole_scores({cid: to_score(z) for cid, z in logits.items()}, name)
        self._write_decisions(project_id, rows, candidates)
        ids = sorted(logits, key=lambda cid: -logits[cid])
        return {"model": name, "tuned": tuned["used"], "decisions": tuned["decisions"],
                "needed": MIN_DECISIONS, "auc": tuned.get("auc"),
                "explore_order": explore_order(ids, seed=f"project-{project_id}")}

    def why(self, candidate_id: int) -> Dict:
        """Plain-language reasons behind a lead's model score (cavemap.leads.ranking.explain)."""
        candidate = self.store.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        project_id = candidate["project_id"]
        if candidate_id not in _features_cache.get(project_id, {}):
            self.rerank(project_id)
        x = _features_cache.get(project_id, {}).get(candidate_id)
        model = load_sinkhole_model()
        if x is None or model is None:
            return {"for": [], "against": []}
        return explain_rank(model, x)

    def _write_decisions(self, project_id: int, rows: List[Dict], candidates: List[Dict]) -> None:
        """Measurements-only decision log for pooled training (cavemap.leads.tuning.decision_log)."""
        project = self.store.get_project(project_id) or {}
        records = decision_log(f"{project_id}:{project.get('created_at', '')}", rows, candidates)
        if not records:
            return
        folder = self.store.root / "training"
        try:
            folder.mkdir(exist_ok=True)
            path = folder / f"decisions-{records[0]['property']}.jsonl"
            path.write_text("".join(json.dumps(r) + "\n" for r in records))
        except OSError as exc:
            print(f"could not write decision log: {exc}", file=sys.stderr)

    def projects(self) -> Dict:
        return {"projects": self.store.list_projects()}

    def delete_project(self, project_id: int) -> Dict:
        self.store.delete_project(project_id)
        _hillshade_cache.pop(project_id, None)
        _depth_cache.pop(project_id, None)
        return {"deleted": project_id}

    # --- detection --------------------------------------------------------

    def detect(self, project_id: int, payload: Dict) -> Dict:
        project = self.store.get_project(project_id)
        if not project:
            raise KeyError(f"no project {project_id}")
        boundary = close_ring(project["boundary"])
        if len(boundary) < 3:
            raise ValueError("project has no boundary")
        params = DetectionParams(
            min_depth_m=float(payload.get("min_depth_m", 0.6)),
            depth_threshold_m=float(payload.get("depth_threshold_m", 0.25)),
            min_area_m2=float(payload.get("min_area_m2", 25.0)),
            max_area_m2=float(payload.get("max_area_m2", 40_000.0)),
            max_candidates=int(payload.get("max_candidates", 3000)),
            smooth_cells=float(payload.get("smooth_cells", 0.0)),
        )
        cell_m = float(payload.get("cell_m", 3.0))
        max_pixels = int(payload.get("max_pixels", 1000))
        bbox = polygon_bbox(boundary).buffered(60.0)

        dem_path = self.store.dem_dir / f"project-{project_id}.npz"
        notices: List[str] = []
        grid = None
        reuse = bool(payload.get("use_cached_dem")) and dem_path.exists()
        if not reuse:
            try:
                grid, tile_notices = fetch_dem_tiled(bbox, cell_m=cell_m, tile_pixels=min(max_pixels, 600))
                notices.extend(tile_notices)
            except DemUnavailable as exc:
                if dem_path.exists():
                    notices.append(
                        f"USGS 3DEP unavailable ({exc}); reused the elevation grid cached earlier."
                    )
                    grid = load_dem(dem_path)
                else:
                    raise
            else:
                save_dem(grid, dem_path)
        else:
            grid = load_dem(dem_path)
            notices.append("Reused the cached elevation grid; 3DEP was not queried.")

        candidates = detect_depressions(grid, boundary, params)
        inserted = self.store.replace_candidates(project_id, candidates)
        self.store.update_project_dem(
            project_id,
            str(dem_path),
            grid.cell_m,
            grid.source,
            grid.fetched_at,
            params={
                **params.__dict__,
                "cell_m_requested": cell_m,
                "cell_m_actual": grid.cell_m,
                "max_pixels": max_pixels,
                "detected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            },
        )
        _hillshade_cache.pop(project_id, None)
        _depth_cache.pop(project_id, None)
        result = self.project(project_id)
        result["detection"] = {
            "candidates": inserted,
            "dem_shape": [int(grid.shape[0]), int(grid.shape[1])],
            "cell_m": round(grid.cell_m, 2),
            "dem_source": grid.source,
            "elevation": grid.stats(),
            "notices": notices,
        }
        return result

    def _project_dem(self, project_id: int):
        project = self.store.get_project(project_id)
        if not project or not project.get("dem_path"):
            raise KeyError("no elevation grid for this project yet")
        path = Path(project["dem_path"])
        if not path.exists():
            raise KeyError("cached elevation grid is missing")
        return path, load_dem(path)

    def hillshade(self, project_id: int) -> bytes:
        path, grid = self._project_dem(project_id)
        stamp = path.stat().st_mtime
        cached = _hillshade_cache.get(project_id)
        if cached and cached[0] == stamp:
            return cached[1]
        png = hillshade_png(grid)
        _hillshade_cache[project_id] = (stamp, png)
        return png

    def candidate_chip(self, candidate_id: int, span_m: float = 120.0) -> bytes:
        """Close-up terrain view of one candidate, rendered from the cached DEM."""
        candidate = self.store.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        project_id = candidate["project_id"]
        path, grid = self._project_dem(project_id)
        stamp = path.stat().st_mtime
        cached = _depth_cache.get(project_id)
        if cached and cached[0] == stamp:
            depth = cached[1]
        else:
            depth = depression_depth(grid.elev)
            _depth_cache[project_id] = (stamp, depth)
        return candidate_chip_png(grid, depth, candidate["lon"], candidate["lat"], span_m)

    # --- review -----------------------------------------------------------

    def review(self, candidate_id: int, payload: Dict) -> Dict:
        priority = payload.get("priority")
        candidate = self.store.review_candidate(
            candidate_id,
            status=payload.get("status"),
            priority=int(priority) if priority not in (None, "", 0) else None,
            notes=payload.get("notes"),
            clear_priority=bool(payload.get("clear_priority")),
        )
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        return {
            "candidate": candidate,
            "summary": self.store.summary(candidate["project_id"]),
        }

    def upload_image(self, candidate_id: int, payload: Dict) -> Dict:
        candidate = self.store.get_candidate(candidate_id)
        if candidate is None:
            raise KeyError(f"no candidate {candidate_id}")
        data = payload.get("data_base64") or ""
        if "," in data[:64] and data.lstrip().startswith("data:"):
            data = data.split(",", 1)[1]
        try:
            blob = base64.b64decode(data, validate=False)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"could not decode the uploaded image: {exc}") from exc
        if not blob:
            raise ValueError("empty image upload")
        name = self.store.save_image(candidate_id, payload.get("filename", "photo.jpg"), blob)
        return {
            "candidate": self.store.get_candidate(candidate_id),
            "image_path": name,
            "summary": self.store.summary(candidate["project_id"]),
        }

    # --- import and export -------------------------------------------------

    def import_file(self, project_id: int, payload: Dict) -> Dict:
        text = payload.get("text") or ""
        kind, parsed = exchange.detect_and_import(text)
        if kind == "polygon":
            return {"kind": "polygon", "boundary": [[x, y] for x, y in parsed]}
        added = self.store.add_points(project_id, parsed, origin="import")
        result = self.project(project_id)
        result["imported"] = {"kind": "points", "count": added}
        return result

    def export_gpx(self, project_id: int, status: Optional[str] = "accepted") -> str:
        project = self.store.get_project(project_id)
        if not project:
            raise KeyError(f"no project {project_id}")
        rows = self.store.list_candidates(project_id, status=status, sort="priority")
        return exchange.candidates_to_gpx(rows, project["name"])

    def export_geojson(self, project_id: int, status: Optional[str] = "accepted") -> str:
        project = self.store.get_project(project_id)
        if not project:
            raise KeyError(f"no project {project_id}")
        rows = self.store.list_candidates(project_id, status=status, sort="priority")
        return exchange.candidates_to_geojson(rows, project["name"])

    # --- demo -------------------------------------------------------------

    def ensure_demo(self, force_new: bool = False) -> Dict:
        """Create the offline demo project from the bundled sample DEM."""
        if not DEMO_DEM.exists() or not DEMO_META.exists():
            raise KeyError(
                "demo data is not installed; run scripts/build_lead_review_demo.py"
            )
        meta = json.loads(DEMO_META.read_text(encoding="utf-8"))
        if not force_new:
            for project in self.store.list_projects():
                if project["is_demo"] and project["name"] == meta["name"]:
                    return self.project(project["id"])
        boundary = close_ring([(float(x), float(y)) for x, y in meta["boundary"]])
        project_id = self.store.create_project(
            meta["name"],
            boundary,
            is_demo=True,
            notes=meta.get("notes", ""),
        )
        dem_path = self.store.dem_dir / f"project-{project_id}.npz"
        dem_path.write_bytes(DEMO_DEM.read_bytes())
        grid = load_dem(dem_path)
        params = DetectionParams(**meta.get("params", {}))
        candidates = detect_depressions(grid, boundary, params)
        self.store.replace_candidates(project_id, candidates)
        self.store.update_project_dem(
            project_id,
            str(dem_path),
            grid.cell_m,
            f"{grid.source} (bundled demo sample)",
            grid.fetched_at,
            params=params.__dict__,
        )
        return self.project(project_id)


class Handler(BaseHTTPRequestHandler):
    server_version = "Terra/0.2"
    api: Api
    terra: TerraApi

    def log_message(self, fmt: str, *args) -> None:  # quieter console
        line = fmt % args
        if "/api/" in line or " 4" in line or " 5" in line:
            sys.stderr.write(f"  {line}\n")

    # --- helpers ----------------------------------------------------------

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, blob: bytes, content_type: str, filename: str = "") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(blob)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(blob)

    def _read_json(self) -> Dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("request body too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _send_response(self, response: Response) -> None:
        if response.content_type == "application/json" and not isinstance(response.body, (bytes, str)):
            self._send_json(response.body, response.status)
            return
        blob = response.body.encode("utf-8") if isinstance(response.body, str) else response.body
        self._send_bytes(blob, response.content_type, response.filename)

    def _terra(self, method: str, route: str, query: Dict, payload: Dict) -> bool:
        parts = route.strip("/").split("/")
        response = self.terra.route(method, parts, query, payload)
        if response is None:
            return False
        self._send_response(response)
        return True

    def _serve_static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        target = (STATIC_DIR / relative).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self._send_json({"error": f"not found: {path}"}, 404)
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self._send_bytes(target.read_bytes(), content_type)

    # --- routing ----------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)
        try:
            if route == "/" or not route.startswith(("/api/", "/static/", "/uploads/", "/media/")):
                if route in ("/", "/index.html"):
                    self._serve_static("index.html")
                else:
                    self._serve_static(route)
                return
            if route.startswith("/static/"):
                self._serve_static(route[len("/static/"):])
                return
            if route.startswith("/media/"):
                name = Path(route[len("/media/"):]).name
                target = self.terra.terra.media_dir / name
                if not target.is_file():
                    self._send_json({"error": "file not found"}, 404)
                    return
                content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
                self._send_bytes(target.read_bytes(), content_type)
                return
            if self._terra("GET", route, query, {}):
                return
            if route.startswith("/uploads/"):
                name = Path(route[len("/uploads/"):]).name
                target = self.api.store.uploads / name
                if not target.is_file():
                    self._send_json({"error": "image not found"}, 404)
                    return
                content_type = mimetypes.guess_type(name)[0] or "image/jpeg"
                self._send_bytes(target.read_bytes(), content_type)
                return
            if len(route.split("/")) == 5 and route.startswith("/api/candidates/") and route.endswith("/terrain.png"):
                candidate_id = int(route.split("/")[3])
                span = float((query.get("span") or ["120"])[0])
                self._send_bytes(self.api.candidate_chip(candidate_id, span), "image/png")
                return
            if len(route.split("/")) == 5 and route.startswith("/api/candidates/") and route.endswith("/why"):
                self._send_json(self.api.why(int(route.split("/")[3])))
                return
            if route == "/api/config":
                self._send_json(self.api.config())
                return
            if route == "/api/projects":
                self._send_json(self.api.projects())
                return
            if route == "/api/demo":
                with _state_lock:
                    self._send_json(self.api.ensure_demo(force_new=query.get("new") == ["1"]))
                return
            parts = route.strip("/").split("/")
            if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
                project_id = int(parts[2])
                if len(parts) == 3:
                    self._send_json(self.api.project(project_id))
                    return
                tail = parts[3]
                status = (query.get("status") or ["accepted"])[0]
                status = None if status in ("all", "") else status
                if tail == "hillshade.png":
                    self._send_bytes(self.api.hillshade(project_id), "image/png")
                    return
                if tail == "export.gpx":
                    text = self.api.export_gpx(project_id, status)
                    self._send_bytes(
                        text.encode("utf-8"),
                        "application/gpx+xml",
                        f"terra-leads-{project_id}.gpx",
                    )
                    return
                if tail == "export.geojson":
                    text = self.api.export_geojson(project_id, status)
                    self._send_bytes(
                        text.encode("utf-8"),
                        "application/geo+json",
                        f"terra-leads-{project_id}.geojson",
                    )
                    return
            self._send_json({"error": f"unknown route {route}"}, 404)
        except KeyError as exc:
            self._send_json({"error": str(exc)}, 404)
        except (ValueError, DemUnavailable) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover - surfaced in the UI
            traceback.print_exc()
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        route = parsed.path
        try:
            parts = route.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["api", "sites"] and parts[3] == "scan":
                # Raw binary upload: phone scans are far too large for JSON/base64.
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > MAX_SCAN_BYTES:
                    raise ValueError(f"scan upload must be between 1 byte and {MAX_SCAN_BYTES // 2**20} MB")
                filename = (parse_qs(parsed.query).get("filename") or ["scan.glb"])[0]
                self._send_json(self.terra.save_scan_upload(int(parts[2]), filename, self.rfile, length), 201)
                return
            payload = self._read_json()
            if len(parts) > 3 and parts[1] == "projects" and parts[3] == "detect":
                with _state_lock:
                    if self._terra("POST", route, parse_qs(parsed.query), payload):
                        return
            elif self._terra("POST", route, parse_qs(parsed.query), payload):
                return
            if route == "/api/projects":
                self._send_json(self.api.create_project(payload), 201)
                return
            if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
                project_id = int(parts[2])
                tail = parts[3] if len(parts) > 3 else ""
                if tail == "detect":
                    with _state_lock:
                        self._send_json(self.api.detect(project_id, payload))
                    return
                if tail == "import":
                    self._send_json(self.api.import_file(project_id, payload))
                    return
                if tail == "rename":
                    self.api.store.rename_project(project_id, payload.get("name", ""))
                    self._send_json(self.api.project(project_id))
                    return
                if tail == "delete":
                    self._send_json(self.api.delete_project(project_id))
                    return
            if len(parts) >= 4 and parts[0] == "api" and parts[1] == "candidates":
                candidate_id = int(parts[2])
                if parts[3] == "review":
                    self._send_json(self.api.review(candidate_id, payload))
                    return
                if parts[3] == "image":
                    self._send_json(self.api.upload_image(candidate_id, payload))
                    return
            self._send_json({"error": f"unknown route {route}"}, 404)
        except KeyError as exc:
            self._send_json({"error": str(exc)}, 404)
        except (ValueError, DemUnavailable) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover - surfaced in the UI
            traceback.print_exc()
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_DELETE(self) -> None:  # noqa: N802
        parts = urlparse(self.path).path.strip("/").split("/")
        try:
            if self._terra("DELETE", urlparse(self.path).path, {}, {}):
                return
            if len(parts) == 3 and parts[0] == "api" and parts[1] == "projects":
                self._send_json(self.api.delete_project(int(parts[2])))
                return
            self._send_json({"error": "unknown route"}, 404)
        except KeyError as exc:
            self._send_json({"error": str(exc)}, 404)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, 400)


def build_server(host: str, port: int, data_root: Path) -> ThreadingHTTPServer:
    store = LeadStore(data_root)
    api = Api(store)
    terra = TerraApi(api, TerraStore(data_root))
    handler = type("BoundHandler", (Handler,), {"api": api, "terra": terra})
    return ThreadingHTTPServer((host, port), handler)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Terra LiDAR Lead Review prototype server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--data-root",
        default=str(REPO_ROOT / "data" / "private" / "lead-review"),
        help="where the SQLite database, elevation cache and uploads live",
    )
    args = parser.parse_args(argv)
    httpd = build_server(args.host, args.port, Path(args.data_root))
    print("Terra LiDAR Lead Review (prototype)")
    print(f"  data:  {Path(args.data_root).resolve()}")
    print(f"  open:  http://{args.host}:{args.port}/")
    print("  Candidates are leads for human review, not verified caves.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
