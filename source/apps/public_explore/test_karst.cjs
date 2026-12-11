const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { watch } = require("./static/tile_recovery.js");

function setup() {
  class Events {
    constructor() { this.events = new Map(); }
    on(names, fn) {
      for (const name of names.split(" ")) {
        if (!this.events.has(name)) this.events.set(name, []);
        this.events.get(name).push(fn);
      }
    }
    emit(name, value) { for (const fn of this.events.get(name) || []) fn(value); }
  }
  class Tile extends Events {
    constructor(url, options) { super(); this.url = url; this.options = options; this.redraws = 0; }
    redraw() { this.redraws++; }
  }
  Tile.extend = methods => {
    class Extended extends Tile {}
    Object.assign(Extended.prototype, methods);
    return Extended;
  };
  const map = new Events();
  Object.assign(map, {
    active: new Set(), zoom: 9, inRegion: false,
    hasLayer(layer) { return this.active.has(layer); },
    addLayer(layer) {
      if (this.active.has(layer)) return;
      this.active.add(layer);
      if (layer.children) { layer.map = this; for (const child of layer.children) this.addLayer(child); }
    },
    removeLayer(layer) {
      if (!this.active.has(layer)) return;
      this.active.delete(layer);
      if (layer.children) { for (const child of [...layer.children]) this.removeLayer(child); layer.map = null; }
      this.emit("layerremove", { layer });
    },
    getZoom() { return this.zoom; },
    getBounds() { return { intersects: () => this.inRegion }; },
  });
  const L = {
    TileLayer: Tile, tileLayer: (url, options) => new Tile(url, options),
    latLngBounds: bounds => bounds,
    layerGroup() {
      return {
        children: new Set(), map: null,
        hasLayer(child) { return this.children.has(child); },
        addLayer(child) { this.children.add(child); if (this.map) this.map.addLayer(child); return this; },
        removeLayer(child) { this.children.delete(child); if (this.map) this.map.removeLayer(child); return this; },
        addTo(m) { m.addLayer(this); return this; },
      };
    },
  };
  let next = 0, names = [];
  const timers = new Map();
  const window = { L, TerraTiles: { watch: (m, sources, cb) => watch(m, sources, cb,
    fn => { timers.set(++next, fn); return next; }, id => timers.delete(id)) } };
  vm.runInNewContext(fs.readFileSync(require.resolve("./static/karst_layers.js"), "utf8"), { window, URLSearchParams });
  const controller = window.TerraKarst.create(map, failures => { names = Array.from(failures); });
  const national = [...controller.layer.children];
  controller.setEnabled(true);
  function enterVirginia() { map.zoom = 12; map.inRegion = true; map.emit("moveend"); }
  function failure(layer) {
    const tile = { src: "https://example.invalid/tile", isConnected: true };
    for (let i = 0; i < 3; i++) {
      layer.emit("tileerror", { tile });
      for (const [id, fn] of [...timers]) { timers.delete(id); fn(); }
    }
    return tile;
  }
  return { controller, map, national, failure, enterVirginia, names: () => names,
    detail: () => [...controller.layer.children].find(layer => layer.options.minZoom === 11) };
}

test("newer national geology is immediate and uses actual native zoom 14", () => {
  const s = setup();
  assert.equal(s.national.length, 3);
  assert(s.national.every(layer => layer.options.maxNativeZoom === 14 && s.map.hasLayer(layer)));
  assert(s.national.every(layer => layer.options.maxZoom === 19));
  assert(![...s.map.active].some(layer => layer.url?.includes("uskarst/")));
});

test("Virginia detail is automatic only at useful zoom and within its region", () => {
  const s = setup();
  s.map.inRegion = true; s.map.emit("moveend"); assert.equal(s.detail(), undefined);
  s.enterVirginia(); const detail = s.detail(); assert(detail && s.map.hasLayer(detail));
  const query = new URL(detail.getTileUrl({ x: 0, y: 0, z: 0 })).searchParams;
  assert.equal(query.get("layers"), "show:5"); assert.equal(query.get("imageSR"), "3857");
  assert.equal(query.get("size"), "256,256");
  const bbox = query.get("bbox").split(",").map(Number);
  assert(Math.abs(bbox[0] + 20037508.342789244) < 0.01);
  assert(Math.abs(bbox[3] - 20037508.342789244) < 0.01);
  s.map.inRegion = false; s.map.emit("moveend"); assert(!s.map.hasLayer(detail));
});

test("state-service failure preserves national geology and manual retry restores detail", () => {
  const s = setup(); s.enterVirginia(); const detail = s.detail(); s.failure(detail);
  assert(!s.map.hasLayer(detail)); assert.deepEqual(s.names(), ["Virginia sinkholes"]);
  assert(s.national.every(layer => s.map.hasLayer(layer)));
  assert.match(s.controller.description(), /detail unavailable/);
  s.controller.retry(); assert(s.map.hasLayer(detail)); assert.deepEqual(s.names(), []);
  assert(detail.redraws > 0);
});

test("failed national tiles reveal the existing overview and success removes fallback", () => {
  const s = setup(); const tile = s.failure(s.national[0]);
  assert([...s.map.active].some(layer => layer.url?.includes("uskarst/")));
  assert.match(s.controller.description(), /fallback active/);
  s.national[0].emit("tileload", { tile });
  assert(![...s.map.active].some(layer => layer.url?.includes("uskarst/")));
  assert.deepEqual(s.names(), []);
});

test("disabling clears errors and removes all karst overlays", () => {
  const s = setup(); s.enterVirginia(); s.failure(s.detail());
  s.controller.setEnabled(false); assert.deepEqual(s.names(), []);
  assert.equal(s.map.active.size, 0);
  s.controller.setEnabled(true); assert(s.national.every(layer => s.map.hasLayer(layer)));
});
