const test = require("node:test");
const assert = require("node:assert/strict");
const { watch } = require("./static/tile_recovery.js");

function setup() {
  const events = new Map(), timers = new Map();
  const layer = { events: {}, redraws: 0,
    on(name, fn) { this.events[name] = fn; },
    redraw() { this.redraws++; },
    emit(name, tile) { this.events[name]({ tile }); },
  };
  let active = true, next = 0, names = [];
  const map = { hasLayer: () => active, on: (name, fn) => events.set(name, fn) };
  const recovery = watch(map, [{ layer, name: "Elevation" }], n => names = n,
    (fn, delay) => { timers.set(++next, { fn, delay }); return next; }, id => timers.delete(id));
  const tile = { src: "https://example.invalid/tile?format=jpg", isConnected: true };
  function tick() {
    const [id, timer] = timers.entries().next().value;
    timers.delete(id); timer.fn(); return timer.delay;
  }
  return { layer, tile, timers, tick, recovery, names: () => names,
    remove() { active = false; events.get("layerremove")({ layer }); } };
}

test("transient failures retry twice with a delay and success clears the error", () => {
  const s = setup();
  s.layer.emit("tileerror", s.tile);
  assert.deepEqual(s.names(), []);
  assert.equal(s.tick(), 800);
  assert.equal(new URL(s.tile.src).searchParams.get("format"), "jpg");
  assert.equal(new URL(s.tile.src).searchParams.get("_terra_retry"), "1");
  s.layer.emit("tileerror", s.tile); assert.equal(s.tick(), 2400);
  s.layer.emit("tileerror", s.tile); assert.deepEqual(s.names(), ["Elevation"]);
  s.layer.emit("tileload", s.tile); assert.deepEqual(s.names(), []);
});
test("unloading a tile cancels its pending retry", () => {
  const s = setup(); s.layer.emit("tileerror", s.tile);
  s.layer.emit("tileunload", s.tile); assert.equal(s.timers.size, 0);
  assert.equal(s.tile.src, "https://example.invalid/tile?format=jpg");
});
test("switching layers cancels work and clears the removed layer's failure", () => {
  const s = setup(); s.layer.emit("tileerror", s.tile); s.tick();
  s.layer.emit("tileerror", s.tile); s.tick(); s.layer.emit("tileerror", s.tile);
  s.remove(); assert.deepEqual(s.names(), []);
  s.layer.emit("tileerror", s.tile); assert.equal(s.timers.size, 0);
});
test("manual retry resets failures and redraws only active layers", () => {
  const s = setup(); s.layer.emit("tileerror", s.tile); s.tick();
  s.layer.emit("tileerror", s.tile); s.tick(); s.layer.emit("tileerror", s.tile);
  s.recovery.retry(); assert.deepEqual(s.names(), []); assert.equal(s.layer.redraws, 1);
  s.remove(); s.recovery.retry(); assert.equal(s.layer.redraws, 1);
});
