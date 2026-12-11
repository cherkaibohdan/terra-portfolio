"use strict";

// Same-site grouping across catalog records, curated places and survey areas.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const G = require("./static/site_groups.js");

// Metres to degrees near 41.6 N, close enough for fixture offsets.
const north = (lat, m) => lat + m / 111320;
const east = (lat, lng, m) => lng + m / (111320 * Math.cos(lat * Math.PI / 180));
const LAT = 41.5707, LNG = -122.2792;

function plutoRecords() {
  return [
    {layer: "catalog", id: "osm-1", name: "Pluto's Cave", lat: LAT, lng: LNG, type: "Cave", label: "OSM · Cave", href: "#/catalog/osm-1", url: "https://www.openstreetmap.org/node/1"},
    {layer: "catalog", id: "osm-2", name: "Pluto’s Cave", lat: north(LAT, 120), lng: east(LAT, LNG, 80), type: "Lava tube", label: "OSM · Lava tube", href: "#/catalog/osm-2"},
    {layer: "catalog", id: "osm-3", name: "Pluto's Cave Entrance 2", lat: north(LAT, -150), lng: LNG, type: "Cave", label: "OSM · Cave", href: "#/catalog/osm-3"},
    // Unnamed entrance node coinciding with a named one.
    {layer: "catalog", id: "osm-4", name: "Cave", lat: north(LAT, 6), lng: LNG, type: "Cave", label: "OSM · Cave", href: "#/catalog/osm-4"},
    {layer: "catalog", id: "usmin-1", name: "Plutos Cave", lat: north(LAT, 260), lng: east(LAT, LNG, -200), type: "Other", label: "USMIN · Cave", href: "#/catalog/usmin-1", access: "Public trail", url: "https://mrdata.usgs.gov/usmin/1"},
    {layer: "area", id: "area-1", name: "Pluto’s Cave planning area", lat: north(LAT, 40), lng: LNG, type: "Lava tube", radius_m: 250, label: "Survey area · 250 m radius", href: "#/source/area-1"},
  ];
}

test("site names normalize punctuation, possessives, entrance numbers and survey suffixes", () => {
  const key = G.siteKey("Pluto's Cave");
  assert.equal(key, "pluto cave");
  for (const name of ["Pluto’s Cave", "PLUTOS  CAVE", "Pluto's Cave Entrance 2", "Pluto’s Cave planning area",
    "Pluto's Cave (North Entrance)".replace("North ", ""), "The Pluto's Cave", "Plutó's Cave"]) {
    assert.equal(G.siteKey(name), key, name);
  }
  assert.notEqual(G.siteKey("Pluto Mine"), key);
  assert.notEqual(G.siteKey("Upper Pluto's Cave"), key, "directional names stay distinct");
  for (const generic of ["Cave", "Lava tube", "Mine", "Adit", "unnamed cave", "", null]) assert.equal(G.siteKey(generic), "", String(generic));
});

test("Pluto's Cave: four OSM, one USMIN and its survey area become one site", () => {
  const groups = G.groupSites(plutoRecords());
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0].map(e => e.id).sort(), ["area-1", "osm-1", "osm-2", "osm-3", "osm-4", "usmin-1"]);
  const info = G.summary(groups[0]);
  assert.equal(info.name, "Pluto's Cave");
  assert.ok(G.meters(info, {lat: LAT, lng: LNG}) < 150, "symbol sits among the point records");
});

test("unrelated caves, distant unnamed points and far homonyms stay separate", () => {
  const records = [
    ...plutoRecords(),
    {layer: "catalog", id: "bat", name: "Bat Cave", lat: north(LAT, 90), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "unnamed-far", name: "Cave", lat: north(LAT, -60), lng: east(LAT, LNG, 60), type: "Cave"},
    {layer: "catalog", id: "unnamed-mine", name: "Mine", lat: north(LAT, 3), lng: LNG, type: "Mine"},
    {layer: "catalog", id: "homonym", name: "Pluto's Cave", lat: north(LAT, 50000), lng: LNG, type: "Cave"},
    {layer: "catalog", id: "homonym-2km", name: "Pluto's Cave", lat: north(LAT, 2600), lng: LNG, type: "Cave"},
  ];
  const groups = G.groupSites(records);
  const of = id => groups.find(g => g.some(e => e.id === id));
  assert.equal(of("osm-1").length, 6);
  for (const id of ["bat", "unnamed-far", "unnamed-mine", "homonym", "homonym-2km"]) assert.equal(of(id).length, 1, id);
});

test("two unnamed records of different types at one point stay separate; same type merges", () => {
  const a = {id: "a", name: "Cave", lat: LAT, lng: LNG, type: "Cave"};
  assert.equal(G.groupSites([a, {id: "b", name: "Tunnel", lat: LAT, lng: LNG, type: "Tunnel"}]).length, 2);
  assert.equal(G.groupSites([a, {id: "c", name: "Cave", lat: north(LAT, 4), lng: LNG, type: "Cave"}]).length, 1);
});

function mapFixture() {
  const layers = [];
  const drawing = (kind, coordinates, options) => ({kind, coordinates, options,
    addTo(layer) { layer.items.push(this); return this; },
    bindTooltip(node) { this.tooltip = node; return this; }, bindPopup(node) { this.popup = node; return this; }, on() { return this; }});
  const L = {
    layerGroup() {
      const layer = {items: [], addTo() { return this; }, clearLayers() { this.items = []; },
        removeLayer(item) { this.items = this.items.filter(x => x !== item); }};
      layers.push(layer);
      return layer;
    },
    circleMarker: (c, o) => drawing("marker", c, o),
    circle: (c, o) => drawing("circle", c, o),
    marker: (c, o) => drawing("pin", c, o),
  };
  class Element {
    constructor(tag, text = "", cls = "") { Object.assign(this, {tagName: tag, textContent: text, className: cls, children: []}); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute() {}
  }
  const el = (tag, text, cls) => new Element(tag, text, cls);
  return {L, el, layers, Element};
}
const walk = node => [node, ...(node?.children || []).flatMap(walk)];
// Each dot is a visible 5 px marker plus a larger invisible one that takes the click; popups build on open.
const hitsOf = layer => layer.items.filter(x => x.options?.className === "site-hit");
const dotsOf = layer => layer.items.filter(x => x.options?.className === "site-dot");
const popupOf = marker => (typeof marker.popup === "function" ? marker.popup() : marker.popup);
const text = node => walk(node).map(n => (typeof n === "string" ? n : n.textContent || "")).join(" ");

test("the map draws one clickable dot whose popup keeps every record link, source and access", () => {
  const {L, el, layers} = mapFixture();
  const sites = G.createSiteLayer({map: {}, L, el, style: {radius: 5}});
  const own = L.layerGroup();
  const entries = plutoRecords().map(e => ({...e, target: own, draw: () => L.circleMarker([e.lat, e.lng], {}).addTo(own)}));
  const lone = {layer: "catalog", id: "bat", name: "Bat Cave", lat: north(LAT, 900), lng: LNG, type: "Cave",
    target: own, draw: () => L.circleMarker([0, 0], {id: "bat"}).addTo(own)};
  sites.publish("catalog", [...entries.filter(e => e.layer === "catalog"), lone]);
  // Only the unrelated cave draws as its own symbol; the five Pluto records share one.
  assert.equal(own.items.length, 1);
  assert.equal(hitsOf(layers[0]).length, 1);
  sites.publish("area", entries.filter(e => e.layer === "area"));
  const marker = hitsOf(layers[0])[0];
  assert.equal(hitsOf(layers[0]).length, 1, "the survey area joins the same dot instead of adding another");
  assert.equal(dotsOf(layers[0]).length, 1);
  assert.equal(own.items.length, 1);
  assert.equal(dotsOf(layers[0])[0].options.radius, 5, "small fixed visible dot");
  assert.ok(marker.options.radius >= 10 && marker.options.fillOpacity === 0 && marker.options.stroke === false, "larger invisible hit target");
  assert.match(marker.tooltip.textContent, /Pluto's Cave · 6 records/);
  const links = walk(popupOf(marker)).filter(n => n.tagName === "a").map(a => a.href);
  for (const href of ["#/catalog/osm-1", "#/catalog/osm-2", "#/catalog/osm-3", "#/catalog/osm-4", "#/catalog/usmin-1", "#/source/area-1",
    "https://www.openstreetmap.org/node/1", "https://mrdata.usgs.gov/usmin/1"]) assert.ok(links.includes(href), href);
  assert.match(text(popupOf(marker)), /USMIN · Cave · Public trail/);
  assert.match(text(popupOf(marker)), /Survey area · 250 m radius/);
  // Hiding the catalog leaves the survey area drawn on its own again.
  sites.publish("catalog", []);
  assert.equal(layers[0].items.length, 0);
  assert.equal(own.items.length, 1);
  assert.deepEqual(sites.related({layer: "catalog", id: "osm-1", name: "Pluto's Cave", lat: LAT, lng: LNG}).map(e => e.id), ["area-1"]);
});

async function catalogFixture() {
  const {L: base, el, layers, Element} = mapFixture();
  const ids = ["search", "type", "access", "catalog-list", "catalog-toggle", "layer-info", "detail", "catalog-sources"];
  const elements = Object.fromEntries(ids.map(id => [id, Object.assign(new Element("div"), {value: "", hidden: false, events: {},
    addEventListener(name, fn) { this.events[name] = fn; }})]));
  elements["catalog-toggle"].checked = true;
  let hash = "#/";
  const bounds = {getWest: () => LNG - .01, getEast: () => LNG + .01, getSouth: () => LAT - .01, getNorth: () => LAT + .01,
    contains: () => true, pad: () => bounds};
  const map = {getZoom: () => 15, getBounds: () => bounds, on() {}, hasLayer: () => true, removeLayer() {}, flyTo() {}, panTo() {}};
  const marker = (coordinates, options) => ({coordinates, options, addTo(layer) { layer.items.push(this); return this; },
    bindTooltip() { return this; }, bindPopup(node) { this.popup = node; return this; }, on() { return this; }});
  const Sym = function (coordinates, options) { return marker(coordinates, options); };
  const L = {...base, canvas: () => ({}), CircleMarker: {extend: () => Sym}, circleMarker: marker, latLng: (lat, lng) => ({lat, lng})};
  const sites = G.createSiteLayer({map, L, el, style: {}});
  const items = plutoRecords().filter(e => e.layer === "catalog").map(e => ({id: e.id, name: e.name, lat: e.lat, lng: e.lng,
    type: e.type, kind: "", access: e.access || "Unknown", source: e.id.split("-")[0], place_id: null, region: "California, US",
    source_url: e.url || ""}));
  const api = async path => {
    if (path.startsWith("/catalog?") && path.includes("q=")) return {items, total: items.length};
    if (path.startsWith("/catalog?")) return {items, total: items.length, zoom: 15};
    const id = decodeURIComponent(path.split("/")[2]);
    return {record: {...items.find(i => i.id === id), country: "US", license: "ODbL", attribution: "OSM", rules: "", extra: {}}};
  };
  const T = {overview: {active: () => false, set() {}}, map, el, sites, mapPoint: {}, mapCluster: {}, places: () => [], view: () => hash.split("/")[1] || "",
    hasMapFilter: () => Boolean(elements.search.value), btn: label => new Element("button", label), guard: fn => fn(),
    message() {}, link: (label, url) => Object.assign(new Element("a", label), {href: url}), api,
    viewContext: () => () => true, backHash: () => "/", hostedWorkspace: true, privateFilesButton: () => new Element("button")};
  const fetch = async path => ({ok: true, json: () => api(path.slice(4))});
  const context = {window: {TerraApp: T}, L, document: {getElementById: id => elements[id], title: "", createTextNode: value => value},
    location: {get hash() { return hash; }, set hash(v) { hash = v; }}, localStorage: {getItem: () => null, setItem() {}},
    fetch, URLSearchParams, AbortController, setTimeout, clearTimeout, requestAnimationFrame: fn => fn(), URL, console};
  vm.runInNewContext(readFileSync(join(__dirname, "static/catalog.js"), "utf8"), context);
  return {module: context.window.TerraCatalog, elements, layers, sites, setHash: v => { hash = v; }};
}

test("catalog map, search results and record detail present one Pluto's Cave site", async () => {
  const f = await catalogFixture();
  f.module.route("");
  await new Promise(resolve => setTimeout(resolve, 20));
  const catalogLayer = f.layers[1];
  assert.equal(catalogLayer.items.length, 0, "no separate catalog symbols for the grouped records");
  assert.equal(hitsOf(f.layers[0]).length, 1, "one clickable dot");
  f.elements.search.value = "pluto";
  f.elements.search.events.input();
  await new Promise(resolve => setTimeout(resolve, 350));
  const cards = f.elements["catalog-list"].children.filter(c => c.tagName === "article");
  assert.equal(cards.length, 1, "search shows the site once");
  const links = walk(cards[0]).filter(n => n.tagName === "a").map(a => a.href);
  assert.deepEqual(links.sort(), ["#/catalog/osm-1", "#/catalog/osm-2", "#/catalog/osm-3", "#/catalog/osm-4", "#/catalog/usmin-1"]);
  f.setHash("#/catalog/osm-2");
  await f.module.showDetail("osm-2");
  const detail = text(f.elements.detail);
  assert.match(detail, /Other records at this site/);
  assert.equal(walk(f.elements.detail).filter(n => n.tagName === "a" && /^#\/catalog\//.test(n.href)).length, 4);
});

test("survey areas publish close-zoom singles to the shared site layer and keep wide-zoom clusters", () => {
  const {L, el, layers, Element} = mapFixture();
  const source = readFileSync(join(__dirname, "static/source_areas.js"), "utf8");
  const elements = Object.fromEntries(["search", "type", "access", "source-areas-list", "detail"].map(id => [id, new Element("div")]));
  for (const node of Object.values(elements)) { node.value = ""; node.addEventListener = () => {}; }
  let zoom = 13;
  const map = {getZoom: () => zoom, project: ([lat, lon]) => ({x: lon * 16, y: lat * 16}), hasLayer: () => true, removeLayer() {},
    getBounds: () => ({getSouth: () => 0, getNorth: () => 85, getWest: () => -180, getEast: () => 180}),
    getContainer: () => ({classList: {add() {}, remove() {}}}), on() {}, off() {}};
  const sites = G.createSiteLayer({map, L, el, style: {}});
  const area = {id: "area-1", name: "Pluto’s Cave planning area", kind: "Lava tube", lat: LAT, lon: LNG, radius_m: 250,
    status: "public", access: "Trail", sources: [{url: "https://www.fs.usda.gov/x"}]};
  const T = {overview: {active: () => false, set() {}}, map, el, sites, mapPoint: {}, mapCluster: {}, hasMapFilter: () => false, view: () => "", user: () => null,
    api: async () => ({sites: [area], next_offset: null}), guard: fn => Promise.resolve().then(fn), btn: () => new Element("button"),
    link: () => new Element("a"), message() {}, viewContext: () => () => true, backHash: () => "/"};
  const context = {window: {TerraApp: T}, L: {...L, latLngBounds: () => ({getCenter: () => ({})})},
    document: {getElementById: id => elements[id]}, location: {hash: "#/"}, console};
  vm.runInNewContext(source, context);
  return context.window.TerraSources.load().then(() => {
    context.window.TerraSources.sync();
    const entries = sites.groups().flat();
    assert.deepEqual(entries.map(e => [e.layer, e.id, e.href, e.url]), [["area", "area-1", "#/source/area-1", "https://www.fs.usda.gov/x"]]);
    const areasLayer = layers[1];
    assert.equal(areasLayer.items.length, 2, "a lone area still draws its radius and center");
    sites.publish("catalog", [{layer: "catalog", id: "osm-1", name: "Pluto's Cave", lat: LAT, lng: LNG, type: "Cave",
      target: layers[1], draw() {}}]);
    assert.equal(areasLayer.items.length, 0, "the grouped area's own symbols are removed");
    assert.equal(hitsOf(layers[0]).length, 1);
    zoom = 6;
    context.window.TerraSources.sync();
    assert.equal(sites.groups().flat().filter(e => e.layer === "area").length, 0, "wide zoom keeps the existing area clustering");
  });
});
