"""Export the isolated, guest-visible Terra map to a static directory."""
import argparse
import ast
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import urllib.parse

from filter_crossings import filter_crossings
from build_overview import build_overview
from austin_field_records import public_observations

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "terra-sales-integration-20261028/apps/public_explore"
INPUT = HERE.parent / "terra-map-preview-dec1/public-phone"
OUT = HERE.parent / "terra-dec-stable-site/dist"
ASSETS = ("site_groups.js", "app.js", "catalog.js", "tile_recovery.js", "karst_layers.js", "waypoints.js",
          "source_areas.js", "account_actions.js", "style.css", "source_areas.css", "account_actions.css")
DATA = OUT / "data"


def save(name, obj):
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    (DATA / (name + ".bin")).write_bytes(gzip.compress(raw, compresslevel=7, mtime=0))


def connect(name):
    wal = Path(str(INPUT / name) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("Export a checkpointed guest snapshot so all published records are present")
    db = sqlite3.connect((INPUT / name).as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return db


def fields(record, keys):
    return {k: record[k] for k in keys.split() if k in record.keys()}


def guest_data():
    with connect("terra.sqlite3") as db:
        for table, cond in (("notes", "shared=1"), ("files", "shared=1"), ("evidence_observations", "status='public'")):
            if db.execute(f"SELECT 1 FROM {table} WHERE {cond} LIMIT 1").fetchone():
                raise ValueError("A new public attachment or observation needs guest serialization")
        places = []
        for r in db.execute("SELECT id,document,version,updated FROM places WHERE status='public' ORDER BY updated DESC"):
            doc = json.loads(r["document"])
            if doc["sensitive"]:
                raise ValueError("Sensitive place in guest export")
            public = fields(doc, "name region type access lat lng description rules source_url permit_url sensitive precision geometry")
            places.append(public | fields(r, "id version updated") | {"status": "public"})
        save("places", places + public_observations())
        circles, details = [], []
        for r in db.execute("SELECT id,document,version FROM evidence_sites WHERE status='public' ORDER BY created DESC,id"):
            doc = json.loads(r["document"])
            if doc["sensitive"]:
                raise ValueError("Sensitive search area in guest export")
            public = fields(doc, "name kind access lat lon radius_m summary") | {"id": r["id"], "status": "public", "owner": False}
            public.setdefault("access", "Unknown")
            circles.append(public)
            details.append(fields(doc, "uncertainty_method sensitive") | {"version": r["version"], "sources": [
                fields(source, "title url kind source_id locator") for source in doc["sources"]]})
        for i in range(0, len(circles), 500):
            save(f"circles-{i//500}", details[i:i + 500])
        save("circles", circles)
        if not circles or not places:
            raise ValueError("Guest snapshot is missing its circles or curated places")


def catalog_definitions():
    # Copy the map's source attribution, rules and image handling without starting an app or opening a writable store.
    module = ast.parse((APP / "catalog.py").read_text(encoding="utf-8"))
    namespace = {"re": re, "urllib": urllib}
    for node in module.body:
        if isinstance(node, ast.Assign) and node.targets[0].id in ("SOURCES", "RULES"):
            namespace[node.targets[0].id] = ast.literal_eval(node.value)
        if isinstance(node, ast.FunctionDef) and node.name == "media":
            exec(compile(ast.Module(body=[node], type_ignores=[]), "catalog.media", "exec"), namespace)
    return namespace


def id_bucket(value):
    code = 0
    for char in value:
        code = (code * 31 + ord(char)) & 63
    return code


def export_catalog():
    defs = catalog_definitions()
    pools = {key: {} for key in ("type","kind","region","country","access","source","retrieved","license","attribution")}

    def intern(key, value):
        pool = pools[key]
        if value not in pool:
            pool[value] = len(pool)
        return pool[value]

    with connect("catalog.sqlite3") as db:
        records = []
        source_rows = []
        for r in db.execute("SELECT source,count,by_type,retrieved,note FROM catalog_sources"):
            by_type = json.loads(r["by_type"])
            dup = by_type.pop("duplicates_merged", 0)
            source_rows.append(fields(r, "source count retrieved note") | defs["SOURCES"][r["source"]] | {"by_type": by_type, "duplicates_merged": dup})
        source_rows.sort(key=lambda s: s["priority"])
        save("sources", {"sources": source_rows, "total": sum(x["count"] for x in source_rows), "disclaimer": "Imported open data. " + defs["RULES"]})
        query = """SELECT c.rid,c.id,c.name,c.type,c.kind,c.lat,c.lng,c.country,c.region,c.access,c.source,c.place_id,
                   c.description,c.source_url,c.license,c.attribution,c.retrieved,c.extra,f.score
                   FROM catalog_underground c LEFT JOIN catalog_featured f ON f.rid=c.rid ORDER BY c.rid"""
        for r in db.execute(query):
            extra = json.loads(r["extra"] or "{}")
            image, wiki = defs["media"](extra)
            public_extra = {k: extra[k] for k in ("access_url", "same_as") if extra.get(k)}
            rec = [r["id"], r["name"], r["lat"], r["lng"], intern("type",r["type"]), intern("kind",r["kind"]),
                   intern("access", r["access"]), intern("source", r["source"]), intern("region",r["region"]), intern("country",r["country"]),
                   r["source_url"], r["description"], intern("retrieved",r["retrieved"]), intern("license",r["license"]),
                   intern("attribution",r["attribution"]), r["place_id"], r["score"], image, wiki, public_extra or None, r["rid"]]
            records.append(rec)
        if not records or len(records) != sum(source["count"] for source in source_rows):
            raise ValueError("Catalog totals disagree with public source credits")
        manifest, ids, named, highlights = [], defaultdict(dict), [], []

        def split(rows):
            west, east = min(r[3] for r in rows), max(r[3] for r in rows)
            south, north = min(r[2] for r in rows), max(r[2] for r in rows)
            if len(rows) > 3000:
                axis = 3 if east - west > north - south else 2
                rows.sort(key=lambda r: r[axis])
                mid = len(rows)//2
                split(rows[:mid])
                split(rows[mid:])
                return
            part = len(manifest)
            manifest.append([west,south,east,north,len(rows)])
            rows.sort(key=lambda r: r[0])
            save(f"map-{part}", rows)
            for pos, r in enumerate(rows):
                ids[id_bucket(r[0])][r[0]] = part
                if r[1]:
                    named.append([r[1],part,pos,r[4],r[7],r[20]])
                if r[16] is not None and r[16] >= 2:
                    highlights.append(r)

        split(records)
        for i, bucket in ids.items():
            save(f"ids-{i}", bucket)
        save("names", sorted(named))
        save("highlights", sorted(highlights, key=lambda r: (-r[16],r[20])))
        for z in range(6):
            cells = [[r["gx"], r["gy"], pools["type"][r["type"]], r["count"], r["lat_sum"], r["lng_sum"]]
                     for r in db.execute("SELECT * FROM catalog_grid WHERE zoom=?", (z,))]
            save(f"grid-{z}", cells)
        save("map-index", {"bounds": manifest, "strings": {k: list(pool) for k,pool in pools.items()}, "rules": defs["RULES"]})


def main():
    global APP, INPUT, OUT, DATA
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app-dir", type=Path, default=HERE.parent if (HERE.parent / "catalog.py").is_file() else APP)
    parser.add_argument("--public-db-dir", type=Path, required=True, help="Isolated guest snapshot containing terra.sqlite3 and catalog.sqlite3")
    parser.add_argument("--output-dir", type=Path, required=True, help="Dedicated publish directory")
    parser.add_argument("--hosted-workspace", action="store_true", help="Use the hosted private-file service")
    args = parser.parse_args()
    APP, INPUT, OUT = args.app_dir.resolve(), args.public_db_dir.resolve(), args.output_dir.resolve()
    DATA = OUT / "data"
    if OUT == INPUT or INPUT in OUT.parents or OUT in INPUT.parents or OUT == APP or OUT in APP.parents:
        parser.error("Use an output directory separate from the app and its guest database")
    if OUT.exists() and any(OUT.iterdir()):
        parser.error("Choose an empty output directory so the release contains only this snapshot")
    DATA.mkdir(parents=True, exist_ok=True)
    for file in ASSETS:
        shutil.copyfile(APP / "static" / file, OUT / file)
    shutil.copytree(APP / "static/vendor", OUT / "vendor", dirs_exist_ok=True)
    html = (APP / "static/index.html").read_text(encoding="utf-8")
    if args.hosted_workspace:
        html = html.replace('<html lang="en">', '<html lang="en" data-hosted="true">')
        html = re.sub(r'<nav>.*?</nav>', '<nav><a href="#/">Map</a></nav>', html, count=1, flags=re.S)
        html = html.replace('</head>', '<link rel="stylesheet" href="hosted-workspace.css">\n'
                            '<script src="hosted-workspace.js" defer></script></head>')
        html = html.replace('aria-label="Terra home"', 'aria-label="Terra map"')
        html = re.sub(r'Map providers receive your IP and map area\. Private records stay on\s+[^<]+', 'Map providers receive your IP and map area. Pins are private unless you publish them.\n      ', html)
        html = html.replace('<a href="/join.html?campaign=terra-beta">Feedback</a>', '')
        for asset in ("hosted-workspace.js", "hosted-workspace.css"):
            shutil.copyfile(HERE / asset, OUT / asset)
    else:
        html = html.replace('<a href="#/saved">Saved</a>', '')
    for asset in ("austin_caves_data.js", "austin_caves.js"):
        shutil.copyfile(HERE / asset, OUT / asset)
    html = html.replace("</head>", '<script src="austin_caves_data.js" defer></script><script src="austin_caves.js" defer></script></head>')
    html = html.replace('<script src="app.js"', '<script src="static-guest.js" defer></script>\n    <script src="app.js"')
    html = html.replace("</head>", '<link rel="stylesheet" href="demo.css"></head>')
    (OUT / "demo.css").write_text('header nav a:not([href="#/"]),header #account,header #add-place{display:none}header nav span{align-self:center;opacity:.7}\n@media (max-width:720px){html[data-hosted] header nav:has(> a:only-child[href=\"#/\"]){display:none}}\n', encoding="utf-8")
    app_script = (OUT / "app.js").read_text(encoding="utf-8")
    # The old read-only guest wrapper left a working login form visible from detail controls.
    replacement = ('window.TerraWorkspace?.openAccount();' if args.hosted_workspace else
                   'message("This shared map is read-only.");')
    app_script = app_script.replace('$("auth").showModal();', replacement)
    (OUT / "app.js").write_text(app_script, encoding="utf-8")
    shutil.copyfile(HERE / "static-guest.js", OUT / "static-guest.js")
    # A refreshed map must load matching scripts, including on a previously visited device.
    def version_asset(match):
        attribute, filename = match.groups()
        digest = hashlib.sha256((OUT / filename).read_bytes()).hexdigest()[:12]
        return f'{attribute}="{filename}?v={digest}"'

    html = re.sub(r'(src|href)="([\w/-]+\.(?:js|css))"', version_asset, html)
    guest_data()
    export_catalog()
    filter_crossings(DATA)
    overview = build_overview(DATA)
    html = html.replace('<script src="static-guest.js?', f'<script data-overview-file="{overview}" src="static-guest.js?')
    (OUT / "index.html").write_text(html, encoding="utf-8")
    payload = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"{payload:,} bytes including all assets")


if __name__ == "__main__":
    main()
