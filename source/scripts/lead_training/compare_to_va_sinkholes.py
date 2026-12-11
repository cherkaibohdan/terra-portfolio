import json, sys, math, time, subprocess, tempfile, urllib.request
from shapely.geometry import shape, Point, Polygon, box
from shapely.ops import transform
PY = sys.executable
REF = json.load(open(sys.argv[1]))['features']
refs = [shape(f['geometry']) for f in REF]
W, H = 0.023, 0.018
BOXES = {
  "A west (densest)": (-79.56, 37.78), "B east": (-79.38, 37.78), "C north": (-79.40, 37.88),
  "D Lexington town": (-79.4435, 37.784), "E control": tuple(map(float, sys.argv[2].split(","))),
}
root = tempfile.mkdtemp()
srv = subprocess.Popen([PY, "apps/lead_review/server.py", "--port", "8799", "--data-root", root],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3)
def call(path, body):
    req = urllib.request.Request("http://127.0.0.1:8799" + path, json.dumps(body).encode(), method="POST")
    try: return json.load(urllib.request.urlopen(req, timeout=400))
    except urllib.error.HTTPError as e: return json.load(e)
out = {}
try:
  for name, (cx, cy) in BOXES.items():
    b = [[cx-W/2, cy-H/2], [cx+W/2, cy-H/2], [cx+W/2, cy+H/2], [cx-W/2, cy+H/2]]
    p = call("/api/projects", {"name": name, "boundary": b}); pid = p.get("id") or p["project"]["id"]
    for attempt in range(3):
        d = call(f"/api/projects/{pid}/detect", {})
        if "error" not in d: break
        time.sleep(10)
    if "error" in d: print(name, "ERROR", d["error"]); continue
    cands = d.get("candidates") or d.get("project", {}).get("candidates", [])
    k = 111320 * math.cos(math.radians(cy))
    m = lambda g: transform(lambda x, y, z=None: ((x-cx)*k, (y-cy)*110540), g)
    area = box(cx-W/2, cy-H/2, cx+W/2, cy+H/2)
    R = [m(r) for r in refs if r.representative_point().within(area)]
    C = []
    for c in cands:
        pt = m(Point(c["lon"], c["lat"]))
        ol = c.get("outline")
        try: poly = m(Polygon(ol)) if ol and len(ol) >= 3 else pt.buffer(c["width_m"]/2)
        except Exception: poly = pt.buffer(c["width_m"]/2)
        C.append((c, pt, poly.buffer(0)))
    tol = 10.0
    c_hit = [any(poly.intersects(r.buffer(tol)) for r in R) for _, _, poly in C]
    r_hit = [any(poly.intersects(r.buffer(tol)) for _, _, poly in C) for r in R]
    ranked = sorted(zip(C, c_hit), key=lambda t: -t[0][0]["score"])
    top10 = [h for _, h in ranked[:10]]
    out[name] = dict(app=len(C), mapped=len(R), app_on_mapped=sum(c_hit), mapped_found=sum(r_hit),
                     top10_on_mapped=sum(top10), cell=d.get("project", d).get("dem_cell_m"),
                     water=sum(1 for c,_,_ in C if c.get("likely_water")))
    print(name, out[name], flush=True)
finally:
    srv.terminate()
json.dump(out, open("/tmp/compare_va_result.json", "w"), indent=1)
