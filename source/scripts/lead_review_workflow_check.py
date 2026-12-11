"""Exercise the whole lead-review customer workflow against a live server.

This is the BUS 3221 completion test, run headlessly:

  1. define a property boundary        6. add a note
  2. generate candidate pins           7. attach an image
  3. review at least ten candidates    8. restart and prove reviews persist
  4. reject some                       9. show ranked accepted leads
  5. prioritise some                  10. export accepted leads as GPX

By default it starts its own server on a scratch database, so it never touches
the operator's real projects.

    python scripts/lead_review_workflow_check.py                 # live USGS 3DEP
    python scripts/lead_review_workflow_check.py --demo-data     # bundled demo DEM, offline
"""

from __future__ import annotations

import argparse
import base64
import json
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "apps" / "lead_review"))

import server as lead_server  # noqa: E402

# A block of public Texas Hill Country terrain. Not a cave location.
TEST_BOUNDARY = [
    [-98.3140, 30.1962],
    [-98.2868, 30.1958],
    [-98.2862, 30.2140],
    [-98.2980, 30.2188],
    [-98.3138, 30.2150],
]

PASS = "PASS"
FAIL = "FAIL"
results: list[tuple[str, str, str]] = []


def check(step: str, ok: bool, detail: str = "") -> bool:
    results.append((PASS if ok else FAIL, step, detail))
    print(f"  [{PASS if ok else FAIL}] {step}" + (f" - {detail}" if detail else ""))
    return ok


def request(base: str, path: str, payload=None, raw=False):
    url = f"{base}{path}"
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=300) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{path} failed: {exc.read().decode('utf-8', 'replace')[:300]}") from exc
    return body if raw else json.loads(body.decode())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--demo-data", action="store_true", help="use the bundled demo DEM, no network")
    parser.add_argument("--keep", action="store_true", help="keep the scratch data directory")
    args = parser.parse_args(argv)

    data_root = Path(tempfile.mkdtemp(prefix="lead-review-check-"))
    base = f"http://127.0.0.1:{args.port}"
    httpd = lead_server.build_server("127.0.0.1", args.port, data_root)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    print(f"server on {base}, scratch data in {data_root}\n")

    try:
        started = time.time()
        config = request(base, "/api/config")
        check("server answers /api/config", "tile_templates" in config)
        check(
            "score is described as a ranking, not a cave probability",
            "not a cave probability" in config["disclaimer"],
        )

        # 1. property boundary
        if args.demo_data:
            payload = request(base, "/api/demo")
            project_id = payload["project"]["id"]
            check("1. demo property loaded (demo data, clearly labelled)",
                  payload["project"]["is_demo"] and "DEMO" in payload["project"]["name"])
        else:
            payload = request(base, "/api/projects",
                              {"name": "Workflow check parcel", "boundary": TEST_BOUNDARY})
            project_id = payload["project"]["id"]
            check("1. property boundary defined",
                  payload["project"]["area_m2"] > 1e6,
                  f"{payload['project']['area_m2'] / 1e6:.2f} km2")

            # 2. candidates from live USGS 3DEP
            payload = request(base, f"/api/projects/{project_id}/detect",
                              {"cell_m": 3.0, "min_depth_m": 0.4})
            detection = payload["detection"]
            check("2. candidates generated from USGS 3DEP elevation",
                  detection["candidates"] > 0,
                  f"{detection['candidates']} candidates, DEM "
                  f"{detection['dem_shape'][0]}x{detection['dem_shape'][1]} @ {detection['cell_m']} m, "
                  f"relief {detection['elevation']['relief_m']:.1f} m")

        candidates = payload["candidates"]
        check("2b. at least ten candidates available to review", len(candidates) >= 10,
              f"{len(candidates)} candidates")

        # 3-5. review ten: reject some, prioritise some
        reviewed, rejected, prioritised = 0, 0, 0
        for index, candidate in enumerate(candidates[:10]):
            if index % 3 == 0:
                request(base, f"/api/candidates/{candidate['id']}/review", {"status": "rejected"})
                rejected += 1
            else:
                request(base, f"/api/candidates/{candidate['id']}/review",
                        {"priority": 1 + (index % 5)})
                prioritised += 1
            reviewed += 1
        check("3. reviewed at least ten candidates", reviewed >= 10, f"{reviewed} reviewed")
        check("4. rejected some", rejected >= 1, f"{rejected} rejected")
        check("5. assigned human priority to some", prioritised >= 1, f"{prioritised} prioritised")

        # 6. note
        note = "Bedrock rim, cool air on the north side. Ask the landowner before entering."
        noted = request(base, f"/api/candidates/{candidates[1]['id']}/review", {"notes": note})
        check("6. note saved", noted["candidate"]["notes"] == note)

        # 7. image
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0 workflow check image \xff\xd9").decode()
        uploaded = request(base, f"/api/candidates/{candidates[1]['id']}/image",
                           {"filename": "lead.jpg", "data_base64": jpeg})
        image_name = uploaded["image_path"]
        served = request(base, f"/uploads/{image_name}", raw=True)
        check("7. image attached and served back", bool(image_name) and served.startswith(b"\xff\xd8"),
              image_name)

        summary_before = request(base, f"/api/projects/{project_id}")["summary"]

        # 8. restart the server on the same data directory
        httpd.shutdown()
        httpd.server_close()
        httpd = lead_server.build_server("127.0.0.1", args.port, data_root)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        after = request(base, f"/api/projects/{project_id}")
        check("8. reviews survive a server restart", after["summary"] == summary_before,
              f"{after['summary']['accepted']} accepted / {after['summary']['rejected']} rejected / "
              f"{after['summary']['unreviewed']} unreviewed, {after['summary']['with_notes']} notes, "
              f"{after['summary']['with_images']} photos")
        persisted_note = next(
            row for row in after["candidates"] if row["id"] == candidates[1]["id"]
        )
        check("8b. note and photo still attached after restart",
              persisted_note["notes"] == note and persisted_note["image_path"] == image_name)

        # 9. ranked accepted leads
        accepted = sorted(
            [row for row in after["candidates"] if row["status"] == "accepted"],
            key=lambda row: (row["priority"] or 9, -(row["score"] or 0)),
        )
        check("9. ranked accepted leads available", len(accepted) >= 1,
              " | ".join(f"P{row['priority']} lead {row['local_id']} score {row['score']:.0f}"
                         for row in accepted))

        # 10. GPX export
        gpx_bytes = request(base, f"/api/projects/{project_id}/export.gpx?status=accepted", raw=True)
        gpx_path = data_root / "accepted-leads.gpx"
        gpx_path.write_bytes(gpx_bytes)
        root = ET.fromstring(gpx_bytes.decode())
        waypoints = [node for node in root.iter() if node.tag.endswith("wpt")]
        names = [
            child.text for node in waypoints for child in node
            if child.tag.endswith("name")
        ]
        descriptions = " ".join(
            child.text or "" for node in waypoints for child in node if child.tag.endswith("desc")
        )
        check("10. GPX export contains every accepted lead", len(waypoints) == len(accepted),
              f"{len(waypoints)} waypoints")
        check("10b. GPX names carry the human priority",
              all(name.startswith("P") for name in names), ", ".join(names[:5]))
        check("10c. GPX descriptions carry notes and the not-a-cave caveat",
              "Bedrock rim" in descriptions and "not a confirmed cave" in descriptions)

        geojson_bytes = request(base, f"/api/projects/{project_id}/export.geojson?status=accepted", raw=True)
        check("10d. GeoJSON export also works", json.loads(geojson_bytes)["features"] != [])

        hillshade = request(base, f"/api/projects/{project_id}/hillshade.png", raw=True)
        check("extra: local hillshade image renders from the cached DEM (offline safe)",
              hillshade[:8] == b"\x89PNG\r\n\x1a\n", f"{len(hillshade) // 1024} KB")

        failures = [row for row in results if row[0] == FAIL]
        print(f"\n{len(results) - len(failures)}/{len(results)} checks passed "
              f"in {time.time() - started:.1f} s")
        print(f"GPX written to {gpx_path}")
        if failures:
            print("FAILED:", "; ".join(step for _, step, _ in failures))
        return 1 if failures else 0
    finally:
        httpd.shutdown()
        httpd.server_close()
        if args.keep:
            print(f"scratch data kept at {data_root}")
        else:
            shutil.rmtree(data_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
