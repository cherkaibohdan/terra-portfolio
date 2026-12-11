// Named entrance/exit/waypoint points and straight-line connections in a
// place's GeoJSON FeatureCollection. Every edit returns a new collection and
// leaves its input untouched, so a rejected edit never damages the draft.
// Connections are sketches between two points, not measured routes.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.TerraWaypoints = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";
  const ROLES = ["entrance", "exit", "waypoint"],
    ID = /^[A-Za-z0-9_-]{1,64}$/,
    MAX_FEATURES = 200,
    MAX_COORDINATES = 10000,
    NAME_LIMIT = 120,
    TYPES = ["Point", "LineString", "MultiLineString", "Polygon"];

  const clone = (value) => JSON.parse(JSON.stringify(value));
  const isPoint = (f) => f.geometry.type === "Point";
  const isConnection = (f) =>
    f.geometry.type === "LineString" && "from" in f.properties;
  const sameCoord = (a, b) => a[0] === b[0] && a[1] === b[1];

  function coordinateCount(g) {
    if (g.type === "Point") return 1;
    if (g.type === "LineString") return g.coordinates.length;
    return g.coordinates.reduce((n, part) => n + part.length, 0);
  }
  function checkLimits(geo) {
    if (geo.features.length > MAX_FEATURES)
      throw Error(`Maximum ${MAX_FEATURES} map features`);
    const total = geo.features.reduce(
      (n, f) => n + coordinateCount(f.geometry),
      0,
    );
    if (total > MAX_COORDINATES)
      throw Error(`Maximum ${MAX_COORDINATES.toLocaleString("en")} map points`);
  }
  function position(c, where) {
    if (
      !Array.isArray(c) ||
      c.length < 2 ||
      typeof c[0] !== "number" ||
      typeof c[1] !== "number" ||
      !Number.isFinite(c[0]) ||
      !Number.isFinite(c[1]) ||
      Math.abs(c[0]) > 180 ||
      Math.abs(c[1]) > 90
    )
      throw Error(`${where}: use [longitude, latitude] numbers`);
    return [c[0], c[1]];
  }
  function line(c, where, minimum = 2) {
    if (!Array.isArray(c) || c.length < minimum)
      throw Error(`${where}: needs at least ${minimum} points`);
    return c.map((p) => position(p, where));
  }
  function geometry(g, where) {
    if (!g || typeof g !== "object" || !TYPES.includes(g.type))
      throw Error(`${where}: supported types are ${TYPES.join(", ")}`);
    const c = g.coordinates;
    if (g.type === "Point") return { type: g.type, coordinates: position(c, where) };
    if (g.type === "LineString")
      return { type: g.type, coordinates: line(c, where) };
    if (!Array.isArray(c) || !c.length) throw Error(`${where}: no coordinates`);
    if (g.type === "MultiLineString")
      return { type: g.type, coordinates: c.map((part) => line(part, where)) };
    const rings = c.map((ring) => line(ring, where, 4));
    if (rings.some((r) => !sameCoord(r[0], r[r.length - 1])))
      throw Error(`${where}: polygon rings must be closed`);
    return { type: g.type, coordinates: rings };
  }
  function cleanName(name) {
    return String(name ?? "").trim().slice(0, NAME_LIMIT);
  }
  function nextId(used) {
    let n = 0;
    for (const id of used) {
      const m = /^pt-(\d+)$/.exec(id);
      if (m) n = Math.max(n, Number(m[1]));
    }
    let id;
    do id = "pt-" + ++n;
    while (used.has(id));
    used.add(id);
    return id;
  }
  function autoName(a, b) {
    return cleanName(`${label(a)} to ${label(b)}`);
  }
  function label(point) {
    return point.properties.name || "Unnamed " + point.properties.role;
  }

  // Validates and normalises a FeatureCollection (from the server or a file).
  // Legacy points without a valid id/role become entrances with stable ids;
  // connections whose references do not hold become plain passages.
  // Returns { geometry, warnings }. Throws a readable Error when malformed.
  function normalize(input) {
    if (
      !input ||
      typeof input !== "object" ||
      input.type !== "FeatureCollection" ||
      !Array.isArray(input.features)
    )
      throw Error("Use a GeoJSON FeatureCollection");
    if (input.features.length > MAX_FEATURES)
      throw Error(`Maximum ${MAX_FEATURES} map features`);
    const warnings = [];
    const features = input.features.map((f, i) => {
      const where = `Feature ${i + 1}`;
      if (!f || typeof f !== "object" || f.type !== "Feature")
        throw Error(`${where}: not a GeoJSON Feature`);
      const p = f.properties ?? {};
      if (typeof p !== "object" || Array.isArray(p))
        throw Error(`${where}: properties must be an object`);
      return { type: "Feature", geometry: geometry(f.geometry, where), properties: clone(p) };
    });
    const result = { type: "FeatureCollection", features };
    checkLimits(result);

    const used = new Set(),
      pending = [];
    for (const f of features) {
      const p = f.properties;
      p.name = typeof p.name === "string" ? cleanName(p.name) : "";
      p.access = typeof p.access === "string" && p.access ? p.access : "Unknown";
      p.confidence = typeof p.confidence === "string" && p.confidence ? p.confidence : "unverified";
      p.source_url = typeof p.source_url === "string" ? p.source_url : "";
      if (isPoint(f)) {
        p.kind = "entrance";
        delete p.from;
        delete p.to;
        if (!ROLES.includes(p.role)) p.role = "entrance";
        if (typeof p.id === "string" && ID.test(p.id) && !used.has(p.id)) used.add(p.id);
        else {
          if (p.id !== undefined) warnings.push(`${label(f)}: replaced invalid or duplicate id`);
          pending.push(p);
        }
      } else {
        p.kind = "passage";
        delete p.id;
        delete p.role;
      }
    }
    for (const p of pending) p.id = nextId(used);

    const byId = pointMap(result),
      seen = new Set();
    for (const f of features) {
      const p = f.properties;
      if (isPoint(f) || !("from" in p || "to" in p)) continue;
      const a = byId.get(p.from),
        b = byId.get(p.to),
        c = f.geometry.coordinates,
        key = [p.from, p.to].sort().join("\n");
      const valid =
        f.geometry.type === "LineString" &&
        a && b && a !== b &&
        sameCoord(c[0], a.geometry.coordinates) &&
        sameCoord(c[c.length - 1], b.geometry.coordinates) &&
        !seen.has(key);
      if (valid) seen.add(key);
      else {
        warnings.push(`${p.name || "Connection"}: kept as a plain passage (point links did not match)`);
        delete p.from;
        delete p.to;
      }
    }
    return { geometry: result, warnings };
  }

  function pointMap(geo) {
    const byId = new Map();
    for (const f of geo.features) if (isPoint(f)) byId.set(f.properties.id, f);
    return byId;
  }
  function points(geo) {
    return geo.features.filter(isPoint);
  }
  function connections(geo) {
    return geo.features.filter(isConnection);
  }
  function linksTo(geo, id) {
    return connections(geo).filter(
      (f) => f.properties.from === id || f.properties.to === id,
    ).length;
  }

  function addPoint(geo, { name, role = "entrance", coordinates, access = "Unknown", source_url = "" }) {
    name = cleanName(name);
    if (!name) throw Error("Name the point first");
    if (!ROLES.includes(role)) throw Error("Choose Entrance, Exit or Waypoint");
    const next = clone(geo),
      id = nextId(new Set(points(next).map((f) => f.properties.id)));
    next.features.push({
      type: "Feature",
      geometry: { type: "Point", coordinates: position(coordinates, "Point") },
      properties: { kind: "entrance", id, role, name, access, confidence: "unverified", source_url },
    });
    checkLimits(next);
    return { geometry: next, id };
  }

  function connect(geo, from, to, { access = "Unknown", source_url = "" } = {}) {
    if (!from || !to) throw Error("Choose two points to connect");
    if (from === to) throw Error("Choose two different points");
    const byId = pointMap(geo),
      a = byId.get(from),
      b = byId.get(to);
    if (!a || !b) throw Error("That point no longer exists");
    if (
      connections(geo).some(
        (f) =>
          (f.properties.from === from && f.properties.to === to) ||
          (f.properties.from === to && f.properties.to === from),
      )
    )
      throw Error("Those points are already connected");
    const next = clone(geo);
    next.features.push({
      type: "Feature",
      geometry: {
        type: "LineString",
        coordinates: [a.geometry.coordinates.slice(), b.geometry.coordinates.slice()],
      },
      properties: { kind: "passage", name: autoName(a, b), access, confidence: "unverified", source_url, from, to },
    });
    checkLimits(next);
    return next;
  }

  function addLine(geo, coordinates, properties) {
    const next = clone(geo);
    next.features.push({
      type: "Feature",
      geometry: { type: "LineString", coordinates: line(coordinates, "Passage") },
      properties: { kind: "passage", access: "Unknown", confidence: "unverified", source_url: "", ...properties, name: cleanName(properties?.name) },
    });
    checkLimits(next);
    return next;
  }

  // Renames a point; connection names still generated from the old name follow.
  function renamePoint(geo, id, name) {
    name = cleanName(name);
    if (!name) throw Error("Point name cannot be empty");
    const next = clone(geo),
      byId = pointMap(next),
      target = byId.get(id);
    if (!target) throw Error("That point no longer exists");
    const before = new Map([...byId].map(([k, f]) => [k, clone(f)]));
    target.properties.name = name;
    for (const f of connections(next)) {
      const { from, to } = f.properties;
      if (from !== id && to !== id) continue;
      if (before.has(from) && before.has(to) && f.properties.name === autoName(before.get(from), before.get(to)))
        f.properties.name = autoName(byId.get(from), byId.get(to));
    }
    return next;
  }

  function setRole(geo, id, role) {
    if (!ROLES.includes(role)) throw Error("Choose Entrance, Exit or Waypoint");
    const next = clone(geo),
      target = pointMap(next).get(id);
    if (!target) throw Error("That point no longer exists");
    target.properties.role = role;
    return next;
  }

  // Removes the feature at index; removing a point also removes its connections.
  function removeFeature(geo, index) {
    const f = geo.features[index];
    if (!f) throw Error("That map feature no longer exists");
    const id = isPoint(f) ? f.properties.id : null;
    const next = clone(geo);
    next.features = next.features.filter(
      (g, i) =>
        i !== index &&
        !(id && isConnection(g) && (g.properties.from === id || g.properties.to === id)),
    );
    return next;
  }

  return { ROLES, normalize, points, connections, linksTo, label, addPoint, connect, addLine, renamePoint, setRole, removeFeature, checkLimits };
});
