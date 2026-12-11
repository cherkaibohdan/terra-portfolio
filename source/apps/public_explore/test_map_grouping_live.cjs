"use strict";

// Live test of the map grouping against a generated static export (the folder with
// index.html, site_groups.js, catalog.js, static-guest.js and data/*.bin).
//
//   node test_map_grouping_live.cjs <export-dir> [--no-browser] [--zooms 14,16,18]
//
// Env: PLAYWRIGHT_PATH and CHROME_BIN as for static_demo/browser.cjs.
//
// Part 1 (Node, always): checks the export's activation (index.html versions the
//   scripts that are in the folder and they are the dot-based grouping), then runs
//   the export's own site_groups.js over the whole catalog and every public survey
//   area and checks the invariants: each record in exactly one dot, no group or
//   cluster wider than its limit (no chaining), no name merged across places, alike
//   kinds only, survey areas and Terra places never absorbed by a visual cluster.
//   It prints the coverage numbers and picks real scenarios from the data.
// Part 2 (Chromium, 390x844 touch and 1366x860 desktop): for Pluto's Cave, the
//   densest generic-label mining cluster, a differently named cluster, an unlabelled
//   cluster, a lone feature and two unrelated neighbors, at several zooms, checks:
//   every dot is a small fixed size at every zoom (never a big circle, selected or
//   not), the hit target is larger and invisible, a click just outside the visible
//   dot opens the popup, the popup lists every record with its own link, a record link
//   opens that record's detail, a lone record still opens on click, the popup event
//   for other modules fires, and there are no page errors. Pluto's popup must name the
//   site, count its own records, and list the distinct sky light apart from them; its
//   detail link (#/catalog/osm%3Anode%2F410405044) is also opened cold. Dots whose hit
//   target is covered by a neighbor's (dense areas at low zoom) are reported, and must
//   be clickable at the closest zoom.
//   The export is the hosted build, so /api/workspace is answered as signed out (401).
//   Pass --zooms 14,16,18 to change the zooms.
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const zlib = require("node:zlib");
const crypto = require("node:crypto");
const {strict: assert} = require("node:assert");

const PLUTO_IDS = ["osm:node/410405044", "osm:node/410405047", "osm:node/410405051", "osm:node/410405054", "usmin:58997"];
const PLUTO_AREA = "59213aec818a816fa708b07b";
const PLUTO_SKY_LIGHT = "osm:node/468145776"; // a distinct, differently named feature on Pluto's ground
const PLUTO_DEEP_LINK = "#/catalog/" + encodeURIComponent(PLUTO_IDS[0]);
const log = (...parts) => console.log(...parts);

/* ---------- export reading (same layout as static_demo/build.py) ---------- */
function readBin(dir, name) {
  const bytes = fs.readFileSync(path.join(dir, "data", name + ".bin"));
  return JSON.parse((bytes[0] === 31 && bytes[1] === 139 ? zlib.gunzipSync(bytes) : bytes).toString("utf8"));
}
function loadCatalog(dir) {
  const index = readBin(dir, "map-index"), s = index.strings, entries = [];
  for (let part = 0; part < index.bounds.length; part++) {
    for (const r of readBin(dir, "map-" + part)) {
      const type = s.type[r[4]], kind = s.kind[r[5]], source = s.source[r[7]], fallback = kind || type;
      // The same name fallback as static-guest.js, the same entry shape as catalog.js.
      entries.push({layer: "catalog", id: r[0], rawName: r[1], name: r[1] || fallback.charAt(0).toUpperCase() + fallback.slice(1).toLowerCase(),
        lat: r[2], lng: r[3], type, kind, access: s.access[r[6]], source, label: [source.toUpperCase(), kind || type].filter(Boolean).join(" · "),
        href: "#/catalog/" + encodeURIComponent(r[0]), url: r[10] || ""});
    }
  }
  return entries;
}
function loadAreas(dir) {
  try {
    return readBin(dir, "circles").map(a => ({layer: "area", id: a.id, name: a.name, lat: a.lat, lng: a.lon, type: a.kind, radius_m: a.radius_m,
      label: "Survey area", href: "#/source/" + encodeURIComponent(a.id)}));
  } catch { return []; }
}

/* ---------- activation ---------- */
function checkActivation(dir) {
  const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");
  for (const file of ["site_groups.js", "catalog.js"]) {
    const bytes = fs.readFileSync(path.join(dir, file)), digest = crypto.createHash("sha256").update(bytes).digest("hex").slice(0, 12);
    assert.ok(html.includes(`src="${file}?v=${digest}"`), `${file}: index.html must reference ${file}?v=${digest}. Re-version the script URLs (see the activation steps).`);
  }
  const groups = fs.readFileSync(path.join(dir, "site_groups.js"), "utf8"), catalog = fs.readFileSync(path.join(dir, "catalog.js"), "utf8");
  assert.ok(groups.includes("site-hit") && groups.includes("terra:site-popup"), "site_groups.js in the export is not the fixed-size-dot version");
  assert.ok(!/radius: 11/.test(catalog), "catalog.js in the export still draws the big selected ring");
  assert.ok(html.indexOf("site_groups.js") < html.indexOf("app.js"), "site_groups.js must load before app.js");
}

/* ---------- Part 1: whole-catalog invariants ---------- */
const spanOf = (G, records) => {
  let widest = 0;
  const box = records.reduce((b, e) => ({s: Math.min(b.s, e.lat), n: Math.max(b.n, e.lat), w: Math.min(b.w, e.lng), e: Math.max(b.e, e.lng)}),
    {s: 90, n: -90, w: 180, e: -180});
  widest = G.meters({lat: box.s, lng: box.w}, {lat: box.n, lng: box.e});
  return widest;
};
function analyse(G, catalog, areas) {
  const L = G.limits, started = Date.now();
  const all = [...catalog, ...areas];
  const groups = G.groupSites(all), clusters = G.visualClusters(groups), took = Date.now() - started;
  // 1. Every record in exactly one dot.
  const flat = clusters.flat(2);
  assert.equal(flat.length, all.length, "every record appears in exactly one cluster");
  assert.equal(new Set(flat.map(e => e.layer + "\0" + e.id)).size, all.length, "no record is drawn twice");
  // 2. Same-site groups: one specific name per group, bounded width, areas only by name.
  let sameName = 0;
  for (const g of groups) {
    const keys = new Set(g.map(e => G.siteKey(e.name)).filter(Boolean));
    assert.ok(keys.size <= 1, "a site holds two different names: " + g.map(e => e.name).join(" / "));
    const points = g.filter(e => e.layer !== "area");
    if (points.length > 1) assert.ok(spanOf(G, points) <= (keys.size ? L.SITE_SPAN_M : L.UNNAMED_SPAN_M) * 1.01, "site too wide: " + g[0].name + " " + Math.round(spanOf(G, points)) + " m");
    if (g.length > 1) sameName++;
  }
  // 3. Visual clusters: alike kinds, bounded, catalog points only, areas and places apart.
  let multi = 0, clustered = 0;
  const widest = [];
  for (const c of clusters) {
    const records = c.flat();
    if (c.length === 1) continue;
    multi++;
    clustered += records.length;
    assert.ok(records.length >= L.VISUAL_MIN_RECORDS && records.length <= L.VISUAL_MAX_RECORDS, "cluster size " + records.length);
    const points = records.filter(e => e.layer !== "area"), width = spanOf(G, points), unitWidth = Math.max(...c.map(g => spanOf(G, g.filter(e => e.layer !== "area"))));
    assert.ok(width <= L.VISUAL_SPAN_M * 1.01 || width <= unitWidth * 1.01, "cluster too wide: " + Math.round(width) + " m, widest site " + Math.round(unitWidth));
    const kinds = new Set(c.map(g => {
      const counts = new Map();
      for (const e of g.filter(x => x.layer === "catalog")) counts.set(G.family(e), (counts.get(G.family(e)) || 0) + 1);
      return [...counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))[0]?.[0];
    }));
    assert.equal(kinds.size, 1, "unlike kinds share a cluster: " + [...kinds]);
    assert.ok(c.every(g => g.some(e => e.layer === "catalog")), "a cluster holds a unit with no catalog point");
    widest.push(width);
  }
  // 4. Names never merge worldwide: count names that stay several separate places.
  const byName = new Map();
  for (const g of groups) {
    const key = G.siteKey(g[0].name);
    if (key) byName.set(key, (byName.get(key) || 0) + 1);
  }
  const repeated = [...byName].filter(([, count]) => count > 1).sort((a, b) => b[1] - a[1]);
  assert.ok(repeated.length > 0 || catalog.length < 1000, "expected repeated names in a national catalog");
  const generic = catalog.filter(e => !G.siteKey(e.name)).length;
  const stats = {records: all.length, catalogRecords: catalog.length, areas: areas.length, ms: took, sameSiteGroups: sameName, visualClusters: multi,
    recordsInVisualClusters: clustered, genericNamedRecords: generic, widestClusterM: Math.round(Math.max(0, ...widest)),
    namesKeptAsSeveralSites: repeated.length, mostRepeatedNames: repeated.slice(0, 5)};
  return {groups, clusters, stats};
}
function chooseScenarios(G, catalog, clusters) {
  const byId = new Map(catalog.map(e => [e.id, e]));
  const multi = clusters.filter(c => c.length > 1 || c[0].length > 1);
  const catalogOf = c => c.flat().filter(e => e.layer === "catalog");
  const point = c => G.anchor(c.flat());
  const largest = list => list.sort((a, b) => b.flat().length - a.flat().length || (point(a).lat - point(b).lat))[0];
  const out = {};
  const pluto = byId.get(PLUTO_IDS[0]);
  if (pluto) {
    out.pluto = {name: "Pluto's Cave", lat: pluto.lat, lng: pluto.lng, ids: PLUTO_IDS.filter(id => byId.has(id))};
    // The sky light is its own place: in Pluto's visual cluster, never in Pluto's same-site group.
    const mine = clusters.find(c => c.flat().some(e => e.id === PLUTO_IDS[0])), sky = byId.get(PLUTO_SKY_LIGHT);
    assert.ok(sky && mine, "the export has Pluto's Cave and the sky light");
    const site = mine.find(g => g.some(e => e.id === PLUTO_IDS[0]));
    assert.ok(mine.flat().some(e => e.id === PLUTO_SKY_LIGHT), "the sky light joins Pluto's cluster");
    assert.ok(!site.some(e => e.id === PLUTO_SKY_LIGHT), "the sky light is not folded into Pluto's same-site group");
    assert.ok(out.pluto.ids.every(id => site.some(e => e.id === id)), "Pluto's catalog records are one site");
    out.pluto.siteSize = site.length;
    out.pluto.clusterSize = mine.flat().length;
    out.pluto.hasArea = site.some(e => e.id === PLUTO_AREA);
  }
  const dense = c => c.length > 1 && c.every(g => g.length === 1);
  const generic = largest(multi.filter(c => dense(c) && catalogOf(c).filter(e => !G.siteKey(e.name)).length >= 0.8 * c.flat().length));
  if (generic) out.generic = {name: "generic labels", ...point(generic), ids: generic.flat().map(e => e.id)};
  const keysOf = c => new Set(catalogOf(c).map(e => G.siteKey(e.name)).filter(Boolean));
  const named = largest(multi.filter(c => dense(c) && keysOf(c).size >= 3));
  if (named) out.named = {name: "differently named", ...point(named), ids: named.flat().map(e => e.id)};
  const blank = largest(multi.filter(c => dense(c) && catalogOf(c).filter(e => !e.rawName).length >= 3));
  if (blank) out.unlabelled = {name: "unlabelled", ...point(blank), ids: blank.flat().map(e => e.id)};
  // A lone named feature: nothing else within 1 km.
  const index = G.spatialIndex(catalog);
  const lone = catalog.find(e => e.rawName && G.siteKey(e.name) && index.near(e).every(o => o === e || G.meters(o, e) > 1000));
  if (lone) out.lone = {name: "lone feature", lat: lone.lat, lng: lone.lng, ids: [lone.id]};
  // Unrelated neighbors: different kinds within 60 m that stay two separate dots.
  const owner = new Map();
  clusters.forEach((c, k) => c.flat().forEach(e => owner.set(e.id, k)));
  let pair = null;
  G.nearPairs(catalog, 60, (i, j) => {
    if (!pair && G.family(catalog[i]) !== G.family(catalog[j]) && owner.get(catalog[i].id) !== owner.get(catalog[j].id) &&
        clusters[owner.get(catalog[i].id)].flat().length === 1 && clusters[owner.get(catalog[j].id)].flat().length === 1) pair = [catalog[i], catalog[j]];
  });
  if (pair) out.unrelated = {name: "unrelated neighbors", lat: (pair[0].lat + pair[1].lat) / 2, lng: (pair[0].lng + pair[1].lng) / 2, ids: pair.map(e => e.id)};
  return out;
}

/* ---------- Part 2: browser ---------- */
const mime = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".bin": "application/octet-stream"};
function serve(root) {
  const server = http.createServer((req, res) => {
    const pathname = new URL(req.url, "http://localhost").pathname;
    const file = path.resolve(root, "." + (pathname === "/" ? "/index.html" : pathname));
    if (!file.startsWith(root + path.sep)) return void res.writeHead(404).end();
    fs.readFile(file, (error, bytes) => error ? res.writeHead(404).end() : res.writeHead(200, {"Content-Type": mime[path.extname(file)] || "text/plain"}).end(bytes));
  });
  return new Promise(resolve => server.listen(0, "127.0.0.1", () => resolve(server)));
}
const snapshot = page => page.evaluate(() => {
  const rect = el => { const r = el.getBoundingClientRect(); return {w: r.width, h: r.height, x: r.left + r.width / 2, y: r.top + r.height / 2}; };
  const T = window.TerraApp, map = T.map, base = map.getContainer().getBoundingClientRect(), G = window.TerraSiteGroups;
  return {
    zoom: map.getZoom(),
    // Leaflet gives a path outside the renderer's padded view an empty outline (0 x 0); only drawn ones count.
    dots: [...document.querySelectorAll("#map path.site-dot")].map(e => ({...rect(e), stroke: Number(e.getAttribute("stroke-width"))})).filter(d => d.w > 0),
    hits: [...document.querySelectorAll("#map path.site-hit")].map(rect).filter(h => h.w > 0),
    // The light outline colour marks the opened record; nothing in it may be big.
    lights: [...document.querySelectorAll("#map path")].filter(p => p.getAttribute("stroke") === "#e6ebee").map(p => Math.max(p.getBoundingClientRect().width, p.getBoundingClientRect().height)),
    interactive: [...document.querySelectorAll("#map path.leaflet-interactive")].map(e => { const r = rect(e); return Math.max(r.w, r.h); }),
    clusters: T.sites.clusters().map(c => {
      const records = c.flat(), a = G.anchor(records), p = map.latLngToContainerPoint([a.lat, a.lng]);
      return {n: records.length, groups: c.map(g => g.length), ids: records.map(r => r.id), x: base.left + p.x, y: base.top + p.y};
    }),
  };
});
async function settle(page, id, label) {
  try {
    await page.waitForFunction(id => window.TerraApp.sites.clusters().some(c => c.flat().some(e => e.id === id)), id, {timeout: 40000});
  } catch (error) {
    throw new Error(`${label}: record ${id} never appeared on the map (a view with over 1500 records returns count clusters, so use a closer zoom)`, {cause: error});
  }
  await page.waitForTimeout(700);
}
async function goTo(page, at, zoom, id, label) {
  try {
    await page.evaluate(([lat, lng, z]) => { window.TerraApp.map.setView([lat, lng], z, {animate: false}); }, [at.lat, at.lng, zoom]);
  } catch (error) {
    const state = await page.evaluate(() => ({size: window.TerraApp.map.getSize(), hash: location.hash})).catch(() => null);
    throw new Error(`${label}: setView failed (${error.message.split("\n")[0]}); map ${JSON.stringify(state)}`, {cause: error});
  }
  await settle(page, id, label);
}
const press = (page, phone, x, y) => (phone ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
const near = (a, b, px) => Math.hypot(a.x - b.x, a.y - b.y) <= px;
// A point of this dot's hit target that the browser really delivers to it: first just outside the
// visible dot (distance `d`), then closer in, finally dead center. Null when neighbors cover it all.
const clickSpot = (page, hit, outside) => page.evaluate(({x, y, outside}) => {
  const mine = [...document.querySelectorAll("#map path.site-hit")].find(e => { const r = e.getBoundingClientRect(); return Math.hypot(r.left + r.width / 2 - x, r.top + r.height / 2 - y) <= 3; });
  for (const d of [outside, outside * 0.75, 0]) {
    for (let k = 0; k < (d ? 16 : 1); k++) {
      const a = k * Math.PI / 8, px = x + d * Math.cos(a), py = y + d * Math.sin(a);
      if (document.elementFromPoint(px, py) === mine) return {x: px, y: py, d};
    }
  }
  return null;
}, {x: hit.x, y: hit.y, outside});

// For every drawn dot: the topmost element at its exact center is its own hit target. Dots within 3 px of
// another dot cannot be told apart by any target and are counted, not asserted.
const centerSweep = (page, s) => page.evaluate(dots => {
  const hits = [...document.querySelectorAll("#map path.site-hit")].map(e => ({e, r: e.getBoundingClientRect()})).filter(h => h.r.width > 0)
    .map(h => ({e: h.e, x: h.r.left + h.r.width / 2, y: h.r.top + h.r.height / 2}));
  let checked = 0, touching = 0, minGap = Infinity;
  const wrong = [];
  for (const d of hits) {
    const gap = Math.min(Infinity, ...hits.filter(o => o !== d).map(o => Math.hypot(o.x - d.x, o.y - d.y)));
    minGap = Math.min(minGap, gap);
    if (gap < 3) { touching++; continue; }
    if (d.x < 0 || d.y < 0 || d.x > innerWidth || d.y > innerHeight) continue; // off the visible page: cannot be hit-tested
    const top = document.elementFromPoint(d.x, d.y);
    // Leaflet renders beyond the map's clipped viewport, including behind controls.
    if (!document.elementsFromPoint(d.x, d.y).includes(d.e) || !top?.closest('.leaflet-map-pane')) continue;
    checked++;
    if (top !== d.e) wrong.push(`(${d.x.toFixed(0)},${d.y.toFixed(0)}) gap ${gap.toFixed(1)} covered by ${top?.tagName}.${top?.getAttribute('class')}`);
  }
  return {checked, touching, minGap, wrong};
}, s.dots.length);

// Opening Pluto's detail link cold, as a shared link or a reload would: the record opens, the map
// finds it, one small emphasized dot holds the whole cluster including the sky light.
async function deepLink(page, origin, view, pluto) {
  const label = `${view.name} · pluto deep link`;
  await page.goto("about:blank");
  await page.goto(origin + "/" + PLUTO_DEEP_LINK, {waitUntil: "domcontentloaded"});
  await page.waitForFunction(() => window.TerraApp && window.TerraSources && window.TerraCatalog && window.TerraSiteGroups);
  await page.waitForSelector("#detail h2", {timeout: 40000});
  assert.match(await page.locator("#detail h2").first().textContent(), /Pluto/, label + ": the detail is Pluto's Cave");
  await settle(page, PLUTO_IDS[0], label);
  assert.equal(await page.evaluate(() => location.hash), PLUTO_DEEP_LINK, label + ": the link stays as shared");
  const s = await snapshot(page), mine = s.clusters.find(c => c.ids.includes(PLUTO_IDS[0]));
  assert.ok(mine, label + ": Pluto is on the map");
  assert.equal(mine.n, pluto.clusterSize, `${label}: the cluster holds ${pluto.clusterSize} records, found ${mine.n}`);
  assert.ok(mine.ids.includes(PLUTO_SKY_LIGHT), label + ": the sky light is in Pluto's cluster");
  assert.equal(s.hits.filter(h => near(h, mine, 40)).length, 1, label + ": exactly one dot at Pluto's Cave");
  assert.ok(s.dots.length >= 1 && s.dots.every(d => d.w <= 15 && d.h <= 15), label + ": dots stay small");
  assert.ok(s.dots.some(d => d.stroke === 3 && near(d, mine, 3)), label + ": Pluto's dot is emphasized by outline only");
  assert.ok(s.lights.length >= 1 && s.lights.every(w => w <= 15) && s.interactive.every(w => w <= 40), label + ": no big selected symbol: " + s.lights);
  const hit = s.hits.find(h => near(h, mine, 3)), spot = await clickSpot(page, hit, Math.min(8, hit.w / 2 - 2));
  assert.ok(spot, label + ": Pluto's dot can be clicked");
  await press(page, view.phone, spot.x, spot.y);
  await page.locator(".leaflet-popup-content .site-group-popup").waitFor({timeout: 10000});
  assert.equal(await page.locator(".site-group-popup").count(), 1, label + ": exactly one popup is open");
  const rows = await page.evaluate(() => [...document.querySelectorAll(".site-group-popup li a[href^='#']")].map(a => a.getAttribute("href")));
  assert.equal(rows.length, mine.n, label + ": the popup lists every record");
  assert.ok(rows.includes("#/catalog/" + encodeURIComponent(PLUTO_SKY_LIGHT)), label + ": the sky light is listed");
  assert.equal(await page.evaluate(() => location.hash), PLUTO_DEEP_LINK, label + ": opening the popup does not leave the record");
  return [`${label}: detail opens, z${s.zoom}, one dot with ${mine.n} records (${pluto.siteSize} at the site + sky light), popup lists all, emphasized by outline only`];
}

async function browserRun(dir, scenarios, zooms) {
  const {chromium} = require(process.env.PLAYWRIGHT_PATH || "playwright");
  const server = await serve(path.resolve(dir)), origin = "http://127.0.0.1:" + server.address().port;
  const browser = await chromium.launch({headless: true, executablePath: process.env.CHROME_BIN || undefined});
  const report = [];
  try {
    for (const view of [{name: "phone 390x844", viewport: {width: 390, height: 844}, phone: true}, {name: "desktop 1366x860", viewport: {width: 1366, height: 860}, phone: false}]) {
      const context = await browser.newContext({viewport: view.viewport, isMobile: view.phone, hasTouch: view.phone});
      const page = await context.newPage();
      const errors = [], bad = [];
      page.on("pageerror", e => errors.push(e.message));
      page.on("console", m => { if (m.type() === "error" && !/Failed to load resource|ERR_/.test(m.text())) errors.push(m.text()); });
      page.on("response", r => { if (r.url().startsWith(origin) && r.status() >= 400 && !new URL(r.url()).pathname.startsWith("/api/workspace")) bad.push(r.url()); });
      // The export is the hosted build: it asks /api/workspace who is signed in. This static server has
      // no backend, so answer as the real one does for a signed-out visitor (the client's 401 path).
      await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin) return route.abort();
        if (url.pathname.startsWith("/api/workspace")) return route.fulfill({status: 401, contentType: "application/json", body: JSON.stringify({detail: "Sign in required"})});
        return route.continue();
      });
      await page.addInitScript(() => document.addEventListener("terra:site-popup", e => (window.__popups ||= []).push({kind: e.detail.kind, n: e.detail.records.length, title: e.detail.title, container: e.detail.container})));
      await page.goto(origin, {waitUntil: "domcontentloaded"});
      await page.waitForFunction(() => window.TerraApp && window.TerraSources && window.TerraCatalog && window.TerraSiteGroups);
      await page.locator("#map").scrollIntoViewIfNeeded();
      const dotWidths = [], crowded = [], plutoOpened = [], centers = {dots: 0, touching: 0, pressed: 0, minGap: Infinity};
      for (const [key, scenario] of Object.entries(scenarios)) {
        for (const zoom of zooms) {
          await page.evaluate(() => { location.hash = "/"; window.TerraApp.map.closePopup(); });
          const label = `${view.name} · ${key} · z${zoom}`;
          await goTo(page, scenario, zoom, scenario.ids[0], label);
          const s = await snapshot(page);
          // Fixed small dots, larger invisible hit targets, nothing big and clickable.
          for (const d of s.dots) {
            assert.ok(d.w >= 8 && d.w <= 15 && d.h >= 8 && d.h <= 15, `${label}: dot ${d.w}x${d.h} px is not the small fixed size`);
            dotWidths.push(d.w);
          }
          // Whitespace targets stay generous (20+ px) wherever no neighbor is within reach; between close
          // neighbors they shrink to the midpoint, never below the 10 px visible dot.
          for (const h of s.hits) {
            const gap = Math.min(Infinity, ...s.hits.filter(o => o !== h).map(o => Math.hypot(o.x - h.x, o.y - h.y)));
            assert.ok(h.w <= 40 && h.w >= Math.min(20, Math.max(10, gap) - 0.5) - 0.5, `${label}: hit target ${h.w} px with nearest dot ${gap.toFixed(1)} px away`);
          }
          assert.equal(s.dots.length, s.hits.length, label + ": one hit target per dot");
          assert.ok(s.interactive.every(w => w <= 40), `${label}: a clickable symbol is ${Math.max(...s.interactive)} px wide`);
          const mine = s.clusters.find(c => scenario.ids.some(id => c.ids.includes(id)));
          assert.ok(mine, label + ": records are on the map");
          if (key === "pluto") {
            for (const id of scenario.ids) assert.ok(mine.ids.includes(id), `${label}: Pluto's records share one dot (${id})`);
            assert.equal(s.hits.filter(h => near(h, mine, 40)).length, 1, label + ": exactly one dot at Pluto's Cave");
          }
          if (key === "unrelated") {
            assert.ok(scenario.ids.every(id => s.clusters.some(c => c.n === 1 && c.ids[0] === id)), label + ": unalike neighbors stay separate");
            continue;
          }
          if (mine.n === 1) {
            // A lone record keeps its own click-through.
            if (key === "lone" && zoom === zooms[zooms.length - 1]) {
              await press(page, view.phone, mine.x, mine.y);
              await page.waitForFunction(id => location.hash === "#/catalog/" + encodeURIComponent(id), scenario.ids[0], {timeout: 10000});
              await page.waitForSelector("#detail h2");
            }
            continue;
          }
          const hit = s.hits.find(h => near(h, mine, 3));
          assert.ok(hit, label + ": the cluster has a dot");
          // Every dot in view: the browser delivers its exact center to its own hit target, however
          // many invisible neighbors overlap. Dots closer than 3 px to another are reported apart.
          const sweep = await centerSweep(page, s);
          assert.deepEqual(sweep.wrong, [], `${label}: dot centers owned by a neighbor's hit target`);
          centers.dots += sweep.checked; centers.touching += sweep.touching; centers.minGap = Math.min(centers.minGap, sweep.minGap);
          // The dead center opens this dot's own records (a real press; the popup lists exactly its cluster).
          await press(page, view.phone, hit.x, hit.y);
          await page.locator(".leaflet-popup-content .site-group-popup").waitFor({timeout: 10000});
          const centerRows = await page.evaluate(() => [...document.querySelectorAll(".site-group-popup li a")].map(a => a.getAttribute("href")).filter(h => h.startsWith("#")));
          assert.equal(centerRows.length, mine.n, `${label}: a press at the dot center lists its own ${mine.n} records, got ${centerRows.length}`);
          for (const id of mine.ids.filter(id => !/^[0-9a-f]{24}$/.test(id))) assert.ok(centerRows.includes("#/catalog/" + encodeURIComponent(id)), `${label}: center press: link for ${id}`);
          centers.pressed++;
          await page.evaluate(() => { window.TerraApp.map.closePopup(); });
          await page.waitForFunction(() => !document.querySelector('.site-group-popup'));
          // Opening the first popup can pan the map. Restore the viewport before testing its edge.
          await goTo(page, scenario, zoom, scenario.ids[0], label);
          // A click just outside the visible dot but inside the hit target opens the popup. Where
          // neighbors' hit targets overlap, only the topmost one receives a click, so the point is
          // chosen with the browser's own hit-testing; a crowded dot is reported, not clicked blindly.
          const spot = await clickSpot(page, hit, Math.min(8, hit.w / 2 - 2));
          if (!spot) {
            crowded.push(label);
            assert.ok(zoom !== zooms[zooms.length - 1], `${label}: no point of this dot's hit target is free of its neighbors even at the closest zoom`);
            continue;
          }
          if (spot.d === 0) crowded.push(label + " (dead center only)");
          await press(page, view.phone, spot.x, spot.y);
          await page.locator(".leaflet-popup-content .site-group-popup").waitFor({timeout: 10000});
          assert.equal(await page.locator(".site-group-popup").count(), 1, label + ": exactly one popup is open");
          const rows = await page.evaluate(() => [...document.querySelectorAll(".site-group-popup li")].map(li => ({href: li.querySelector("a").getAttribute("href"), text: li.textContent})));
          assert.equal(rows.length, mine.n, `${label}: the popup lists every record`);
          for (const id of mine.ids.filter(id => !/^[0-9a-f]{24}$/.test(id))) assert.ok(rows.some(r => r.href === "#/catalog/" + encodeURIComponent(id)), `${label}: link for ${id}`);
          if (key === "pluto") {
            // Pluto's records are one site named for it; the sky light is listed apart, never as part of it.
            const shape = await page.evaluate(() => {
              const box = document.querySelector(".site-group-popup"), lists = [...box.querySelectorAll("ul")], notes = [...box.querySelectorAll("p.meta")].map(p => p.textContent);
              return {title: box.querySelector("strong").textContent, notes, firstHrefs: [...lists[0].querySelectorAll("a[href^='#']")].map(a => a.getAttribute("href")),
                lastHrefs: [...lists[lists.length - 1].querySelectorAll("a[href^='#']")].map(a => a.getAttribute("href")), lists: lists.length};
            });
            assert.equal(shape.title, "Pluto's Cave", label + ": the popup is titled for the site");
            assert.ok(shape.notes.includes(`${scenario.siteSize} records at this site`), `${label}: "${scenario.siteSize} records at this site" in ${shape.notes}`);
            assert.ok(shape.notes.includes("Nearby, recorded separately"), label + ": the sky light is listed as separate");
            assert.equal(shape.lists, 2, label + ": site list and separate list");
            const sky = "#/catalog/" + encodeURIComponent(PLUTO_SKY_LIGHT);
            assert.deepEqual(shape.lastHrefs, [sky], label + ": the sky light alone is listed as nearby");
            assert.ok(!shape.firstHrefs.includes(sky), label + ": the sky light is not in Pluto's site list");
            assert.equal(shape.firstHrefs.length + 1, mine.n, label + ": site list plus sky light is the whole cluster");
            plutoOpened.push(label);
          }
          if (mine.groups.every(n => n === 1)) {
            const title = await page.locator(".site-group-popup strong").first().textContent();
            assert.match(title, /nearby records/, label + ": a dense area is never presented as one place");
          }
          const events = await page.evaluate(() => { const e = window.__popups.at(-1); return {n: e.n, attached: e.container.isConnected}; });
          assert.equal(events.n, mine.n, label + ": the popup event lists the same records");
          assert.equal(events.attached, true, label + ": the popup event hands over the live popup element");
          report.push(`${label}: ${mine.n} records, groups ${mine.groups.length}, dot ${s.dots[0]?.w.toFixed(1)} px, hit ${hit.w.toFixed(1)} px`);
          // Opening a record from the popup shows that record, with the dot still small.
          if (zoom === zooms[zooms.length - 1]) {
            await page.locator(".site-group-popup li a").first().click();
            await page.waitForSelector("#detail h2");
            await page.waitForTimeout(500);
            const after = await snapshot(page);
            assert.ok(after.dots.length >= 1 && after.dots.every(d => d.w <= 15 && d.h <= 15), label + ": the selected dot stays small");
            assert.ok(after.dots.some(d => d.stroke === 3), label + ": the opened record's dot is emphasized by outline only");
            assert.ok(after.lights.length >= 1 && after.lights.every(w => w <= 15) && after.interactive.every(w => w <= 40), label + ": no big selected symbol: " + after.lights);
          }
        }
      }
      if (scenarios.pluto) report.push(...await deepLink(page, origin, view, scenarios.pluto));
      assert.ok(plutoOpened.length === zooms.length || !scenarios.pluto, `${view.name}: Pluto's popup was checked at ${plutoOpened.length} of ${zooms.length} zooms (${crowded})`);
      report.push(`${view.name}: dot centers checked by hit-testing: ${centers.dots} (every dot in every scenario view; ${centers.touching} sit within 3 px of another dot and are excluded); real presses at center: ${centers.pressed}; closest pair of dots ${centers.minGap.toFixed(1)} px`);
      if (crowded.length) report.push(`${view.name}: ${crowded.length} dot(s) crowded by neighbors' hit targets: ${crowded.join("; ")}`);
      assert.ok(Math.max(...dotWidths) - Math.min(...dotWidths) <= 3, `${view.name}: dot size varies with zoom or content (${Math.min(...dotWidths)}-${Math.max(...dotWidths)} px)`);
      assert.deepEqual(errors, [], view.name + ": page errors");
      assert.deepEqual(bad, [], view.name + ": same-origin HTTP errors");
      report.push(`${view.name}: dot widths ${Math.min(...dotWidths).toFixed(1)}-${Math.max(...dotWidths).toFixed(1)} px across ${zooms.length} zooms and ${Object.keys(scenarios).length} scenarios`);
      await context.close();
    }
  } finally {
    await browser.close();
    server.close();
  }
  return report;
}

async function main() {
  const args = process.argv.slice(2), dir = args.find(a => !a.startsWith("--") && !/^\d+(,\d+)*$/.test(a));
  assert.ok(dir, "Pass the generated export folder");
  const flag = args.indexOf("--zooms"), zooms = (flag >= 0 ? args[flag + 1] : "14,16,18").split(",").map(Number);
  assert.ok(zooms.length && zooms.every(Number.isFinite), "--zooms takes comma-separated numbers, e.g. 14,16,18");
  checkActivation(path.resolve(dir));
  log("activation: ok (index.html versions the scripts in this folder)");
  const G = require(path.resolve(dir, "site_groups.js"));
  const catalog = loadCatalog(path.resolve(dir)), areas = loadAreas(path.resolve(dir));
  const {clusters, stats} = analyse(G, catalog, areas);
  log("catalog invariants: ok", JSON.stringify(stats));
  const scenarios = chooseScenarios(G, catalog, clusters);
  log("scenarios:", Object.entries(scenarios).map(([k, v]) => `${k} (${v.ids.length} records at ${v.lat.toFixed(5)}, ${v.lng.toFixed(5)})`).join("; "));
  for (const required of ["pluto", "generic", "lone"]) assert.ok(scenarios[required], "the export has no " + required + " scenario; check the catalog data");
  if (args.includes("--no-browser")) return;
  for (const line of await browserRun(dir, scenarios, zooms)) log(line);
  log("Chromium 390x844 touch and 1366x860 desktop: fixed small dots at every zoom, invisible larger hit targets, every record listed and linked, no chained clusters, no page errors.");
}
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1; });
module.exports = {loadCatalog, loadAreas, analyse, chooseScenarios, checkActivation};
