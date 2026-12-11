import argparse
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

parser = argparse.ArgumentParser(description="Capture public guest responses for the static map comparison")
parser.add_argument("--origin", default="http://127.0.0.1:18783")
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
root = args.origin.rstrip("/") + "/api/"
cases = {}

def read(path):
    with urlopen(root + path, timeout=15) as response:
        return json.load(response)

for name, box, zoom, kind in (
    ("world", "-180,-90,180,90",2,""),
    ("world caves", "-180,-85,180,85",3,"Cave"),
    ("US", "-127,25,-63,50",4,""),
    ("Europe", "-12,32,35,62",5,""),
    ("Pennsylvania", "-78.2,39.3,-74.8,42.3",7,""),
    ("Austin", "-98.1,30.0,-97.3,30.65",10,""),
    ("Kentucky", "-86.2,37.1,-86.01,37.25",12,"Cave"),
    ("France", "5.0,44.9,5.5,45.4",10,""),
    ("ocean", "-140,0,-135,5",7,"")):
    params = urlencode(dict(bbox=box,zoom=zoom,types=kind))
    for endpoint in ("catalog?", "catalog/featured?"):
        path = endpoint + params
        result = read(path)
        cases[path] = {"total": result["total"], "ids": [r["id"] for r in result.get("items",[])],
                       "clusters": len(result.get("clusters",[]))}
for q in ("Mammoth cave","Carlsbad","Turbotville","Aven","Eisriesenwelt","Blue Ridge Tunnel","café","Mont"):
    path = "catalog?" + urlencode(dict(q=q))
    cases[path] = {"search":[x["id"] for x in read(path)["items"]]}
for path in ("places","catalog/sources","evidence-sites/e7ad663a83a1dd4f6967252b",
             "catalog/osm%3Anode%2F8349784316","catalog/usmin%3A1","places/mammoth-cave"):
    cases[path] = {"detail": read(path)}
circle_ids = set()
offset = 0
while offset is not None:
    page = read("evidence-sites?compact=true&offset=" + str(offset))
    for circle in page["sites"]:
        if circle["id"] in circle_ids:
            raise ValueError("Duplicate public circle in guest pagination")
        circle_ids.add(circle["id"])
    offset = page["next_offset"]
args.out.write_text(json.dumps({"routes":cases, "public_circle_ids":sorted(circle_ids)},ensure_ascii=True),encoding="utf-8")
