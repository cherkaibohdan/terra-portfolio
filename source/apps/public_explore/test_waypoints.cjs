const test = require("node:test");
const assert = require("node:assert/strict");
const W = require("./static/waypoints.js");

const fc = (...features) => ({ type: "FeatureCollection", features });
const pt = (coordinates, properties = {}) => ({
  type: "Feature", geometry: { type: "Point", coordinates }, properties,
});
const ln = (coordinates, properties = {}) => ({
  type: "Feature", geometry: { type: "LineString", coordinates }, properties,
});
function twoPoints() {
  let g = fc();
  g = W.addPoint(g, { name: "Upper", role: "entrance", coordinates: [-86.1, 37.1] }).geometry;
  g = W.addPoint(g, { name: "Lower", role: "exit", coordinates: [-86.2, 37.2] }).geometry;
  return g;
}
const frozen = (g) => JSON.stringify(g);

test("legacy points become entrances with stable, non-name ids", () => {
  const input = fc(pt([1, 2], { kind: "entrance", name: "pt-9" }), pt([3, 4]), ln([[1, 2], [3, 4]], { name: "old" }));
  const before = frozen(input);
  const a = W.normalize(input).geometry, b = W.normalize(input).geometry;
  assert.equal(frozen(input), before);
  assert.deepEqual(a, b);
  const [p1, p2, line] = a.features;
  assert.deepEqual([p1.properties.role, p2.properties.role], ["entrance", "entrance"]);
  assert.match(p1.properties.id, /^[A-Za-z0-9_-]{1,64}$/);
  assert.notEqual(p1.properties.id, p2.properties.id);
  assert.notEqual(p1.properties.id, p1.properties.name);
  assert.equal(p2.properties.confidence, "unverified");
  assert.equal("from" in line.properties, false);
  assert.equal(line.properties.kind, "passage");
});

test("valid ids are kept; invalid and duplicate ids are replaced", () => {
  const { geometry, warnings } = W.normalize(fc(
    pt([0, 0], { id: "pt-3", role: "exit" }),
    pt([1, 1], { id: "pt-3" }),
    pt([2, 2], { id: "has space", role: "bogus" }),
  ));
  const ids = geometry.features.map((f) => f.properties.id);
  assert.equal(ids[0], "pt-3");
  assert.equal(new Set(ids).size, 3);
  ids.forEach((id) => assert.match(id, /^[A-Za-z0-9_-]{1,64}$/));
  assert.equal(geometry.features[0].properties.role, "exit");
  assert.equal(geometry.features[2].properties.role, "entrance");
  assert.equal(warnings.length, 2);
});

test("connect builds a two-coordinate line between the referenced points", () => {
  const g = twoPoints(), [a, b] = W.points(g);
  const next = W.connect(g, a.properties.id, b.properties.id);
  const [link] = W.connections(next);
  assert.deepEqual(link.geometry.coordinates, [a.geometry.coordinates, b.geometry.coordinates]);
  assert.equal(link.properties.from, a.properties.id);
  assert.equal(link.properties.to, b.properties.id);
  assert.equal(link.properties.kind, "passage");
  assert.equal(link.properties.confidence, "unverified");
  assert.equal(link.properties.name, "Upper to Lower");
  assert.equal(W.connections(g).length, 0, "input not mutated");
});

test("repeated, reversed, self and missing connections are rejected without mutation", () => {
  const g = twoPoints(), [a, b] = W.points(g).map((f) => f.properties.id);
  const linked = W.connect(g, a, b), before = frozen(linked);
  assert.throws(() => W.connect(linked, a, b), /already connected/);
  assert.throws(() => W.connect(linked, b, a), /already connected/);
  assert.throws(() => W.connect(linked, a, a), /different/);
  assert.throws(() => W.connect(linked, a, "pt-99"), /no longer exists/);
  assert.throws(() => W.connect(linked, "", b), /Choose two/);
  assert.equal(frozen(linked), before);
});

test("removing a point removes its connections and nothing else", () => {
  let g = twoPoints();
  g = W.addPoint(g, { name: "Junction", role: "waypoint", coordinates: [-86.3, 37.3] }).geometry;
  const [a, b, c] = W.points(g).map((f) => f.properties.id);
  g = W.connect(g, a, c);
  g = W.connect(g, c, b);
  g = W.connect(g, a, b);
  g = W.addLine(g, [[0, 0], [1, 1]], { name: "Freehand" });
  assert.equal(W.linksTo(g, c), 2);
  const before = frozen(g);
  const index = g.features.findIndex((f) => f.properties.id === c);
  const next = W.removeFeature(g, index);
  assert.equal(frozen(g), before);
  assert.deepEqual(W.points(next).map((f) => f.properties.id), [a, b]);
  assert.deepEqual(W.connections(next).map((f) => [f.properties.from, f.properties.to]), [[a, b]]);
  assert.ok(next.features.some((f) => f.properties.name === "Freehand"));
  // Every remaining connection still resolves.
  const ids = new Set(W.points(next).map((f) => f.properties.id));
  W.connections(next).forEach((f) => assert.ok(ids.has(f.properties.from) && ids.has(f.properties.to)));
});

test("rename and role edits validate and leave the input unchanged on rejection", () => {
  const g = twoPoints(), [a, b] = W.points(g).map((f) => f.properties.id);
  let linked = W.connect(g, a, b);
  const before = frozen(linked);
  assert.throws(() => W.renamePoint(linked, a, "   "), /empty/);
  assert.throws(() => W.setRole(linked, a, "sump"), /Entrance, Exit or Waypoint/);
  assert.throws(() => W.renamePoint(linked, "nope", "X"), /no longer exists/);
  assert.equal(frozen(linked), before);
  linked = W.renamePoint(linked, a, "Main");
  assert.equal(W.connections(linked)[0].properties.name, "Main to Lower");
  assert.equal(W.points(linked)[0].properties.id, a, "rename keeps the id");
  assert.equal(W.setRole(linked, b, "waypoint").features[1].properties.role, "waypoint");
});

test("addPoint requires a name and a valid role", () => {
  assert.throws(() => W.addPoint(fc(), { name: " ", coordinates: [0, 0] }), /Name/);
  assert.throws(() => W.addPoint(fc(), { name: "A", role: "door", coordinates: [0, 0] }), /Entrance/);
  assert.throws(() => W.addPoint(fc(), { name: "A", coordinates: [200, 0] }), /longitude/);
});

test("malformed imports throw readable errors", () => {
  for (const [bad, pattern] of [
    [null, /FeatureCollection/],
    [{ type: "Feature" }, /FeatureCollection/],
    [fc({ type: "Feature", geometry: { type: "GeometryCollection" } }), /supported types/],
    [fc(pt(["a", 1])), /longitude, latitude/],
    [fc(ln([[0, 0]])), /at least 2/],
    [fc({ type: "Feature", geometry: { type: "Polygon", coordinates: [[[0, 0], [0, 1], [1, 1], [1, 0]]] } }), /closed/],
    [fc(pt([0, 0], "text")), /properties/],
    [fc(...Array.from({ length: 201 }, () => pt([0, 0]))), /200/],
    [fc(ln(Array.from({ length: 10001 }, (_, i) => [0, i / 1e4]))), /10,000/],
  ])
    assert.throws(() => W.normalize(bad), pattern);
});

test("imported connections with broken refs or geometry become plain passages", () => {
  const { geometry, warnings } = W.normalize(fc(
    pt([0, 0], { id: "a" }), pt([1, 1], { id: "b" }),
    ln([[0, 0], [1, 1]], { name: "good", from: "a", to: "b" }),
    ln([[1, 1], [0, 0]], { name: "reverse duplicate", from: "b", to: "a" }),
    ln([[0, 0], [2, 2]], { name: "wrong end", from: "a", to: "b" }),
    ln([[0, 0], [1, 1]], { name: "missing", from: "a", to: "zzz" }),
    ln([[0, 0], [0, 0]], { name: "self", from: "a", to: "a" }),
  ));
  assert.deepEqual(W.connections(geometry).map((f) => f.properties.name), ["good"]);
  assert.equal(warnings.length, 4);
  for (const f of geometry.features.slice(3)) assert.equal("from" in f.properties || "to" in f.properties, false);
});

test("addLine and connect respect the shared feature limit", () => {
  let g = fc(...Array.from({ length: 199 }, (_, i) => pt([0, i / 1000], { id: "p" + i, name: "P" + i })));
  g = W.normalize(g).geometry;
  g = W.connect(g, "p0", "p1");
  assert.equal(g.features.length, 200);
  const before = frozen(g);
  assert.throws(() => W.connect(g, "p1", "p2"), /200/);
  assert.throws(() => W.addLine(g, [[0, 0], [1, 1]], {}), /200/);
  assert.equal(frozen(g), before);
});
