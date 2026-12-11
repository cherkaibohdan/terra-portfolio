"use strict";

// Site grouping across search spellings, off-screen members, deep links and the hosted catalog.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const G = require("./static/site_groups.js");

// The public Forest Service planning area as published in the reviewed inventory
// (notes/ian/public-source-pilot/reviewed-inventory-circles-20261128.json).
const AREA = {id: "59213aec818a816fa708b07b", name: "Pluto’s Cave planning area", kind: "Lava tube", access: "Trail",
  lat: 41.57073, lon: -122.27917, radius_m: 250, status: "public", owner: false,
  summary: "Operator describes public self-guided cave access without an entry permit."};
const north = (lat, m) => lat + m / 111320;
const east = (lat, lng, m) => lng + m / (111320 * Math.cos(lat * Math.PI / 180));
// Zoom 16 at this latitude is ~1.79 m per pixel, so a 390 px phone map spans ~700 m.
// The catalog cluster sits mid-view; the area's center and its whole 250 m circle lie
// just beyond the east edge, which is what the phone test saw.
const VIEW = {lat: AREA.lat, lng: east(AREA.lat, AREA.lon, -640), halfWidth: 350, halfHeight: 600};
const at = (dn, de) => ({lat: north(VIEW.lat, dn), lng: east(VIEW.lat, VIEW.lng, de)});
// Catalog positions are illustrative (the hosted catalog snapshot is not in this checkout);
// names and sources follow the reported phone case: four OSM records and one USMIN record.
const CATALOG = [
  {id: "osm-node-1", name: "Pluto's Cave", type: "Lava tube", kind: "cave_entrance", source: "osm", ...at(0, 0)},
  {id: "osm-node-2", name: "Pluto’s Cave", type: "Lava tube", kind: "cave_entrance", source: "osm", ...at(90, 60)},
  {id: "osm-node-3", name: "Pluto's Cave Entrance 2", type: "Lava tube", kind: "cave_entrance", source: "osm", ...at(-120, -40)},
  {id: "osm-node-4", name: "Lava tube", type: "Lava tube", kind: "cave_entrance", source: "osm", ...at(5, 2)},
  {id: "usmin-1", name: "Plutos Cave", type: "Lava tube", kind: "", source: "usmin", ...at(200, -150)},
].map(i => ({access: "Unknown", place_id: null, region: "California, US", source_url: "https://www.openstreetmap.org/node/" + i.id, ...i}));
const inView = p => Math.abs(G.meters(p, {lat: p.lat, lng: VIEW.lng})) <= VIEW.halfWidth &&
  Math.abs(G.meters(p, {lat: VIEW.lat, lng: p.lng})) <= VIEW.halfHeight;

test("fixture matches the phone failure: catalog on screen, the planning area and its circle off screen", () => {
  for (const item of CATALOG) assert.ok(inView(item), item.id);
  const edge = east(AREA.lat, VIEW.lng, VIEW.halfWidth);
  assert.ok(G.meters({lat: AREA.lat, lng: edge}, {lat: AREA.lat, lng: AREA.lon}) > AREA.radius_m, "circle clipped away");
});

test("search spellings: apostrophes, possessive s and planning suffixes match the same site", () => {
  for (const q of ["Pluto", "pluto", "Plutos Cave", "Pluto's Cave", "Pluto’s", "PLUTOS", "plutos cave planning"])
    assert.ok(G.textMatches(q, AREA.name, AREA.kind), q);
  assert.ok(G.textMatches("Plutos", "Pluto Cave"), "plural query, singular name");
  assert.ok(G.textMatches("uto", "Pluto’s Cave"), "substring search still works");
  for (const q of ["Bat Cave", "Plutonium", "Plutos Mine"]) assert.ok(!G.textMatches(q, AREA.name, AREA.kind), q);
});

test("an unnamed record never joins two differently named caves; unnamed neighbors still group", () => {
  const LAT = 41.57, LNG = -122.28;
  const records = [
    {layer: "catalog", id: "pluto", name: "Pluto's Cave", lat: LAT, lng: LNG, type: "Cave"},
    {layer: "catalog", id: "bat", name: "Bat Cave", lat: north(LAT, 20), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "bridge", name: "Cave", lat: north(LAT, 10), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "bridge-2", name: "Cave", lat: north(LAT, 12), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "attached", name: "Cave", lat: north(LAT, -8), lng: LNG, type: "Cave"},
  ];
  const groups = G.groupSites(records), of = id => groups.find(g => g.some(e => e.id === id)).map(e => e.id).sort();
  assert.deepEqual(of("pluto"), ["attached", "pluto"]);
  assert.deepEqual(of("bat"), ["bat"]);
  assert.deepEqual(of("bridge"), ["bridge", "bridge-2"], "generic labels may still group with each other");
  // A chain of unnamed records reaching both caves is ambiguous as a whole.
  const chain = [...records.slice(0, 2), {layer: "catalog", id: "u1", name: "Cave", lat: north(LAT, 6), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "u2", name: "Cave", lat: north(LAT, 16), lng: LNG, type: "Cave"}];
  assert.equal(G.groupSites(chain).find(g => g.some(e => e.id === "pluto")).length, 1);
});

/* ---------- browser-like fixture running app modules together ---------- */

class Element {
  constructor(tag, text = "", cls = "") {
    Object.assign(this, {tagName: tag, textContent: text, className: cls, children: [], hidden: false, value: "", events: {}});
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute() {}
  addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
  fire(name) { for (const fn of this.events[name] || []) fn(); }
}
const walk = node => [node, ...(node?.children || []).flatMap(walk)];
const text = node => walk(node).map(n => (typeof n === "string" ? n : n.textContent || "")).join(" ");
const hrefs = node => walk(node).filter(n => n.tagName === "a").map(a => a.href);
// Each dot is a visible marker plus a larger invisible one that takes the click; popups build on open.
const hitsOf = layer => layer.items.filter(x => x.options?.className === "site-hit");
const popupOf = marker => (typeof marker.popup === "function" ? marker.popup() : marker.popup);
const cards = node => node.children.filter(c => c.tagName === "article");
const tick = ms => new Promise(resolve => setTimeout(resolve, ms));

function world({areas = [AREA], items = CATALOG, type = ""} = {}) {
  const layers = [];
  const drawing = (kind, coordinates, options) => ({kind, coordinates, options,
    addTo(layer) { layer.items.push(this); return this; }, getBounds: () => ({}),
    bindTooltip(node) { this.tooltip = node; return this; }, bindPopup(node) { this.popup = node; return this; }, on() { return this; }});
  const Sym = function (coordinates, options) { return drawing("sym", coordinates, options); };
  const L = {
    layerGroup() {
      const layer = {items: [], addTo() { return this; }, clearLayers() { this.items = []; },
        removeLayer(item) { this.items = this.items.filter(x => x !== item); }};
      layers.push(layer);
      return layer;
    },
    circleMarker: (c, o) => drawing("marker", c, o), circle: (c, o) => drawing("circle", c, o),
    canvas: () => ({}), CircleMarker: {extend: () => Sym}, latLng: (lat, lng) => ({lat, lng}),
    latLngBounds: () => ({getCenter: () => ({}), extend() {}}),
  };
  const el = (tag, t, cls) => new Element(tag, t, cls);
  const ids = ["search", "type", "access", "catalog-list", "catalog-toggle", "layer-info", "detail", "catalog-sources", "source-areas-list"];
  const elements = Object.fromEntries(ids.map(id => [id, new Element("div")]));
  elements["catalog-toggle"].checked = true;
  elements.type.value = type;
  let hash = "#/", view = "", zoom = 16;
  const lngPad = VIEW.halfWidth / (111320 * Math.cos(VIEW.lat * Math.PI / 180)), latPad = VIEW.halfHeight / 111320;
  const bounds = {getWest: () => VIEW.lng - lngPad, getEast: () => VIEW.lng + lngPad, getSouth: () => VIEW.lat - latPad,
    getNorth: () => VIEW.lat + latPad, contains: () => true, pad: () => bounds};
  const map = {getZoom: () => zoom, getBounds: () => bounds, on() {}, off() {}, hasLayer: () => true, removeLayer() {}, flyTo() {},
    panTo() {}, fitBounds() {}, project: ([lat, lon]) => ({x: lon * 1e5, y: lat * 1e5}), getContainer: () => ({classList: {add() {}, remove() {}}})};
  const sites = G.createSiteLayer({map, L, el, style: {}});
  let catalogReady = true, areasReady = true;
  const visibleItems = () => items.filter(i => i.lng >= bounds.getWest() && i.lng <= bounds.getEast() &&
    i.lat >= bounds.getSouth() && i.lat <= bounds.getNorth() && (!elements.type.value || i.type === elements.type.value));
  const catalogApi = async path => {
    const params = new URLSearchParams(path.split("?")[1] || "");
    if (path.startsWith("/catalog?") && params.get("q")) {
      const q = params.get("q");
      return {items: items.filter(i => G.textMatches(q, i.name)), total: 0};
    }
    if (path.startsWith("/catalog?")) {
      while (!catalogReady) await tick(5);
      return {items: visibleItems(), total: 0, zoom};
    }
    const id = decodeURIComponent(path.split("/")[2]);
    return {record: {...items.find(i => i.id === id), country: "US", license: "ODbL", attribution: "OSM", rules: "", extra: {}}};
  };
  const T = {overview: {active: () => false, set() {}}, map, el, sites, mapPoint: {}, mapCluster: {}, places: () => [], view: () => view, user: () => null,
    hasMapFilter: () => Boolean(elements.search.value || elements.type.value), btn: label => new Element("button", label),
    guard: fn => Promise.resolve().then(fn), message() {}, link: (label, url) => Object.assign(new Element("a", label), {href: url}),
    viewContext: () => { const h = hash; return () => hash === h; }, backHash: () => "/", hostedWorkspace: true,
    privateFilesButton: () => new Element("button"),
    api: async path => {
      while (!areasReady) await tick(5);
      if (path.startsWith("/evidence-sites?")) return {sites: areas, next_offset: null};
      const id = decodeURIComponent(path.split("/")[2]);
      return {site: {...areas.find(a => a.id === id), uncertainty_method: "", sources: []}, observations: []};
    }};
  const context = {window: {TerraApp: T, TerraSiteGroups: G}, L, document: {getElementById: id => elements[id], title: "", createTextNode: v => v},
    location: {get hash() { return hash; }, set hash(v) { hash = v; }}, localStorage: {getItem: () => null, setItem() {}},
    fetch: async path => ({ok: true, json: () => catalogApi(path.slice(4))}), URLSearchParams, AbortController, setTimeout, clearTimeout,
    requestAnimationFrame: fn => fn(), URL, console};
  vm.createContext(context);
  for (const file of ["catalog.js", "source_areas.js"]) vm.runInContext(readFileSync(join(__dirname, "static", file), "utf8"), context);
  return {catalog: context.window.TerraCatalog, areas: context.window.TerraSources, elements, layers, sites,
    route(h, v) { hash = h; view = v; }, setZoom(z) { zoom = z; },
    hold() { catalogReady = areasReady = false; }, release() { catalogReady = areasReady = true; },
    async search(q) {
      elements.search.value = q;
      elements.search.fire("input");
      await tick(360);
    }};
}

test("zoom 16 on a phone: the map circle includes the off-screen Forest Service planning area", async () => {
  const w = world();
  await w.areas.load();
  w.catalog.route("");
  await tick(20);
  const circles = hitsOf(w.layers[0]);
  assert.equal(circles.length, 1, "one site symbol");
  const links = hrefs(popupOf(circles[0]));
  for (const item of CATALOG) assert.ok(links.includes("#/catalog/" + item.id), item.id);
  assert.ok(links.includes("#/source/" + AREA.id), "planning area joins although its circle is off screen");
  assert.match(circles[0].tooltip.textContent, /Pluto's Cave · 6 records/);
  const [lat, lng] = circles[0].coordinates;
  assert.ok(G.meters({lat, lng}, CATALOG[0]) < 200 && inView({lat, lng}), "the symbol stays on the catalog points, not the off-screen area center");
  // No stray area symbol is drawn for the clipped area: only this dot and its hit target exist.
  assert.equal(w.layers.flatMap(l => l.items).filter(x => x.options?.className !== "site-dot" && x !== circles[0]).length, 0);
  // Zoomed out to cluster scale, off-screen areas do not pull into single symbols.
  w.setZoom(7);
  w.sites.publish("catalog", w.sites.groups().flat().filter(e => e.layer === "catalog"));
  assert.equal(w.sites.groups().flat().filter(e => e.layer === "area").length, 0);
});

test("search shows one site card for broad and narrow spellings, with the survey area inside it", async () => {
  for (const q of ["Pluto", "Plutos Cave", "pluto's cave"]) {
    const w = world();
    await w.areas.load();
    w.catalog.route("");
    await tick(20);
    await w.search(q);
    const catalogCards = cards(w.elements["catalog-list"]), areaCards = cards(w.elements["source-areas-list"]);
    assert.equal(catalogCards.length + areaCards.length, 1, q + ": one card in total");
    assert.equal(catalogCards.length, 1, q + ": " + text(w.elements["catalog-list"]) + " | " + text(w.elements["source-areas-list"]));
    const links = hrefs(catalogCards[0]);
    assert.ok(links.includes("#/source/" + AREA.id), q + ": planning area reachable from the card");
    for (const item of CATALOG) assert.ok(links.includes("#/catalog/" + item.id), q + ": " + item.id);
  }
});

test("an area search with no catalog match still shows the area card, linking the site's records", async () => {
  const w = world({items: CATALOG.map(i => ({...i, name: i.name.replace(/Pluto.?s?/, "Lava Beds")}))});
  await w.areas.load();
  w.catalog.route("");
  await tick(20);
  await w.search("Pluto");
  assert.equal(cards(w.elements["catalog-list"]).length, 0);
  const areaCards = cards(w.elements["source-areas-list"]);
  assert.equal(areaCards.length, 1);
  assert.match(text(areaCards[0]), /Pluto’s Cave planning area/);
});

test("non-public areas and filtered-out types never join a site", async () => {
  const pending = {...AREA, id: "pending-1", status: "pending", owner: false};
  let w = world({areas: [pending]});
  await w.areas.load();
  w.catalog.route("");
  await tick(20);
  assert.ok(!hrefs(popupOf(hitsOf(w.layers[0])[0])).includes("#/source/pending-1"));
  w = world({type: "Mine"});
  await w.areas.load();
  w.catalog.route("");
  await tick(20);
  assert.equal(w.sites.related({layer: "catalog", id: "x", name: "Pluto's Cave", lat: VIEW.lat, lng: VIEW.lng, type: "Lava tube"}).length, 0);
});

test("a deep link opened before the map and areas load fills in the other records once they arrive", async () => {
  const w = world();
  w.hold();
  const loading = w.areas.load();
  w.route("#/catalog/osm-node-2", "catalog");
  w.catalog.route("catalog");
  await w.catalog.showDetail("osm-node-2");
  assert.doesNotMatch(text(w.elements.detail), /Other records at this site/);
  w.release();
  await loading;
  await tick(30);
  const detail = w.elements.detail;
  assert.match(text(detail), /Other records at this site/);
  const links = hrefs(detail);
  assert.ok(links.includes("#/source/" + AREA.id));
  for (const item of CATALOG.filter(i => i.id !== "osm-node-2")) assert.ok(links.includes("#/catalog/" + item.id), item.id);
  // Leaving the record stops the refresh.
  w.route("#/", "");
  const before = detail.children.length;
  w.sites.publish("catalog", []);
  assert.equal(detail.children.length, before);
});

test("the source-area detail lists catalog records that loaded after it opened", async () => {
  const w = world();
  await w.areas.load();
  w.route("#/source/" + AREA.id, "source");
  await w.areas.show(AREA.id, {fit: false});
  w.catalog.route("source");
  await tick(30);
  const links = hrefs(w.elements.detail);
  for (const item of CATALOG) assert.ok(links.includes("#/catalog/" + item.id), item.id);
});

test("grouping with every survey area loaded stays local: no all-pairs scans per record or card", () => {
  const symbol = () => ({bindTooltip() { return this; }, bindPopup() { return this; }, addTo() { return this; }});
  const {L, el} = {L: {layerGroup: () => ({addTo() { return this; }, clearLayers() {}, removeLayer() {}}),
    circleMarker: symbol, circle: symbol},
  el: (tag, t) => new Element(tag, t)};
  const sites = G.createSiteLayer({map: {getZoom: () => 16}, L, el, style: {}});
  // 4781 areas spread over the western US, the inventory's size.
  let seed = 7;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const many = Array.from({length: 4781}, (_, i) => ({layer: "area", id: "a" + i, name: "Site " + i + " planning area",
    lat: 32 + rand() * 15, lng: -124 + rand() * 20, radius_m: 250, type: "Cave"}));
  many.push({layer: "area", id: AREA.id, name: AREA.name, lat: AREA.lat, lng: AREA.lon, radius_m: 250, type: "Lava tube"});
  const real = Math.cos, calls = {n: 0};
  Math.cos = x => (calls.n++, real(x));
  try {
    sites.context("area", many);
    const shown = Array.from({length: 1500}, (_, i) => ({layer: "catalog", id: "c" + i, name: i % 3 ? "Mine" : "Shaft " + i,
      lat: VIEW.lat + rand() * 0.05, lng: VIEW.lng + rand() * 0.05, type: "Mine", draw() {}}));
    sites.publish("catalog", shown.concat(CATALOG.map(i => ({...i, layer: "catalog", draw() {}}))));
    const afterDraw = calls.n;
    for (let i = 0; i < 100; i++) sites.related({layer: "catalog", id: "osm-node-1", ...CATALOG[0]});
    assert.ok(sites.related({layer: "catalog", id: "osm-node-1", ...CATALOG[0]}).some(e => e.id === AREA.id));
    // Each distance or cell lookup uses cos; a scan of every area for each of the
    // ~1500 records would need millions.
    assert.ok(afterDraw < 200000, "draw: " + afterDraw);
    assert.ok(calls.n - afterDraw < 100 * 2000, "100 related lookups: " + (calls.n - afterDraw));
  } finally {
    Math.cos = real;
  }
});

/* ---------- hosted static catalog search ---------- */

test("hosted catalog search finds Pluto's Cave for 'Pluto', 'Plutos Cave' and 'Pluto's'", async () => {
  const strings = {type: ["Lava tube"], kind: ["cave_entrance", ""], access: ["Unknown"], source: ["osm", "usmin"],
    region: ["California"], country: ["US"], retrieved: [""], license: ["ODbL"], attribution: ["OSM"]};
  const rows = CATALOG.map((i, n) => [i.id, i.name, i.lat, i.lng, 0, i.kind ? 0 : 1, 0, i.source === "osm" ? 0 : 1, 0, 0,
    i.source_url, "", 0, 0, 0, null, null, null, null, null, n]);
  rows.push(["osm-bat", "Bat Cave", 41.6, -122.3, 0, 0, 0, 0, 0, 0, "", "", 0, 0, 0, null, null, null, null, null, 9]);
  const files = {"map-index": {bounds: [[-123, 41, -122, 42, rows.length]], strings, rules: ""}, "map-0": rows,
    names: rows.map((r, pos) => [r[1], 0, pos, r[4], r[7], r[20]]),
    sources: {sources: [{source: "osm", priority: 1}, {source: "usmin", priority: 2}]}};
  const window = {fetch: async url => ({ok: true, arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(files[String(url).match(/data\/(.+)\.bin/)[1]])).buffer})};
  const context = {window, document: {currentScript: {src: "https://example.test/static-guest.js", dataset: {}}, documentElement: {dataset: {}}},
    location: {href: "https://example.test/", origin: "https://example.test"}, URL, Response, TextDecoder, Request, setTimeout, console};
  vm.runInNewContext(readFileSync(join(__dirname, "static_demo/static-guest.js"), "utf8"), context);
  for (const q of ["Pluto", "Plutos Cave", "Pluto's", "pluto’s cave"]) {
    const data = await (await window.fetch("https://example.test/api/catalog?q=" + encodeURIComponent(q))).json();
    const ids = data.items.map(i => i.id).sort();
    assert.deepEqual(ids, ["osm-node-1", "osm-node-2", "osm-node-3", "usmin-1"], q);
  }
});
