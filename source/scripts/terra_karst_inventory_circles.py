"""Build source-linked planning circles from bounded public geological inventories.

This command writes review files only. It does not open Terra's account database,
publish sites, infer permission to enter, or treat the map's 250 m display floor
as measured location uncertainty. Raw downloads belong outside the repository.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys
import unicodedata
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "public_explore"))
from catalog_import import itm_to_wgs84, lambert2e_to_wgs84  # noqa: E402

GSI_LAYER = ("https://gsi.geodata.gov.ie/server/rest/services/Groundwater/"
             "IE_GSI_Karst_Datasets_40K_IE32_ITM/MapServer/0")
GSI_ITEM = "https://www.arcgis.com/sharing/rest/content/items/b945bec49b9f4a30b3288a341e312c8c?f=pjson"
GSI_QUERY = GSI_LAYER + "/query?" + urllib.parse.urlencode({
    "where": "KARST_TYPE='Cave'", "outFields": "*", "outSR": 4326,
    "returnGeometry": "false", "f": "pjson", "resultRecordCount": 2000,
})
GSI_ATTRIBUTION = ("Contains Irish Public Sector Data (Geological Survey Ireland) licensed "
                   "under a Creative Commons Attribution 4.0 International (CC BY 4.0) licence")
BRGM_CSV = "https://www.georisques.gouv.fr/webappReport/ws/cavites/departements/{}/fiches.csv"
BRGM_REPORT = "https://fiches-risques.brgm.fr/georisques/cavite/{}"
BRGM_TERMS = "https://www.georisques.gouv.fr/cgu"
DEFAULT_DEPARTMENTS = ("07", "12", "24", "25", "46")
MIN_PUBLIC_RADIUS = 250
MAX_RADIUS = 50000
MAX_DOWNLOAD_BYTES = 20_000_000


def normalized(value):
    return unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().strip().lower()


def positive_precision(value):
    """Zero, missing values, infinity and prose are unknown, never exactness."""
    if isinstance(value, bool):
        return None
    value = str(value or "").strip().replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d+)?", value):
        return None
    result = float(value)
    return result if math.isfinite(result) and 0 < result <= MAX_RADIUS else None


def gsi_precision(value):
    match = re.fullmatch(r"to within\s+(\d+(?:\.\d+)?)\s*m", str(value or "").strip(), re.I)
    return positive_precision(match[1]) if match else None


def planning_circle(lat, lon, precision, source_field):
    if (type(lat) not in (int, float) or not math.isfinite(lat) or abs(lat) > 85 or
            type(lon) not in (int, float) or not math.isfinite(lon) or abs(lon) > 180):
        raise ValueError("Invalid inventory coordinates")
    if positive_precision(precision) is None:
        raise ValueError("A positive, bounded source precision is required")
    radius = max(MIN_PUBLIC_RADIUS, math.ceil(precision / 50) * 50)
    if radius > MAX_RADIUS:
        raise ValueError("Source precision exceeds the public circle limit")
    method = f"{source_field}; reported location precision {precision:g} m. "
    if precision < MIN_PUBLIC_RADIUS:
        method += "The 250 m radius is Terra's chosen public planning floor, not the source's measured error. "
    else:
        method += f"Radius uses the reported precision, rounded up to 50 m ({radius:g} m). "
    method += "This is a planning area, not a confidence interval or a verified entrance."
    return {"lat": round(lat, 7), "lon": round(lon, 7), "radius_m": radius, "uncertainty_method": method}


def gsi_circle(feature, retrieved):
    p = feature.get("attributes") or feature.get("properties") or {}
    if p.get("KARST_TYPE") != "Cave":
        return None, "not_cave"
    precision = gsi_precision(p.get("XYACCURACY"))
    if precision is None:
        return None, "unknown_or_unbounded_precision"
    identifier = str(p.get("KARST40KID") or "").strip()
    oid = p.get("OBJECTID")
    if not identifier or type(oid) is not int:
        return None, "missing_identifier"
    try:
        x, y = float(p["X_ITM"]), float(p["Y_ITM"])
        if not (400000 <= x <= 800000 and 500000 <= y <= 1000000):
            return None, "invalid_coordinates"
        lat, lon = itm_to_wgs84(x, y)
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, "invalid_coordinates"
    county = str(p.get("COUNTY") or "Ireland").strip()
    name = str(p.get("KARST_NAME") or "Cave").strip()
    short_id = identifier.rsplit("_", 1)[-1]
    source = {
        "title": f"Geological Survey Ireland · {short_id}",
        "url": GSI_LAYER + "/query?" + urllib.parse.urlencode({
            "objectIds": oid, "outFields": "*", "returnGeometry": "false", "f": "pjson"}),
        "kind": "government", "source_id": identifier,
        "locator": f"Karst Landforms · {county} · {identifier}; retrieved {retrieved}",
        "excerpt": f"KARST_TYPE=Cave; XYACCURACY={p['XYACCURACY']}. " + GSI_ATTRIBUTION,
    }
    circle = {"name": f"{name[:80]} · {county[:25]} · GSI {short_id}", "kind": "Cave", "access": "Unknown",
              **planning_circle(lat, lon, precision, f"GSI XYACCURACY: {p['XYACCURACY']}"),
              "summary": f"GSI cave record in {county}. Access information is not provided by this inventory.",
              "sensitive": False,
              "sources": [source, {"title": "GSI dataset and CC BY 4.0 attribution", "url": GSI_ITEM,
                                      "kind": "government", "source_id": "gsi-karst-license",
                                      "locator": GSI_ATTRIBUTION, "excerpt": ""}]}
    return circle, None


def brgm_circle(row, department, retrieved, minimum_precision=250):
    if normalized(row.get("confidentialite")) != "public":
        return None, "not_public"
    # French 'cave' denotes a cellar. Only 'naturelle' denotes a natural cavity.
    if normalized(row.get("typeCavite")) != "naturelle":
        return None, "not_natural_cave"
    position = normalized(row.get("positionnement"))
    if "centroid" in position:
        return None, "commune_centroid"
    if position not in ("precis", "approche", "imprecis"):
        return None, "unknown_positioning"
    precision = positive_precision(row.get("precisionXY"))
    if precision is None:
        return None, "unknown_or_unbounded_precision"
    if precision < minimum_precision:
        return None, "below_requested_precision"
    identifier = str(row.get("numCavite") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,60}", identifier):
        return None, "missing_identifier"
    try:
        x, y = float(row["xouvl2e"]), float(row["youvl2e"])
        if not (0 < x < 1300000 and 1500000 < y < 3000000):
            return None, "invalid_coordinates"
        lat, lon = lambert2e_to_wgs84(x, y)
        if not (41 <= lat <= 52 and -6 <= lon <= 10):
            return None, "invalid_coordinates"
    except (ValueError, TypeError, KeyError, OverflowError):
        return None, "invalid_coordinates"
    closed = normalized(row.get("statut")) in ("comble", "remblaye", "detruit")
    access = "Closed" if closed else "Unknown"
    changed = str(row.get("dateMajCavite") or "unknown")
    name = str(row.get("nomCavite") or "Natural cave").replace("_", " ").strip()
    field = f"BRGM precisionXY={row['precisionXY']} m; positioning: {row['positionnement']}"
    source = {
        "title": f"BRGM · {identifier}", "url": BRGM_REPORT.format(identifier),
        "kind": "government", "source_id": f"brgm:{identifier}",
        "locator": f"BD Cavités · department {department}; record updated {changed}; retrieved {retrieved}",
        "excerpt": (f"typeCavite=naturelle; {field}; coordinate source: {row.get('sourceCoordonnees') or 'unknown'}; "
                    f"status: {row.get('statut') or 'unknown'}. BRGM / Ministère de la Transition écologique, "
                    f"Géorisques; Licence Ouverte 2.0; record updated {changed}.")[:800],
    }
    summary = f"BRGM natural-cavity record, France (department {department}). "
    summary += f"Source status: {row.get('statut')}." if closed else "Access information is not established by this inventory."
    circle = {"name": f"{name[:85]} · {identifier}", "kind": "Cave", "access": access,
              **planning_circle(lat, lon, precision, field), "summary": summary, "sensitive": False,
              "sources": [source, {"title": "BRGM / Géorisques · Licence Ouverte 2.0", "url": BRGM_TERMS,
                                      "kind": "government", "source_id": "brgm-license",
                                      "locator": f"Record updated {changed}; downloaded {retrieved}", "excerpt": ""},
                          {"title": f"Department {department} source CSV", "url": BRGM_CSV.format(department),
                           "kind": "government", "source_id": identifier,
                           "locator": f"CSV row numCavite={identifier}", "excerpt": ""}]}
    return circle, None


def decode_csv(raw):
    # The service declares UTF-8 but some exports contain Windows-1252 bytes.
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig"
    except UnicodeDecodeError:
        return raw.decode("cp1252"), "cp1252"


def cached_download(directory, name, url, refresh=False):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.raw"
    manifest_path = directory / f"{name}.manifest.json"
    if path.exists() and manifest_path.exists() and not refresh:
        raw = path.read_bytes()
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if hashlib.sha256(raw).hexdigest() != manifest["sha256"]:
            raise ValueError(f"Cached {name} does not match its evidence hash")
        return raw, manifest
    request = urllib.request.Request(url, headers={"User-Agent": "TerraResearch/0.1 (public geological inventory audit)"})
    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read(MAX_DOWNLOAD_BYTES + 1)
        manifest = {"url": url, "resolved_url": response.url, "status": response.status,
                    "content_type": response.headers.get("Content-Type")}
    if len(raw) > MAX_DOWNLOAD_BYTES:
        raise ValueError(f"{name} exceeds the 20 MB response budget")
    manifest.update({"retrieved_at": datetime.now(timezone.utc).isoformat(), "bytes": len(raw),
                     "sha256": hashlib.sha256(raw).hexdigest()})
    path.write_bytes(raw)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return raw, manifest


def build_batch(cache, *, departments=DEFAULT_DEPARTMENTS, minimum_brgm_precision=250, refresh=False):
    circles, audit_rows, files, reasons = [], [], [], Counter()
    seen_ids, centers = set(), Counter()
    coverage = {"gsi_by_county": Counter(), "brgm_by_department": Counter(), "access": Counter()}

    def collect(circle, reason, origin, identifier, location):
        if circle:
            center = (round(circle["lat"], 6), round(circle["lon"], 6))
            source_id = circle["sources"][0]["source_id"]
            if source_id in seen_ids:
                reason, circle = "duplicate_source_id", None
            else:
                seen_ids.add(source_id)
                # Distinct source IDs may describe different entrances at the
                # same rounded map position. Preserve them for source review.
                centers[center] += 1
        if circle:
            circles.append(circle)
            coverage["gsi_by_county" if origin == "gsi" else "brgm_by_department"][location] += 1
            coverage["access"][circle["access"]] += 1
        else:
            reasons[f"{origin}:{reason}"] += 1
        audit_rows.append({"source": origin, "source_id": identifier, "result": "included" if circle else reason})

    gsi_raw, gsi_manifest = cached_download(cache, "gsi", GSI_QUERY, refresh)
    item_raw, item_manifest = cached_download(cache, "gsi_item", GSI_ITEM, refresh)
    item = json.loads(item_raw)
    if "Creative Commons Attribution 4.0" not in item.get("licenseInfo", ""):
        raise ValueError("GSI reuse terms must be reviewed before building a batch")
    files.extend((gsi_manifest, item_manifest))
    data = json.loads(gsi_raw)
    if data.get("error") or data.get("exceededTransferLimit") or not isinstance(data.get("features"), list):
        raise ValueError("GSI query is incomplete or returned an API error")
    for feature in data["features"]:
        p = feature.get("attributes") or feature.get("properties") or {}
        circle, reason = gsi_circle(feature, gsi_manifest["retrieved_at"][:10])
        collect(circle, reason, "gsi", p.get("KARST40KID"), p.get("COUNTY") or "Unknown")
    terms_raw, terms_manifest = cached_download(cache, "brgm_cgu", BRGM_TERMS, refresh)
    if "Licence Ouverte V 2.0" not in terms_raw.decode("utf-8"):
        raise ValueError("Géorisques reuse terms must be reviewed before building a batch")
    files.append(terms_manifest)
    for department in departments:
        raw, manifest = cached_download(cache, f"brgm{department}", BRGM_CSV.format(department), refresh)
        text, encoding = decode_csv(raw)
        files.append({**manifest, "decoded_encoding": encoding})
        for row in csv.DictReader(io.StringIO(text), delimiter=";"):
            circle, reason = brgm_circle(row, department, manifest["retrieved_at"][:10], minimum_brgm_precision)
            collect(circle, reason, "brgm", row.get("numCavite"), department)
    names = [circle["name"].casefold() for circle in circles]
    if len(names) != len(set(names)):
        raise ValueError("Stable circle names collide; review the source identifiers")
    manifest = {"generated_at": datetime.now(timezone.utc).isoformat(), "circles": len(circles),
                "rows_examined": len(audit_rows), "excluded": dict(reasons),
                "shared_centers": sum(count - 1 for count in centers.values() if count > 1),
                "coverage": {key: dict(value) for key, value in coverage.items()},
                "policy": {"public_radius_floor_m": MIN_PUBLIC_RADIUS,
                           "minimum_brgm_reported_precision_m": minimum_brgm_precision,
                           "unknown_precision": "excluded, not converted to zero or a guessed radius",
                           "commune_centroids": "excluded; municipal boundaries not downloaded",
                           "access": "Unknown unless source explicitly records filled/destroyed status",
                           "publication": "review files only; database untouched"},
                "evidence_files": files, "record_audit": audit_rows}
    return circles, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--departments", default=",".join(DEFAULT_DEPARTMENTS))
    parser.add_argument("--minimum-brgm-precision", type=float, default=250)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.minimum_brgm_precision <= MAX_RADIUS:
        parser.error("Minimum source precision must be 1–50,000 m")
    departments = args.departments.split(",") if args.departments else []
    if len(departments) > 10 or any(not re.fullmatch(r"\d{2}|2[AB]", dep) for dep in departments):
        parser.error("Use at most ten explicit French department codes")
    # Raw inventories and candidate coordinates stay outside version control.
    if args.cache.resolve().is_relative_to(ROOT) or args.output.resolve().is_relative_to(ROOT):
        parser.error("Keep evidence caches and candidate coordinates outside the repository")
    circles, manifest = build_batch(args.cache, departments=departments,
                                   minimum_brgm_precision=args.minimum_brgm_precision, refresh=args.refresh)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(circles, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    args.output.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"circles": manifest["circles"], "rows_examined": manifest["rows_examined"],
                      "coverage": manifest["coverage"], "output": str(args.output)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
