# Terra app

The underground exploration app: **Discover → Explore → Map → Share**, running locally and private
by default. Ian's LiDAR Lead Review (documented below) is the **Discover** view.

```bash
.venv/bin/python apps/lead_review/server.py        # macOS/Linux
.venv\Scripts\python apps\lead_review\server.py    # Windows
```

Open <http://127.0.0.1:8765/>. First run: **Home → Load sample caves** (fictional) and
**Discover → Demo data**. On the laptop (localhost) the app installs, works offline for everything
you have opened or "saved for offline", and can use GPS. A phone on the same Wi-Fi can use it with
`--host 0.0.0.0`, but browsers only allow GPS, offline mode and install over HTTPS, so phone field
use needs the app hosted with a real certificate — the next deployment step.

| View | What it does |
|---|---|
| Home | Who is underground, call-out countdowns, upcoming trips with flood-watch chips, recent caves, lead projects |
| Caves | Searchable cave book and map; access levels, hazards, gear and rigging, photos, nearby caves, printable sheet |
| Cave → Survey | Import Survex `.svx` / Compass `.dat` / CSV, or type the survey book in; loop closure, plan and profile with LRUD walls, map overlay, KML/GPX export; tap the station you are at for the route out |
| Cave → Scans | Upload a phone LiDAR mesh (`.glb/.obj/.ply/.stl`); the cavemap engine drafts an editable plan in about a minute |
| Cave → Weather | NWS rain forecast and flood-watch level for caves marked water / flood / sump |
| Trips | Plan with a call-out time and surface contact; live countdown, overdue alerts and notifications, copyable surface-watch message, trip reports |
| Discover | LiDAR depression leads with aerial photo, road and mapped-water hints, bulk reject, field results, GPS distance to lead, save for offline, Gaia KMZ import, known-cave check, review-time stats, save lead as cave, **Sinkhole model (beta)** ranking (v2, trained on the Kentucky LiDAR sinkhole map; docs/31) |
| Logbook / Share | Totals and records; cave packs with location fuzzing (sensitive caves never better than 1 km) |

Data lives in `data/private/lead-review/` (git-ignored): one SQLite file plus photos, surveys and
scan drafts. Tests: `.venv/bin/python -m pytest`. Code: `src/cavemap/terra/` (caves, trips,
surveys, weather) and `src/cavemap/leads/` (detector, DEM, context, Gaia import), API in
`apps/lead_review/terra_api.py`.

---

# Discover: LiDAR Lead Review

A private working tool for finding **candidate cave-entrance leads** on a property from public
LiDAR terrain, reviewing them one at a time, and exporting the ones worth walking to as GPX for
Gaia GPS.

> **Candidate depressions are leads for human review, not verified cave locations.**
> The algorithm score ranks leads so the operator looks at the most promising first. It is not a
> probability that a cave is there. Most closed depressions in a DEM are stock ponds, quarry
> scrapes, road ditches, plough marks or artifacts of the elevation data.

Built for Ryan, a Texas caver who today scrolls manually through 3DEP hillshade looking for
sinkholes and drops pins in Gaia. His workflow is:
**property boundary → LiDAR depressions → review one at a time → reject or rank → field-check list.**

---

## How to run it

```bash
# once: Python 3.10+ with numpy, scipy, scikit-image, tifffile
python -m venv .venv
.venv/Scripts/python -m pip install numpy scipy scikit-image tifffile pytest   # Windows
# .venv/bin/python -m pip install numpy scipy scikit-image tifffile pytest     # macOS/Linux

.venv/Scripts/python apps/lead_review/server.py
```

Then open **<http://127.0.0.1:8765/>**.

Options: `--port 8765`, `--host 127.0.0.1`, `--data-root <path>`.

### Tests

```bash
.venv/Scripts/python -m pytest tests/test_leads_store.py tests/test_leads_exchange.py \
    tests/test_leads_depressions.py tests/test_leads_api.py -q
```

`tests/test_leads_api.py` runs the whole customer workflow offline against a synthetic DEM.

### Whole-workflow check (the course completion test)

```bash
.venv/Scripts/python scripts/lead_review_workflow_check.py              # live USGS 3DEP
.venv/Scripts/python scripts/lead_review_workflow_check.py --demo-data  # bundled DEM, no network
```

It starts its own server on a scratch database and checks all ten steps: boundary, candidates,
ten reviews, rejections, priorities, a note, an image, restart-persistence, the ranked accepted
list, and the GPX export.

---

## The customer workflow

1. **Open a map.** Base layers: USGS 3DEP multidirectional hillshade, 3DEP slope, USGS topo,
   OpenStreetMap.
2. **Define a property.** *Draw property boundary* clicks corners on the map, or
   *Import boundary / GPX* takes a GeoJSON polygon or a GPX track (a fence line walked with a GPS).
3. **Find depressions.** The server requests a bare-earth elevation grid for the property from
   USGS 3DEP and runs the detector. Settings for cell size, minimum depth and area sit under
   *Detector settings*.
4. **Review one at a time.** For each candidate: a terrain close-up rendered from the DEM,
   depth / area / width / algorithm score, a large **Reject**, **priority 1–5**, a notes box, and
   an image attachment. Keys: `1`–`5` priority, `R` reject, `U` back to unreviewed, `←`/`→` move,
   `Enter` next. *Step through unreviewed only* skips what is already decided.
5. **Candidate list.** Sort by algorithm score, human priority, depth, or unreviewed-first; filter
   by status; click a row to zoom the map to that pin.
6. **Export.** Accepted leads as GPX (for Gaia) or GeoJSON, and a ranked accepted list on screen.

Setting a priority marks a candidate accepted. Rejecting clears its priority. Every change is
written to SQLite immediately, so a refresh, a server restart or a reboot loses nothing.

---

## Architecture

```
apps/lead_review/server.py        stdlib HTTP server + JSON API (no framework)
apps/lead_review/static/          Leaflet 1.9.4 (vendored), one HTML/CSS/JS file each, no build step
apps/lead_review/demo/            bundled sample DEM + demo property definition
src/cavemap/leads/geo.py          bbox, local metric scale, point-in-polygon, areas
src/cavemap/leads/dem.py          USGS 3DEP fetch, GeoTIFF decode, hillshade and candidate chips
src/cavemap/leads/depressions.py  sink fill, depression measurement, scoring
src/cavemap/leads/store.py        SQLite: projects, candidates, review decisions, uploads
src/cavemap/leads/exchange.py     GPX and GeoJSON import/export
scripts/build_lead_review_demo.py rebuilds the bundled demo dataset from 3DEP
scripts/lead_review_workflow_check.py  headless end-to-end workflow test
data/private/lead-review/         SQLite db, elevation cache, uploaded photos (git-ignored)
```

The detection library sits in `src/cavemap/leads/` so it is importable and testable with the
project's existing pytest setup; the app in `apps/lead_review/` is only the server and the UI.
Nothing in the existing mapping pipeline was changed.

**Why so plain:** one operator, one machine, one evening. No accounts, no framework, no build
step, no external service, and Leaflet is vendored so the tool works without a CDN.

---

## How USGS 3DEP is used

Public ImageServer, no API key:

```
https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer
```

* **Elevation for detection** — `exportImage` with `format=tiff&pixelType=F32`, the property
  bounding box buffered by 60 m (so depressions near the fence keep their rim), `bboxSR=4326`,
  and pixel counts chosen so a cell is square on the ground. The response is a float32 GeoTIFF of
  real metres, decoded with `tifffile`. Requested cell size defaults to 3 m and is capped at
  1000 px per side, so a large ranch is delivered at a coarser cell; the actual cell size is shown
  in the status bar and stored with the project.
* **Hillshade in the browser** — the same `exportImage` endpoint with
  `renderingRule={"rasterFunction":"Hillshade Multidirectional"}` (or `Slope Map`), wired into
  Leaflet as a tile layer that asks for each tile's Web Mercator box. The published function names
  were read from `.../ImageServer/rasterFunctionInfos?f=json`.
* **Offline fallback** — every downloaded grid is cached as `.npz` under `data/private/`, and the
  app also renders its own multidirectional hillshade from that cached grid as a map overlay and
  as the per-candidate close-up. With the cache in place the review workflow runs with no network
  at all.

3DEP is 1 m where a county has been flown at that resolution and 1/3 arc-second (~10 m) otherwise.
The service resamples to whatever grid is requested, so asking for 1 m cells does not create detail
that was never surveyed.

---

## How the depression detector works

No machine learning. Five transparent steps, in `src/cavemap/leads/depressions.py`:

1. **Sink fill.** Grey-scale morphological reconstruction by erosion — the standard hydrological
   fill — raises every closed hollow to its spill point.
2. **Depth.** `depth = filled − DEM`. A positive value means the cell sits *below the lowest escape
   route out of its hollow*, which is a genuine closed-depression depth rather than a smoothing
   residual.
3. **Group.** Cells deeper than `depth_threshold_m` (default 0.25 m) are labelled into 8-connected
   components, and each component is measured: maximum depth, mean depth, ground area,
   equivalent-circle width, compactness (how round versus how ditch-like), and depth ÷ width.
4. **Filter.** Drop anything shallower than `min_depth_m` (default 0.6 m in the app, 0.4 m in the
   demo), smaller than `min_area_m2`, larger than `max_area_m2` (default 4 ha — bigger is a valley
   or a reservoir), or touching the raster edge, where the spill point is unknown. Then clip to the
   property polygon.
5. **Rank and pin.** Score, sort, number, and place one pin at the deepest cell of each depression.

### What the score means

A 0–100 **ranking** made of four published parts, shown in the UI for every candidate:

| Part | Max | Reasoning |
|------|-----|-----------|
| depth | 40 | Deeper closed depressions are worth walking to; saturates at 5 m |
| shape | 25 | Round hollows score above long ditches and plough lines |
| size | 20 | Entrance-scale footprint, 50–2000 m², tapering outside that |
| steepness | 15 | depth ÷ width; a steep-sided pit beats a shallow dish |

The weights are **judgement, not fitted parameters**: nobody has yet given us a list of
confirmed entrances and confirmed non-entrances on a property, so there is nothing to fit or
validate against. This is exactly what Ryan's first review session produces — the human priority
column is the label we would need. The score is kept strictly separate from that human priority in
the data model, the UI, and both export formats.

---

## Limitations, honestly

* **Unvalidated.** No candidate has been checked in the field. We do not know the hit rate, and we
  do not know how many real entrances the detector misses. Both numbers require Ryan's ground
  truth.
* **Most candidates are not caves.** Stock tanks, quarries, road cuts, erosion hollows and DEM
  artifacts all produce closed depressions. The tool's value is triage speed, not certainty.
* **A cave entrance need not be a depression.** Cliff-face, bluff, and sidehill entrances have no
  closed depression at all and this method cannot see them.
* **Resolution.** At 1/3 arc-second (~10 m) coverage, a 5 m sink is one or two cells; small
  entrances will be missed. Coverage and resolution vary by county.
* **Vegetation and bare-earth classification.** 3DEP's bare-earth product already has vegetation
  removed, imperfectly; dense cedar can leave artifacts.
* **Large properties.** A big ranch is delivered at a coarser cell because of the pixel cap. For
  fine work, split the ranch into a few properties and run each at 1–2 m.
* **Single user, no auth.** The server binds to 127.0.0.1 and has no accounts. Do not expose it.
* **Priority is not reordered.** Two candidates can share priority 1; ties break on algorithm score.

## Privacy

Property boundaries, candidate coordinates, notes and photos are private customer data. They live
only in `data/private/lead-review/`, which is git-ignored, and are never published. The bundled
demo uses one arbitrary public 3DEP tile in the Texas Hill Country, is clearly labelled DEMO in the
UI, and contains no cave location and no customer property.

## Importing Ryan's existing Gaia pins

When Ryan sends a GPX export of his current pins, open his property and use
*Import boundary / GPX*. Waypoints are added as candidates with `origin = import`, keeping name,
description (as notes) and — if the file came from us — priority and status. GeoJSON point files
work the same way. A GPX **track** or a GeoJSON **polygon** is treated as a property boundary
instead. Our own GPX export round-trips: priority, status, algorithm score and depth ride in a
`terra:` extension block that Gaia ignores, while the human-readable name
(`P1 Lead 007`) and description carry the same facts for Gaia's own display.
