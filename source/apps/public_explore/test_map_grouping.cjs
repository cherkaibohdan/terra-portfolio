"use strict";

// Dense-area visual grouping: alike catalog features close together (named differently,
// generic like "Adit", or unlabelled) share one small dot, bounded so nothing chains,
// while same-site identity, survey-area radii, Terra places and every record's own
// name, access and link stay separate.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const G = require("./static/site_groups.js");

const north = (lat, m) => lat + m / 111320;
const east = (lat, lng, m) => lng + m / (111320 * Math.cos(lat * Math.PI / 180));
const LAT = 39.5, LNG = -106.0; // an invented mining district
const at = (dn, de, lat = LAT, lng = LNG) => ({lat: north(lat, dn), lng: east(lat, lng, de)});
let n = 0;
const rec = (name, dn, de, type = "Mine", extra = {}) => ({layer: "catalog", id: "r" + ++n, name, ...at(dn, de), type,
  label: "USMIN · " + type, href: "#/catalog/r" + n, url: "https://example.org/r" + n, ...extra});
const clustersOf = records => G.visualClusters(G.groupSites(records));
const idsOf = cluster => cluster.flat().map(e => e.id).sort();
const span = records => Math.max(0, ...records.flatMap(a => records.map(b => G.meters(a, b))));
const L = G.limits;

test("a dense mining district of generic 'Adit' records is one cluster, not one 'cave'", () => {
  const adits = Array.from({length: 12}, (_, i) => rec("Adit", (i % 4) * 25, Math.floor(i / 4) * 25));
  const far = rec("Adit", 900, 900);
  const clusters = clustersOf([...adits, far]);
  assert.equal(clusters.length, 2);
  const dense = clusters.find(c => c.flat().length > 1);
  assert.deepEqual(idsOf(dense), adits.map(a => a.id).sort());
  assert.ok(dense.every(group => group.length === 1), "generic names never become one same-site group");
  assert.ok(span(dense.flat()) <= L.VISUAL_SPAN_M * 1.01);
  assert.equal(clusters.find(c => c.flat().includes(far)).flat().length, 1);
  assert.equal(G.groupSites(adits).length, 12, "identity grouping is untouched");
});

test("differently named alike features share a dot; unalike features and distant ones do not", () => {
  const records = [rec("Black Jack Mine", 0, 0), rec("Red Rock Prospect", 30, 20), rec("Lucky Strike Mine", -20, 35),
    rec("Bat Cave", 10, 10, "Cave"), rec("Old Tunnel", 15, -15, "Tunnel"), rec("Silver Lode Mine", 500, 0)];
  const clusters = clustersOf(records);
  const withBlackJack = clusters.find(c => c.flat().includes(records[0]));
  assert.deepEqual(idsOf(withBlackJack), [records[0].id, records[1].id, records[2].id].sort(), "three mines, mixed names");
  for (const other of [records[3], records[4], records[5]]) assert.equal(clusters.find(c => c.flat().includes(other)).flat().length, 1, other.name);
});

test("lava tubes and caves read as one kind; unlabelled same-type points cluster only when dense", () => {
  const unlabelled = [rec("Cave", 0, 0, "Cave"), rec("Cave", 40, 0, "Lava tube"), rec("Cave", 0, 40, "Cave")];
  assert.equal(clustersOf(unlabelled).filter(c => c.flat().length === 3).length, 1);
  assert.equal(clustersOf(unlabelled.slice(0, 2)).every(c => c.flat().length === 1), true, "a pair stays two dots");
  // One identity group of two plus one neighbor is dense enough (3 records).
  const pair = [rec("Cave", 0, 0, "Cave"), rec("Cave", 5, 0, "Cave"), rec("Mystery Hole", 30, 0, "Cave")];
  assert.deepEqual(clustersOf(pair).map(c => c.flat().length), [3]);
});

test("a long line of close records never chains into one wide cluster", () => {
  // 80 adits, 40 m apart: 3.2 km end to end, each within link range of the next.
  const line = Array.from({length: 80}, (_, i) => rec("Adit", 0, i * 40));
  const clusters = clustersOf(line);
  assert.equal(clusters.reduce((sum, c) => sum + c.flat().length, 0), 80, "every record in exactly one cluster");
  assert.ok(clusters.length >= 20, "split into small clusters: " + clusters.length);
  for (const c of clusters) {
    assert.ok(span(c.flat()) <= L.VISUAL_SPAN_M * 1.01, "span " + span(c.flat()));
    assert.ok(c.flat().length <= L.VISUAL_MAX_RECORDS);
  }
});

test("same-name homonyms are capped as well: no site grows beyond its span limit", () => {
  const ridge = Array.from({length: 12}, (_, i) => rec("Bat Cave", 0, i * 450, "Cave"));
  const groups = G.groupSites(ridge);
  assert.ok(groups.length >= 3, "a chain of 450 m homonyms splits: " + groups.length);
  for (const g of groups) assert.ok(span(g) <= L.SITE_SPAN_M * 1.01, "span " + span(g));
  assert.equal(groups.flat().length, 12);
});

test("no merging by name worldwide: far-apart homonyms and far-apart districts stay separate", () => {
  const states = [[39.5, -106], [35.2, -111.6], [44.0, -103.3]];
  const records = states.flatMap(([lat, lng]) => [rec("Bat Cave", 0, 0, "Cave", at(0, 0, lat, lng)),
    rec("Adit", 20, 0, "Mine", at(20, 0, lat, lng)), rec("Adit", 0, 30, "Mine", at(0, 30, lat, lng)),
    rec("Prospect", -30, 10, "Mine", at(-30, 10, lat, lng))]);
  assert.equal(G.groupSites(records).filter(g => g.length > 1).length, 0);
  const clusters = G.visualClusters(G.groupSites(records)).filter(c => c.flat().length > 1);
  assert.equal(clusters.length, 3, "one dense mining cluster in each state, none across states");
  for (const c of clusters) assert.equal(c.flat().length, 3);
});

test("survey areas keep their radius and identity: never absorbed, never pulled across names", () => {
  const mines = [rec("Adit", 0, 0), rec("Adit", 30, 0), rec("Adit", 0, 30), rec("Adit", 30, 30)];
  const unrelated = {layer: "area", id: "area-1", name: "Gold Hill search area", ...at(15, 15), type: "Mine", radius_m: 250,
    label: "Survey area · 250 m radius", href: "#/source/area-1"};
  const place = {layer: "place", id: "place-1", name: "My notes", ...at(15, 15), type: "Mine", label: "Terra place", href: "#/place/place-1"};
  const clusters = clustersOf([...mines, unrelated, place]);
  const mineCluster = clusters.find(c => c.flat().includes(mines[0]));
  assert.equal(mineCluster.flat().length, 4, "only the catalog points cluster");
  assert.deepEqual(clusters.find(c => c.flat().includes(unrelated)).flat(), [unrelated]);
  assert.deepEqual(clusters.find(c => c.flat().includes(place)).flat(), [place]);
  // A same-name survey area still joins its site by name, scaled by its radius.
  const site = [rec("Gold Hill Mine", 0, 0), rec("Gold Hill Mine", 20, 10)];
  const area = {layer: "area", id: "area-2", name: "Gold Hill Mine planning area", ...at(400, 300), type: "Mine", radius_m: 800,
    label: "Survey area", href: "#/source/area-2"};
  const groups = G.groupSites([...site, area]);
  assert.equal(groups.length, 1);
  assert.ok(G.meters(G.anchor(groups[0]), area) > 400, "the dot stays on the point records, not the area center");
  // The area's own radius is never part of a record: nothing here edits radius_m.
  assert.equal(area.radius_m, 800);
});

test("a cluster never exceeds its record limit and keeps every record once", () => {
  const blob = Array.from({length: 200}, (_, i) => rec("Adit", (i % 14) * 7, Math.floor(i / 14) * 7));
  const clusters = clustersOf(blob);
  assert.equal(clusters.reduce((sum, c) => sum + c.flat().length, 0), 200);
  assert.equal(new Set(clusters.flatMap(idsOf)).size, 200);
  for (const c of clusters) assert.ok(c.flat().length <= L.VISUAL_MAX_RECORDS, c.flat().length);
});

test("results do not depend on the order records arrive in", () => {
  const records = [];
  let seed = 11;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 300; i++) records.push(rec(i % 3 ? "Adit" : "Mine " + (i % 7), rand() * 400, rand() * 400, i % 5 ? "Mine" : "Cave"));
  const shape = list => clustersOf(list).map(c => c.map(g => g.map(e => e.id).sort().join("|")).sort().join("||")).sort();
  const reversed = records.slice().reverse(), shuffled = records.slice().sort(() => rand() - 0.5);
  assert.deepEqual(shape(reversed), shape(records));
  assert.deepEqual(shape(shuffled), shape(records));
});

test("a nationwide-sized catalog groups quickly and keeps every invariant", () => {
  let seed = 5;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const all = [];
  // 40 districts of dense unlabelled and generic features plus 8000 scattered records.
  for (let d = 0; d < 40; d++) {
    const lat = 32 + rand() * 14, lng = -120 + rand() * 40;
    for (let i = 0; i < 150; i++) all.push(rec(i % 2 ? "Adit" : "", rand() * 900, rand() * 900, i % 7 ? "Mine" : "Cave", at(rand() * 900, rand() * 900, lat, lng)));
  }
  for (let i = 0; i < 8000; i++) all.push(rec(i % 11 ? "Mine " + (i % 400) : "Bat Cave", 0, 0, "Mine", {lat: 32 + rand() * 14, lng: -120 + rand() * 40}));
  const started = Date.now(), groups = G.groupSites(all), clusters = G.visualClusters(groups), took = Date.now() - started;
  assert.ok(took < 8000, `${all.length} records took ${took} ms`);
  assert.equal(clusters.flat(2).length, all.length, "every record appears once");
  assert.equal(new Set(clusters.flat(2).map(e => e.id)).size, all.length);
  for (const c of clusters) {
    const records = c.flat();
    assert.ok(records.length <= L.VISUAL_MAX_RECORDS || c.length === 1);
    if (c.length > 1) assert.ok(span(records) <= L.VISUAL_SPAN_M * 1.01 || span(records) <= Math.max(...c.map(g => span(g))) * 1.01);
  }
  for (const g of groups) assert.ok(g.length === 1 || span(g) <= L.SITE_SPAN_M * 1.01);
  assert.ok(clusters.filter(c => c.flat().length > 1).length >= 40, "dense districts were found");
});

// ---- map layer ----
function mapFixture() {
  const layers = [];
  const drawing = (coordinates, options) => ({coordinates, options,
    addTo(layer) { layer.items.push(this); return this; },
    bindTooltip(node) { this.tooltip = node; return this; },
    bindPopup(node) { this.popup = node; return this; }, getPopup() { return {update: () => (this.updated = (this.updated || 0) + 1), options: {}}; }});
  const L2 = {layerGroup() {
    const layer = {items: [], addTo() { return this; }, clearLayers() { this.items = []; }, removeLayer(item) { this.items = this.items.filter(x => x !== item); }};
    layers.push(layer);
    return layer;
  }, circleMarker: drawing};
  class Element {
    constructor(tag, text = "", cls = "") { Object.assign(this, {tagName: tag, textContent: text, className: cls, children: []}); }
    append(...c) { this.children.push(...c); }
    setAttribute() {}
  }
  return {L: L2, el: (tag, text, cls) => new Element(tag, text, cls), layers};
}
const walk = node => [node, ...(node?.children || []).flatMap(walk)];
const hitsOf = layer => layer.items.filter(x => x.options.className === "site-hit");
const popupOf = marker => (typeof marker.popup === "function" ? marker.popup() : marker.popup);

test("a dense cluster draws one dot; its popup lists each record with its own name, access, source and link", () => {
  const {L: L2, el, layers} = mapFixture();
  const sites = G.createSiteLayer({map: {getZoom: () => 16}, L: L2, el, style: {radius: 5}});
  const mines = [rec("Adit", 0, 0), rec("Black Jack Mine", 20, 10, "Mine", {access: "Private"}), rec("Adit", 35, 0), rec("Prospect", 0, 40)];
  const lone = rec("Adit", 700, 0);
  const drawn = [];
  sites.publish("catalog", [...mines, lone].map(e => ({...e, draw: () => drawn.push(e.id)})));
  assert.deepEqual(drawn, [lone.id], "only the unrelated record draws its own symbol");
  const [hit] = hitsOf(layers[0]);
  assert.equal(hitsOf(layers[0]).length, 1);
  assert.equal(hit.tooltip.textContent, "4 nearby records · Mine");
  const links = walk(popupOf(hit)).filter(x => x.tagName === "a").map(a => a.href);
  for (const m of mines) assert.ok(links.includes(m.href) && links.includes(m.url), m.name);
  assert.match(walk(popupOf(hit)).map(x => x.textContent || "").join(" "), /Black Jack Mine/);
  assert.match(walk(popupOf(hit)).map(x => x.textContent || "").join(" "), /USMIN · Mine · Private/);
  assert.equal(popupOf(hit), popupOf(hit), "the same popup node is reused until the next redraw");
  assert.equal(sites.groups().filter(g => g.length > 1).length, 0, "lists and cards see no merged site");
  assert.equal(sites.clusters().filter(c => c.flat().length > 1).length, 1);
  assert.ok(sites.covers(mines[1]) && !sites.covers(lone));
});

test("the dot stays put when part of a cluster is off screen (context) and when the view changes", () => {
  const {L: L2, el, layers} = mapFixture();
  const sites = G.createSiteLayer({map: {getZoom: () => 16}, L: L2, el, style: {}});
  const mines = Array.from({length: 6}, (_, i) => rec("Adit", (i % 3) * 30, Math.floor(i / 3) * 30));
  sites.publish("catalog", mines.map(e => ({...e, draw() {}})));
  const full = hitsOf(layers[0])[0].coordinates;
  sites.publish("catalog", mines.slice(0, 2).map(e => ({...e, draw() {}})));
  sites.context("catalog", mines);
  const clipped = hitsOf(layers[0]);
  assert.equal(clipped.length, 1, "records just off screen still join the dot");
  assert.deepEqual(clipped[0].coordinates, full);
  assert.match(clipped[0].tooltip.textContent, /^6 nearby records/);
});

test("popup opening announces itself to other map modules with plain record copies", () => {
  const sent = [];
  const saved = {document: globalThis.document, CustomEvent: globalThis.CustomEvent};
  globalThis.document = {dispatchEvent: event => sent.push(event)};
  globalThis.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init.detail; } };
  try {
    const {L: L2, el, layers} = mapFixture();
    const sites = G.createSiteLayer({map: {getZoom: () => 16}, L: L2, el, style: {}});
    const mines = [rec("Adit", 0, 0), rec("Adit", 20, 0), rec("Adit", 0, 20)];
    sites.publish("catalog", mines.map(e => ({...e, draw() {}, item: {secret: 1}})));
    assert.equal(sent.length, 0, "nothing is built until a popup opens");
    const popup = popupOf(hitsOf(layers[0])[0]);
    assert.equal(sent.length, 1);
    const {type, detail} = sent[0];
    assert.equal(type, "terra:site-popup");
    assert.equal(detail.container, popup);
    assert.equal(detail.kind, "cluster");
    assert.equal(detail.title, "3 nearby records");
    assert.deepEqual(detail.records.map(r => r.id).sort(), mines.map(m => m.id).sort());
    assert.deepEqual(Object.keys(detail.records[0]).sort(), ["access", "href", "id", "label", "lat", "layer", "lng", "name", "type", "url"]);
    detail.refresh();
    assert.equal(hitsOf(layers[0])[0].updated, 1, "refresh re-measures the open popup");
    popupOf(hitsOf(layers[0])[0]);
    assert.equal(sent.length, 1, "reading the popup again does not announce again");
  } finally {
    globalThis.document = saved.document;
    globalThis.CustomEvent = saved.CustomEvent;
    if (saved.document === undefined) delete globalThis.document;
    if (saved.CustomEvent === undefined) delete globalThis.CustomEvent;
  }
});

test("numbered generic labels are not names: 'Adit 2' twice does not merge by name", () => {
  const two = [rec("Adit 2", 0, 0), rec("Adit 2", 300, 0)];
  assert.equal(G.groupSites(two).length, 2);
  assert.equal(G.siteKey("Shaft #7"), "");
  assert.equal(G.siteKey("Open Pit"), "");
  assert.notEqual(G.siteKey("Gold Hill Mine"), "");
});
