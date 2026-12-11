"use strict";

// Lifecycle regressions for the shared-map source module. These exercise the
// shipped script through its public interface; visual QA still uses the browser.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const source = readFileSync(join(__dirname, "static/source_areas.js"), "utf8");

class Element {
  constructor(tag, text = "", cls = "") {
    this.tagName = tag;
    this.textContent = text;
    this.className = cls;
    this.children = [];
    this.value = "";
    this.files = [];
    this.events = {};
    this.attributes = {};
    const classes = new Set();
    this.classList = {add: name => classes.add(name), remove: name => classes.delete(name)};
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.events[key] = callback; }
  reportValidity() { return !walk(this).some(node => node.required && node.value === ""); }
  get valueAsNumber() { return Number(this.value); }
}
function walk(node) { return [node, ...(node.children || []).flatMap(walk)]; }
function content(node) { return walk(node).map(part => part.textContent || "").join(" "); }
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}
function site(extra = {}) {
  return {id: "source-a", name: "Published survey", kind: "Cave", lat: 36, lon: -85,
    radius_m: 1800, status: "public", owner: false, sensitive: false,
    summary: "Visitor information.", uncertainty_method: "Area estimate from a published map.",
    sources: [{title: "Survey", url: "https://example.org/survey", kind: "government", locator: "p. 5", excerpt: ""}],
    ...extra};
}

async function fixture({user = null, sites = [site()], zoom = 12, hosted = false} = {}) {
  const elements = Object.fromEntries(["search", "type", "access", "source-areas-list", "detail"]
    .map(id => [id, new Element("div")]));
  const layers = [];
  const active = new Set();
  const jobs = [];
  const requests = [];
  const notices = [];
  const mapEvents = {};
  const location = {hash: "#/"};
  const document = {title: "Terra", getElementById: id => elements[id]};
  const container = new Element("div");
  let actor = user;
  let handler = async url => url.startsWith("/evidence-sites?") || url === "/evidence-sites"
    ? {sites, next_offset: null} : {site: sites[0], observations: []};
  const map = {
    getZoom: () => zoom,
    project: ([lat, lon]) => ({x: lon * 16, y: lat * 16}),
    hasLayer: layer => active.has(layer),
    removeLayer: layer => active.delete(layer),
    getBounds: () => ({getSouth: () => 0, getNorth: () => 85, getWest: () => -180, getEast: () => 180}),
    getContainer: () => container,
    on: (name, callback) => { mapEvents[name] = callback; },
    off: name => { delete mapEvents[name]; },
    fitBounds() { mapEvents.moveend?.(); },
  };
  function bounds(points = []) {
    return {points, getCenter: () => ({lat:points[0][0], lng:points[0][1]}), extend(value) { points.push(value); return this; }, isValid: () => !!points.length};
  }
  function drawing(kind, coordinates, options) {
    return {kind, coordinates, options, attached: false, addTo(layer) { this.attached = true; layer.items.push(this); return this; },
      bindTooltip(node) { this.tooltip = node; return this; }, on() {},
      bindPopup(node) { this.popup = node; return this; },
      getBounds() {
        if (!this.attached) throw new Error('Leaflet circles need a map before getBounds');
        return {coordinates, radius: options.radius};
      }};
  }
  const L = {
    layerGroup() {
      const layer = {items: [], addTo() { active.add(this); return this; }, clearLayers() { this.items = []; }};
      layers.push(layer);
      return layer;
    },
    circle: (coordinates, options) => drawing("circle", coordinates, options),
    circleMarker: (coordinates, options) => drawing("marker", coordinates, options),
    latLngBounds: bounds,
  };
  const T = {
    overview: {active: () => false, set() {}},
    mapPoint: {fillColor: "#60c9aa", radius: 5}, mapCluster: {fillColor: "#245c50", fillOpacity: .96},
    hostedWorkspace: hosted, privateFilesButton: () => T.btn("Private files", () => {}),
    hasMapFilter: () => Boolean(elements.search.value.trim() || elements.type.value || elements.access.value),
    map, el: (tag, text, cls) => new Element(tag, text, cls),
    api: async (...args) => { requests.push(args); return handler(...args); },
    guard(fn) { const job = Promise.resolve().then(fn).catch(error => notices.push(error.message)); jobs.push(job); return job; },
    btn(label, fn, cls) { const button = new Element("button", label, cls); button.onclick = () => T.guard(fn); return button; },
    deleteButton(label, fn) { return T.btn(label, fn); },
    link: (label, url) => Object.assign(new Element("a", label), {href: url}),
    message: value => notices.push(value),
    view: () => location.hash.split("/")[1] || "",
    user: () => actor,
    backHash: () => "/",
    requireUser: () => false,
    viewContext() {
      const hash = location.hash, user = actor?.id;
      return () => location.hash === hash && actor?.id === user;
    },
  };
  const context = {window: {TerraApp: T}, L, document, location, console};
  vm.runInNewContext(source, context);
  const flush = async () => { for (let index = 0; index < jobs.length; index++) await jobs[index]; };
  await flush();
  return {module: context.window.TerraSources, elements, layers, active, requests, notices, mapEvents, location,
    document, flush, setUser(value) { actor = value; }, setHandler(value) { handler = value; }};
}

test("published sources appear on the map with their uncertainty radius and filter together", async () => {
  const f = await fixture({sites: [site(), site({id: "other", name: "Tunnel source", kind: "Tunnel", lat: 37})]});
  assert.equal(f.layers[0].items.filter(item => item.kind === "circle").length, 2);
  assert.equal(f.layers[0].items[0].options.radius, 1800);
  assert.equal(content(f.elements["source-areas-list"]).trim(), "");
  f.elements.search.value = "Published survey";
  f.module.sync();
  assert.match(content(f.elements["source-areas-list"]), /Published survey/);
  f.elements.search.value = "";
  f.elements.type.value = "Tunnel";
  f.module.sync();
  assert.equal(f.layers[0].items.length, 2);
  assert.doesNotMatch(content(f.elements["source-areas-list"]), /Published survey/);
  f.elements.access.value = "Public";
  f.module.sync();
  assert.equal(f.layers[0].items.length, 0, "source access is not inferred from a free-text summary");
});

test("compact pagination keeps later inventories searchable beyond the old 2000 row cap", async () => {
  const f = await fixture({sites: []});
  f.setHandler(async url => {
    assert.match(url, /^\/evidence-sites\?compact=true/);
    const offset = Number(new URL("https://example.test" + url).searchParams.get("offset") || 0);
    return {sites: Array.from({length: offset < 2000 ? 1000 : 1}, (_, index) =>
      site({id: "inventory-" + (offset + index), name: "Record " + (offset + index),
        lat: 40 + (offset + index) / 100000, sources: undefined})),
      next_offset: offset < 2000 ? offset + 1000 : null};
  });
  await f.module.load();
  f.elements.search.value = "Record 2000";
  f.module.sync();
  assert.match(content(f.elements["source-areas-list"]), /Record 2000/);
  assert.equal(f.layers[0].items.filter(item => item.kind === "circle").length, 1);
});

test("a dense survey leaves other visible regions represented at the drawing limit", async () => {
  const dense = Array.from({length: 800}, (_, index) => site({
    id: "cell-" + index, lat: 39 + index / 10000, lon: -86,
  }));
  const remote = site({id: "distant", lat: 19.4, lon: -155.2});
  const f = await fixture({sites: [...dense, remote]});
  const circles = f.layers[0].items.filter(item => item.kind === "circle");
  assert.equal(circles.length, 750);
  assert.ok(circles.some(item => item.coordinates[1] === remote.lon));
});

test("selected circles survive map movement and disappear when leaving source detail", async () => {
  const f = await fixture();
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  f.module.sync();
  assert.equal(f.layers[1].items.length, 2);
  assert.ok(f.active.has(f.layers[1]));
  f.location.hash = "#/place/another";
  f.module.sync();
  assert.equal(f.layers[1].items.length, 0);
  assert.ok(!f.active.has(f.layers[0]));
});

test("a logout clears cached private source rows before the replacement request", async () => {
  const f = await fixture({user: {id: "owner"}, sites: [site({status: "private", owner: true, name: "Private field note"})]});
  f.location.hash = "#/mine";
  f.module.sync();
  assert.match(content(f.elements["source-areas-list"]), /Private field note/);
  f.setUser(null);
  f.module.sync();
  assert.doesNotMatch(content(f.elements["source-areas-list"]), /Private field note/);
  assert.equal(f.layers[0].items.length, 0);
  assert.equal(f.module.bounds().isValid(), false);
});

test("late authenticated list data is discarded after the account changes", async () => {
  const f = await fixture({user: {id: "owner"}});
  const waiting = deferred();
  f.setHandler(() => waiting.promise);
  const load = f.module.load();
  f.setUser(null);
  waiting.resolve({sites: [site({owner: true, status: "private", name: "Late private note"})], next_offset: null});
  await load;
  assert.doesNotMatch(content(f.elements["source-areas-list"]), /Late private note/);
  assert.equal(f.layers[0].items.length, 0);
});

test("late source detail cannot replace the destination after navigation", async () => {
  const f = await fixture();
  const waiting = deferred();
  f.setHandler(() => waiting.promise);
  f.location.hash = "#/source/source-a";
  const show = f.module.show("source-a");
  f.location.hash = "#/place/another";
  f.elements.detail.replaceChildren(new Element("h2", "Another place"));
  waiting.resolve({site: site(), observations: []});
  await show;
  assert.equal(content(f.elements.detail).trim(), "Another place");
  assert.equal(f.layers[1].items.length, 0);
});

test("Fit map ignores sources in Saved and only includes owned sources in My places", async () => {
  const f = await fixture({user: {id: "owner"}, sites: [site(), site({id: "own", owner: true})]});
  f.location.hash = "#/saved";
  assert.equal(f.module.bounds().isValid(), false);
  f.location.hash = "#/mine";
  const envelope = f.module.bounds();
  assert.equal(envelope.points.length, 2);
  assert.ok(envelope.points[0][0] < 36 && envelope.points[1][0] > 36);
  assert.ok(envelope.points[0][1] < -85 && envelope.points[1][1] > -85);
});

test("observations require a location, stay private, and retain the saved record when an upload fails", async () => {
  const f = await fixture({user: {id: "owner"}});
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  const form = walk(f.elements.detail).find(node => node.tagName === "form");
  const inputs = walk(form).filter(node => node.tagName === "input" && node.type === "number");
  assert.equal(form.reportValidity(), false);
  inputs[0].value = "36.001";
  inputs[1].value = "-85.001";
  inputs[2].value = "20";
  const files = walk(form).find(node => node.type === "file");
  files.files = [{name: "field-photo.jpg", size: 100}];
  f.setHandler(async (url, method, payload) => {
    if (method === "POST" && url.endsWith("/observations")) return {observation: {id: "observation-a"}};
    if (url.endsWith("/files")) throw Error("Upload interrupted");
    if (url.startsWith("/evidence-sites?")) return {sites: [site()], next_offset: null};
    return {site: site(), observations: []};
  });
  form.onsubmit({preventDefault() {}});
  await f.flush();
  const write = f.requests.find(([url, method]) => method === "POST" && url.endsWith("/observations"));
  assert.equal(write[2].lat, 36.001);
  assert.equal(write[2].lon, -85.001);
  assert.equal(write[2].radius_m, 20);
  assert.ok(!f.requests.some(([url]) => url.endsWith("/submit")), "saving never publishes or submits");
  assert.match(f.notices.join(" "), /Observation saved.*Upload interrupted/);
});

test("shared landmark sources use one count marker and links to each actual radius", async () => {
  const f = await fixture({sites: [site(), site({id: "b", name: "Second cave", radius_m: 400}),
    site({id: "c", name: "Third cave", radius_m: 3200})]});
  const circles = f.layers[0].items.filter(item => item.kind === "circle");
  assert.equal(circles.length, 0, "different search radii cannot share one outline");
  const marker = f.layers[0].items.find(item => item.kind === "marker");
  assert.equal(content(marker.tooltip).trim(), "3");
  const links = walk(marker.popup).filter(node => node.tagName === "a");
  assert.equal(links.length, 3);
  assert.equal(links[1].href, "#/source/b");
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  assert.equal(f.layers[1].items[0].options.radius, 1800, "the selected area keeps its own radius");
});

test("the existing access filter includes known source access and treats legacy values as unknown", async () => {
  const f = await fixture({sites: [site({access: "Permit"}), site({id: "b", lat: 37})]});
  f.elements.access.value = "Permit";
  f.module.sync();
  assert.equal(f.layers[0].items.length, 2);
  assert.equal(f.layers[0].items[0].coordinates[0], 36);
  f.elements.access.value = "Unknown";
  f.module.sync();
  assert.equal(f.layers[0].items[0].coordinates[0], 37);
});

test("catalogue prefill creates a private area and retains the original source", async () => {
  const f = await fixture({user: {id: "owner"}});
  const original = site({id: "catalogue-id", name: "A published place", access: "Tour", radius_m: 500});
  f.module.beginCreate(original);
  assert.equal(f.location.hash, "/new-area");
  f.module.showCreate();
  const form = walk(f.elements.detail).find(node => node.tagName === "form");
  assert.equal(form.reportValidity(), true);
  f.setHandler(async (url, method, payload) => {
    if (method === "POST") return {site: site({...payload, id: "created", owner: true, status: "private", version: 1})};
    return {sites: [], next_offset: null};
  });
  form.onsubmit({preventDefault() {}});
  await f.flush();
  const write = f.requests.find(([url, method]) => url === "/evidence-sites" && method === "POST");
  assert.equal(write[2].name, "A published place");
  assert.equal(write[2].radius_m, 500);
  assert.equal(write[2].sources[0].url, original.sources[0].url);
  assert.equal(write[2].access, "Tour");
  assert.ok(!write[2].id && !write[2].version);
  assert.ok(!f.requests.some(([url]) => url.endsWith("/submit")));
  assert.equal(f.location.hash, "/source/created");
});

test("private circle edits send the displayed version and preserve every source field", async () => {
  const original = site({owner: true, status: "private", version: 7, sources: [
    {title: "Source 1", url: "https://example.org/one", source_id: "one", kind: "government", excerpt: "Private source note", locator: "p. 1"},
    {title: "Source 2", url: "https://example.org/two", source_id: "two", kind: "academic", excerpt: "Another note", locator: "p. 2"},
  ]});
  const f = await fixture({user: {id: "owner"}, sites: [original]});
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  const form = walk(f.elements.detail).find(node => node.className.includes("source-area-form"));
  f.setHandler(async (url, method, payload) => {
    if (method === "PUT") return {site: {...original, ...payload, version: 8}};
    if (url.startsWith("/evidence-sites?")) return {sites: [original], next_offset: null};
    return {site: original, observations: []};
  });
  form.onsubmit({preventDefault() {}});
  await f.flush();
  const write = f.requests.find(([url, method]) => method === "PUT");
  assert.equal(write[2].version, 7);
  assert.deepEqual(JSON.parse(JSON.stringify(write[2].sources)), original.sources);
});

test("an account change discards a pending private circle prefill", async () => {
  const f = await fixture({user: {id: "owner"}});
  f.module.beginCreate(site({name: "Private pending label"}));
  f.setUser(null);
  await f.module.load();
  f.setUser({id: "another"});
  f.module.showCreate();
  const values = walk(f.elements.detail).map(node => node.value).join(" ");
  assert.doesNotMatch(values, /Private pending label/);
});

test("new-area map picking survives a pan and is cancelled when leaving the editor", async () => {
  const f = await fixture({user: {id: "owner"}});
  f.module.beginCreate(site());
  f.module.showCreate();
  const pick = walk(f.elements.detail).find(node => node.tagName === "button" && node.textContent === "Pick on map");
  pick.onclick();
  await f.flush();
  assert.equal(typeof f.mapEvents.click, "function");
  f.mapEvents.moveend();
  assert.equal(typeof f.mapEvents.click, "function", "moving the map must not cancel the user's selection");
  f.location.hash = "#/journal";
  f.module.sync();
  assert.equal(f.mapEvents.click, undefined);
});

test("at regional zoom nearby source areas become a single count and keep individual radii on detail", async () => {
  const f = await fixture({zoom: 4, sites: [site(), site({id: "neighbor", lat: 36.001})]});
  assert.equal(f.layers[0].items.length, 1);
  assert.equal(f.layers[0].items[0].tooltip.textContent, "2");
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  assert.equal(f.layers[1].items[0].options.radius, 1800);
});
test("hosted source detail offers private files and retains original citations", async () => {
  const f = await fixture({hosted: true});
  f.location.hash = "#/source/source-a";
  await f.module.show("source-a");
  assert.match(content(f.elements.detail), /Private files/);
  assert.doesNotMatch(content(f.elements.detail), /Sign in|Add observation|Edit search area/);
  assert.ok(walk(f.elements.detail).some(node => node.tagName === "a" && node.href === site().sources[0].url));
});
