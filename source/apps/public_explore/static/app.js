"use strict";
const $ = (id) => document.getElementById(id);
let session = { user: null, csrf: null },
  places = [],
  saved = [],
  selected = null,
  draft = null,
  drawMode = null,
  drawPoints = [],
  authMode = "login",
  routeGeneration = 0,
  dirty = false,
  editorHash = null,
  afterAuth = null;
const W = TerraWaypoints,
  ROLE_LABELS = { entrance: "Entrance", exit: "Exit", waypoint: "Waypoint" },
  // Marked points are user-placed, never surveyed or verified.
  PRECISION_LABELS = {
    regional: "Approximate area · not an entrance",
    exact: "Marked point · accuracy unverified",
  };
function precisionLabel(p) {
  return PRECISION_LABELS[p.precision === "regional" ? "regional" : "exact"];
}
const map = L.map("map").setView(...(new URLSearchParams(location.search).get("area") === "austin" ? [[30.25, -97.84], 12] : [[38.7, -96], 4])),
  pins = L.layerGroup().addTo(map),
  features = L.layerGroup().addTo(map),
  draftPin = L.layerGroup().addTo(map),
  sketch = L.layerGroup().addTo(map);
new ResizeObserver(() => map.invalidateSize({pan: false})).observe($("map"));
const street = L.tileLayer(
  "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
  {
    maxZoom: 19,
    className: "street-tiles",
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  },
);
const satellite = L.tileLayer(
  "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}",
  { maxZoom: 19, attribution: "USGS imagery" },
);
const Elevation = L.TileLayer.extend({
  getTileUrl(c) {
    if (c.z <= 16)
      return `https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer/tile/${c.z}/${c.y}/${c.x}`;
    const span = 40075016.68557849 / 2 ** c.z,
      west = -20037508.342789244 + c.x * span,
      north = 20037508.342789244 - c.y * span;
    const params = new URLSearchParams({
      f: "image",
      bbox: [west, north - span, west + span, north].join(","),
      bboxSR: "3857",
      imageSR: "3857",
      size: "256,256",
      format: "jpg",
      renderingRule: JSON.stringify({
        rasterFunction: "Hillshade Multidirectional",
      }),
    });
    return (
      "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage?" +
      params
    );
  },
});
const elevation = new Elevation("", {
  maxZoom: 18,
  attribution: "USGS 3DEP / GMTED2010 — elevation; resolution varies",
});
let baseTileFailures = [], karstTileFailures = [];
function showTileFailures() {
  const names = [...new Set([...baseTileFailures, ...karstTileFailures])];
  $("map-error-text").textContent = names.join(" / ") + " tiles unavailable.";
  $("map-error").hidden = names.length === 0;
}
const karst = TerraKarst.create(map, (names) => {
  karstTileFailures = names;
  showTileFailures();
  updateKarstInfo();
});
const bases = { street, satellite, elevation };
let base = street.addTo(map);
const tileRecovery = TerraTiles.watch(map, [
  { layer: street, name: "Street" }, { layer: satellite, name: "Imagery" },
  { layer: elevation, name: "Elevation" },
], (names) => {
  baseTileFailures = names;
  showTileFailures();
});
// HUD: cursor position (or map centre when the pointer is off the map), zoom
// and Leaflet's own scale bar. Values come straight from the map.
const scaleControl = L.control.scale({ position: "bottomleft", maxWidth: 90 }).addTo(map);
$("hud").append(scaleControl.getContainer());
let hudCursor = null;
function hudLine(label, value) {
  const s = document.createElement("span"), b = document.createElement("b");
  b.textContent = label;
  s.append(b, value);
  return s;
}
function updateHud() {
  const c = hudCursor || map.getCenter();
  $("hud-coord").replaceChildren(
    hudLine(hudCursor ? "CUR" : "CTR", `${c.lat.toFixed(5)}, ${c.lng.toFixed(5)}`),
  );
  $("hud-zoom").replaceChildren(hudLine("Z", String(Math.round(map.getZoom() * 10) / 10)));
}
map.on("mousemove", (e) => {
  hudCursor = e.latlng;
  updateHud();
});
map.on("mouseout", () => {
  hudCursor = null;
  updateHud();
});
map.on("move zoomend", updateHud);
updateHud();
const STATUS_LABELS = { public: "Public", pending: "Pending review", private: "Private" };
function statusTag(status) {
  const known = Object.hasOwn(STATUS_LABELS, status) ? status : "";
  return el("span", STATUS_LABELS[known] || String(status), "status " + known);
}
// Points share a symbol across data sources. A radius represents an estimated area.
const mapPoint = {radius: 5, color: "#123b32", weight: 1.5, fillColor: "#60c9aa", fillOpacity: 1};
const mapCluster = {color: "#b0dfcf", weight: 1, fillColor: "#245c50", fillOpacity: .96};
const placeIcon = L.divIcon({className: "place-pin", iconSize: [20, 20]});
// Build from the closest view outward. A parent always contains whole children.
function overviewLevels(records, project) {
  let points = records.map(({lat, lng, count = 1}) => {
    const {x, y} = project([lat, lng]);
    return {lat, lng, x, y, count};
  });
  const levels = [];
  for (let zoom = 9; zoom >= 0; zoom--) {
    const radius = 52 / 2 ** zoom;
    const columns = Math.floor(256 / radius);
    const width = 256 / columns;
    const buckets = new Map(), parents = [];
    // Keep the heaviest child's location as the anchor. It stays on a real
    // feature, and circles at this level remain at least one diameter apart.
    points.sort((a, b) => b.count - a.count || a.x - b.x || a.y - b.y);
    for (const p of points) {
      const cx = Math.floor(p.x / width), cy = Math.floor(p.y / width);
      let nearest = null, best = radius ** 2;
      for (let i = cx - 1; i <= cx + 1; i++) {
        const col = (i + columns) % columns;
        for (let j = cy - 1; j <= cy + 1; j++) {
          const list = buckets.get(col + "," + j);
          if (!list) continue;
          for (const candidate of list) {
            const dx = Math.abs(p.x - candidate.x);
            const distance = Math.min(dx, 256 - dx) ** 2 + (p.y - candidate.y) ** 2;
            if (distance < best) { nearest = candidate; best = distance; }
          }
        }
      }
      if (nearest) nearest.count += p.count;
      else {
        const parent = {...p};
        const key = (cx % columns) + "," + cy;
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(parent);
        parents.push(parent);
      }
    }
    levels[zoom] = parents;
    points = parents;
  }
  return levels;
}

function createOverview(map) {
  const markers = L.layerGroup().addTo(map);
  const sources = new Map([["catalog", null], ["areas", null], ["places", null]]);
  const active = () => map.getZoom() < 10;
  let frame = 0, levels = null;
  function redraw() {
    frame = 0;
    markers.clearLayers();
    if (!active() || [...sources.values()].includes(null)) return;
    if (!levels) levels = overviewLevels([...sources.values()].flat(), at => map.project(at, 0));
    const zoom = Math.min(9, Math.max(0, Math.round(map.getZoom())));
    const bounds = map.getBounds().pad(0.04), center = map.getCenter().lng;
    for (const {lat, lng, count} of levels[zoom]) {
      const at = [lat, lng + 360 * Math.round((center - lng) / 360)];
      if (!bounds.contains(at)) continue;
      const label = count.toLocaleString("en-US");
      const title = label + (count === 1 ? " record" : " records") + " Â· Zoom in";
      const size = Math.max(27, 9 + label.length * 6);
      L.marker(at, {title, alt: title, bubblingMouseEvents: false,
        icon: L.divIcon({className: "overview-count", iconSize: [size, size], html: label}),
      }).on("click", () => map.setView(at, zoom + 1)).addTo(markers);
    }
  }
  function schedule() {
    if (!frame) frame = requestAnimationFrame(redraw);
  }
  function set(source, entries) {
    const old = sources.get(source);
    if (old === entries || (old && entries && old.length === entries.length &&
      old.every((p, i) => p.lat === entries[i].lat && p.lng === entries[i].lng && p.count === entries[i].count))) return;
    sources.set(source, entries);
    levels = null;
    schedule();
  }
  map.on("moveend", schedule);
  return {active, set};
}

const overview = createOverview(map);

const sites = window.TerraSiteGroups?.createSiteLayer({map, L, el, style: mapPoint});
const hostedWorkspace = document.documentElement.dataset.hosted === "true";
function privateFilesButton() {
  return btn("Private files", () => window.TerraWorkspace.openFiles());
}
function hasMapFilter() {
  return Boolean($("search").value.trim() || $("type").value || $("access").value);
}
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function btn(label, action, cls) {
  const b = el("button", label, cls);
  b.type = "button";
  b.onclick = () => guard(action);
  return b;
}
function link(label, url) {
  const a = el("a", label);
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
let messageTimer;
function message(text) {
  $("message").textContent = text;
  $("message").hidden = !text;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => ($("message").hidden = true), 7000);
}
async function guard(action) {
  try {
    await action();
  } catch (e) {
    message(e.message || "Request failed");
  }
}
async function api(path, method = "GET", payload, headers = {}) {
  const options = {
    method,
    headers: { ...headers },
    credentials: "same-origin",
  };
  if (method !== "GET") options.headers["X-CSRF-Token"] = session.csrf || "";
  if (payload !== undefined) {
    if (payload instanceof File) {
      options.body = payload;
    } else {
      options.body = JSON.stringify(payload);
      options.headers["Content-Type"] = "application/json";
    }
  }
  const response = await fetch("/api" + path, options);
  let result;
  try {
    result = await response.json();
  } catch {
    throw Error("Server unavailable");
  }
  if (!response.ok)
    throw Object.assign(
      Error(
        typeof result.detail === "string" ? result.detail : "Request failed",
      ),
      { status: response.status },
    );
  return result;
}
async function refreshSession() {
  session = await api("/session");
  $("account").textContent = session.user ? session.user.name : "Sign in";
  $("studio-link").hidden = session.user?.role !== "admin";
  window.TerraAccount?.sync(session);
}
async function refresh() {
  await refreshSession();
  const result = await api("/places");
  places = result.places;
  saved = session.user ? (await api("/saves")).saved : [];
  await window.TerraSources?.load();
}
// `next` runs after a successful sign-in so the intended action is not lost.
// With keepView it runs without re-rendering the current view (open editor).
function requireUser(next) {
  if (session.user) return true;
  openAuth();
  afterAuth = next || null;
  return false;
}
function openAuth() {
  afterAuth = null;
  authMode = "login";
  authState();
  $("auth").showModal();
}
function authState() {
  window.TerraAccount?.sync(session);
  const register = authMode === "register",
    reset = authMode === "reset";
  $("auth-email-label").hidden = reset;
  $("auth-email").required = !reset;
  $("auth-toggle").hidden = reset;
  $("forgot-password").hidden =
    reset || register || !session.password_reset_available;
  $("auth-title").textContent = reset
    ? "Reset password"
    : register
      ? "Create account"
      : "Sign in";
  $("auth-submit").textContent = reset
    ? "Set password"
    : register
      ? "Create account"
      : "Sign in";
  $("auth-toggle").textContent = register ? "Sign in" : "Create account";
  $("name-label").hidden = !register;
  $("auth-name").required = register;
  $("auth-password").autocomplete =
    register || reset ? "new-password" : "current-password";
  $("auth-error").textContent = "";
  window.TerraAccount?.authMode?.(authMode);
}
function view() {
  return location.hash.split("/")[1] || "";
}
function viewContext() {
  const generation = routeGeneration,
    hash = location.hash,
    user = session.user?.id;
  return () =>
    generation === routeGeneration &&
    hash === location.hash &&
    user === session.user?.id;
}
function canEdit(p) {
  return (
    session.user &&
    (p.owner_id === session.user.id || session.user.role === "admin")
  );
}
function saveButton(p) {
  const b = btn(saved.includes(p.id) ? "Saved" : "Save", async () => {
    if (
      !requireUser({
        run: async () => {
          await api("/saves/" + p.id, "PUT", { saved: true });
          saved = (await api("/saves")).saved;
          await route();
        },
      })
    )
      return;
    b.disabled = true;
    try {
      await api("/saves/" + p.id, "PUT", { saved: !saved.includes(p.id) });
      saved = (await api("/saves")).saved;
    } finally {
      b.disabled = false;
    }
    b.textContent = saved.includes(p.id) ? "Saved" : "Save";
    if (view() === "saved") renderBrowse();
  });
  b.setAttribute("aria-label", "Save " + p.name);
  return b;
}
const textMatches = window.TerraSiteGroups?.textMatches ||
  ((q, ...texts) => texts.join(" ").toLowerCase().includes(q.toLowerCase()));
function filter(q = $("search").value.trim()) {
  return places.filter(
    (p) =>
      (!q || textMatches(q, p.name, p.region, p.type)) &&
      (!$("type").value || p.type === $("type").value) &&
      (!$("access").value || p.access === $("access").value) &&
      (view() !== "saved" || saved.includes(p.id)) &&
      (view() !== "mine" || p.owner_id === session.user?.id),
  );
}
function renderBrowse() {
  const list = filter();
  const personal = view() === "mine" || view() === "saved";
  const filtered = hasMapFilter();
  $("list-tools").hidden = !personal && !filtered;
  $("list-title").textContent = view() === "mine" ? "My places" : view() === "saved" ? "Saved" : "Results";
  $("count").hidden = !personal;
  $("count").textContent = list.length;
  $("empty-search").hidden = personal || !filtered;
  $("empty-search").textContent = $("search").value.trim().length === 1
    ? "Enter another letter to search the full catalog." : "No matching places.";
  placeContext();
  renderMap(list);
  window.TerraSources?.sync();
  results = {list, personal, filtered};
  renderResults();
}
let results = null;
sites?.onClaims(() => {
  if (results && !$("browse").hidden) renderResults();
});
function renderResults() {
  const {list, personal, filtered} = results;
  const target = $("results");
  target.replaceChildren();
  if (personal || !filtered) sites?.claim("place", []);
  if (!personal && !filtered) return;
  if (personal && !session.user) {
    target.append(
      el(
        "p",
        view() === "mine"
          ? "Sign in to see places you have added."
          : "Sign in to see places you have saved.",
        "muted",
      ),
      btn("Sign in", openAuth),
    );
    return;
  }
  // On the map view a catalog card for the same site lists this place instead.
  const shown = sites && !personal ? list.filter((p) => !sites.claimed(placeEntry(p), ["catalog"])) : list,
    claimed = [];
  for (const p of shown) {
    const card = el("article", undefined, "card"),
      row = el("div", undefined, "row"),
      h = el("h2"),
      a = el("a", p.name);
    a.href = "#/place/" + p.id;
    h.append(a);
    row.append(h);
    if (!hostedWorkspace) row.append(saveButton(p));
    card.append(
      row,
      el("p", [p.type, p.region, p.access].filter(Boolean).join(" · ")),
    );
    if (p.status !== "public") card.append(statusTag(p.status));
    if (sites && !personal) {
      const others = sites.related(placeEntry(p));
      if (others.length) card.append(sites.links(others, "Same site: "));
      claimed.push(placeEntry(p), ...others);
    }
    target.append(card);
  }
  sites?.claim("place", claimed);
  if (!list.length && personal) {
    target.append(
      el(
        "p",
        filtered
          ? "No places match these filters."
          : view() === "mine"
            ? "You have not added any places yet."
            : view() === "saved"
              ? "No saved places yet. Use Save on a place to keep it here."
              : "No places found.",
        "muted",
      ),
    );
    if (view() === "mine" && !filtered)
      target.append(btn("Add place", () => (location.hash = "/new")));
  }
}
let fieldPinsVisible = map.getZoom() >= 10;
map.on("zoomend", () => {
  const visible = map.getZoom() >= 10;

  fieldPinsVisible = visible;
  if (!document.getElementById("browse").hidden) renderMap(filter());
  else renderMap();
});
function renderMap(list = places) {
  if (!fieldPinsVisible && !hasMapFilter()) list = list.filter(p => !p.field_contribution);
  pins.clearLayers();
  const pin = (p) =>
    L.marker([p.lat, p.lng], {
      title: p.name + " · " + precisionLabel(p),
      bubblingMouseEvents: true,
      icon: placeIcon,
    })
      .addTo(pins)
      .on("click", () => {
        if (!drawMode) location.hash = "/place/" + p.id;
      });
  if (overview.active()) {
    overview.set("places", list);
    sites?.publish("place", []);
    return;
  }
  if (!sites) return list.forEach(pin);
  // Same-site catalog records and survey areas share one map symbol with these places.
  sites.publish("place", list.map((p) => ({ ...placeEntry(p), target: pins, draw: () => pin(p) })));
}
function placeEntry(p) {
  return {
    layer: "place", id: p.id, name: p.name, lat: p.lat, lng: p.lng, type: p.type, access: p.access,
    label: p.field_contribution ? "Community pin" : "Terra place", href: "#/place/" + p.id,
    url: /^https?:\/\//.test(p.source_url || "") ? p.source_url : "",
  };
}
// Places that pass the type and access filters join their site whatever the search text says.
let placeContextKey = null;
function placeContext() {
  if (!sites) return;
  const key = [places, $("type").value, $("access").value, view(), session.user?.id];
  if (placeContextKey && key.every((value, i) => value === placeContextKey[i])) return;
  placeContextKey = key;
  sites.context("place", filter("").filter((p) => p.status === "public" || p.owner_id === session.user?.id).map(placeEntry));
}
function pointRole(f) {
  return W.ROLES.includes(f.properties?.role) ? f.properties.role : "entrance";
}
function isLink(f) {
  return Boolean(f.properties?.from && f.properties?.to);
}
// Point names are permanent labels (hidden when zoomed out, see .labels-off);
// sketch connections draw as thin straight blue lines, other passages dashed.
function showGeometry(geometry, target = features) {
  target.clearLayers();
  L.geoJSON(geometry, {
    style: (f) =>
      isLink(f)
        ? { color: "#7fb3d5", weight: 2, dashArray: "2 6" }
        : { color: "#e6aa3c", weight: 2, fillOpacity: 0.12, dashArray: "6 4" },
    pointToLayer: (f, latlng) => {
      const role = pointRole(f);
      return L.marker(latlng, {
        title: [f.properties?.name, ROLE_LABELS[role]].filter(Boolean).join(" · "),
        bubblingMouseEvents: true,
        icon: L.divIcon({
          className: "",
          html: `<div class="entrance ${role}">${{ entrance: "E", exit: "X", waypoint: "W" }[role]}</div>`,
          iconSize: [16, 16],
        }),
      });
    },
    onEachFeature: (f, layer) => {
      const p = f.properties || {};
      if (f.geometry.type === "Point") {
        if (p.name)
          layer.bindTooltip(el("span", p.name), {
            permanent: true,
            direction: "right",
            offset: [8, 0],
            className: "point-label",
          });
        return;
      }
      layer.bindTooltip(
        el(
          "span",
          [
            p.name || "Passage",
            isLink(f) ? "straight-line sketch" : p.access,
            p.confidence,
          ]
            .filter(Boolean)
            .join(" · "),
        ),
      );
    },
  }).addTo(target);
}
map.on("zoomend", () =>
  map.getContainer().classList.toggle("labels-off", map.getZoom() < 14),
);
map.getContainer().classList.toggle("labels-off", map.getZoom() < 14);
function jump(p) {
  showGeometry(p.geometry);
  const geo = L.geoJSON(p.geometry);
  if (p.geometry.features.length) {
    map.fitBounds(geo.getBounds().extend([p.lat, p.lng]), {
      padding: [45, 45],
      maxZoom: 17,
    });
  } else map.setView([p.lat, p.lng], p.precision === "regional" ? 9 : 16);
}
function deleteButton(label, action) {
  let pending = false,
    timer;
  const reset = () => {
    pending = false;
    clearTimeout(timer);
    b.textContent = label;
    b.classList.remove("confirming");
  };
  const b = btn(label, async () => {
    if (!pending) {
      pending = true;
      b.textContent = "Confirm delete";
      b.classList.add("confirming");
      timer = setTimeout(reset, 4000);
      return;
    }
    reset();
    await action();
  }, "danger");
  b.addEventListener("blur", () => pending && setTimeout(() => document.activeElement !== b && reset(), 150));
  return b;
}
function requiredToPublish(label, field) {
  const wrapper = el("label", label);
  wrapper.append(el("span", "Required to publish", "req"), field);
  return wrapper;
}
function formLabel(label, input) {
  const wrapper = el("label", label);
  wrapper.append(input);
  return wrapper;
}
function input(name, value = "", type = "text") {
  const i = el("input");
  i.name = name;
  i.type = type;
  i.value = value;
  return i;
}
const SHARE_HINT = "Shared items become public if this place is published.";
function checkbox(name, label) {
  const i = input(name, "", "checkbox");
  const l = el("label");
  l.append(i, document.createTextNode(label));
  return l;
}
function noteControls(n, reload, available = true) {
  const controls = el("div", undefined, "actions"),
    remove = deleteButton("Delete note", async () => {
      await api("/notes/" + n.id, "DELETE");
      await reload();
    }),
    edit = btn("Edit note", () => {
      const form = el("form"),
        body = el("textarea"),
        date = input("date", n.date, "date"),
        share = checkbox("shared", "Share this note");
      body.name = "body";
      body.value = n.body;
      body.required = true;
      body.maxLength = 5000;
      body.rows = 4;
      share.querySelector("input").checked = Boolean(n.shared);
      form.append(formLabel("Note", body), formLabel("Visit date", date));
      if (available) form.append(share, el("p", SHARE_HINT, "muted"));
      const save = el("button", "Save note", "primary");
      form.append(
        save,
        btn("Cancel", () => controls.replaceChildren(edit, remove)),
      );
      form.onsubmit = (e) => {
        e.preventDefault();
        guard(async () => {
          save.disabled = true;
          try {
            await api("/notes/" + n.id, "PUT", {
              body: body.value,
              date: date.value,
              shared: available && share.querySelector("input").checked,
              version: n.version,
            });
            await reload();
          } finally {
            save.disabled = false;
          }
        });
      };
      controls.replaceChildren(form);
      body.focus();
    });
  controls.append(edit, remove);
  return controls;
}
async function detail(id) {
  const stillCurrent = viewContext();
  let data;
  try {
    data = await api("/places/" + id);
  } catch (e) {
    if (!stillCurrent() || view() !== "place") return;
    if (![401, 403, 404, 422].includes(e.status)) throw e;
    placeMissing($("detail"));
    return;
  }
  const p = data.place;
  if (!stillCurrent() || view() !== "place") return;
  selected = p;
  const target = $("detail");
  target.replaceChildren();
  const top = el("div", undefined, "row");
  top.append(
    el("h2", p.name),
    btn("Back", () => (location.hash = backHash)),
  );
  target.append(
    top,
    el("p", [p.type, p.region, p.access].filter(Boolean).join(" · "), "muted"),
    el("p", precisionLabel(p), "muted"),
  );
  if (p.status !== "public") target.append(statusTag(p.status));
  if (p.description) target.append(el("p", p.description));
  if (p.rules) target.append(el("p", p.rules, p.field_contribution ? "muted" : undefined));
  if (p.type === "Storm drain")
    target.append(
      el(
        "p",
        "Mapped passages do not verify exit access or current conditions.",
        "muted",
      ),
    );
  const actions = el("div", undefined, "actions");
  actions.append(hostedWorkspace ? privateFilesButton() : saveButton(p));
  if (p.source_url) actions.append(link("Source", p.source_url));
  if (p.permit_url) actions.append(link("Permit / booking", p.permit_url));
  if (canEdit(p))
    actions.append(
      btn("Edit map & place", () => (location.hash = "/edit/" + p.id)),
    );
  target.append(actions);
  if (p.review_note) target.append(el("p", p.review_note, "muted"));
  if (canEdit(p) && p.status === "private") {
    const missing = [
      !p.source_url && "a public source link",
      !p.permission && "publication permission",
    ].filter(Boolean);
    const submit = btn("Submit for public review", async () => {
      await api("/places/" + p.id + "/submit", "POST");
      await refresh();
      await detail(p.id);
    });
    target.append(submit);
    if (missing.length) {
      submit.disabled = true;
      const box = el("div", undefined, "callout"),
        line = el("p", "To submit for public review, add " + missing.join(" and ") + ". ");
      const fix = el("a", "Edit place");
      fix.href = "#/edit/" + p.id;
      line.append(fix);
      box.append(line);
      target.append(box);
    }
  }
  if (session.user?.role === "admin" && p.status === "pending") {
    const confirm = checkbox(
      "publish-confirm",
      "Public source and sharing permission checked",
    );
    target.append(
      confirm,
      btn(
        "Publish",
        async () => {
          await api("/places/" + p.id + "/review", "POST", {
            publish: true,
            confirmed: confirm.querySelector("input").checked,
            version: p.version,
          });
          await refresh();
          await detail(p.id);
        },
        "primary",
      ),
      btn("Return to private", async () => {
        await api("/places/" + p.id + "/review", "POST", {
          publish: false,
          version: p.version,
        });
        await refresh();
        await detail(p.id);
      }),
    );
  }
  const entrances = p.geometry.features.filter(
    (f) => f.geometry.type === "Point",
  );
  if (entrances.length) {
    target.append(el("h3", "Entrances & points"));
    const list = el("div", undefined, "actions");
    for (const f of entrances)
      list.append(
        btn(
          [
            ROLE_LABELS[pointRole(f)],
            f.properties.name,
            f.properties.access,
          ]
            .filter(Boolean)
            .join(" · "),
          () =>
            map.setView(
              [f.geometry.coordinates[1], f.geometry.coordinates[0]],
              17,
            ),
        ),
      );
    target.append(list);
  }
  if (p.geometry.features.some((f) => f.geometry.type !== "Point")) {
    if (p.geometry.features.some(isLink))
      target.append(
        el(
          "p",
          "Blue dotted lines are straight-line sketches between points, not measured routes.",
          "muted",
        ),
      );
    if (p.geometry.features.some((f) => f.geometry.type !== "Point" && !isLink(f)))
      target.append(el("p", "Passages shown as dashed overlays", "muted"));
    target.append(
      btn("Download map", () => downloadJSON(p.geometry, p.id + ".geojson")),
    );
  }
  if (hostedWorkspace && !data.notes.length && !data.files.length) return;
  if (data.notes.length || !hostedWorkspace) target.append(el("h3", "Place notes"));
  for (const n of data.notes) {
    const note = el("article", undefined, "note");
    note.append(
      el(
        "small",
        [n.author, n.date, n.shared ? "Shared" : "Private"]
          .filter(Boolean)
          .join(" · "),
      ),
      el("p", n.body),
    );
    if (n.owner === session.user?.id)
      note.append(noteControls(n, () => detail(p.id)));
    else if (session.user?.role === "admin" && n.shared)
      note.append(
        deleteButton("Delete note", async () => {
          await api("/notes/" + n.id, "DELETE");
          await detail(p.id);
        }),
      );
    target.append(note);
  }
  if (session.user) {
    const form = el("form"),
      body = el("textarea"),
      date = input("date", "", "date");
    body.name = "body";
    body.required = true;
    body.maxLength = 5000;
    body.rows = 3;
    form.append(
      formLabel("Add note", body),
      formLabel("Visit date (optional)", date),
      checkbox("shared", "Share with people who can view this place"),
      el("p", SHARE_HINT, "muted"),
    );
    const submit = el("button", "Save note", "primary");
    form.append(submit);
    form.onsubmit = (e) => {
      e.preventDefault();
      guard(async () => {
        const values = new FormData(form);
        submit.disabled = true;
        try {
          await api("/places/" + p.id + "/notes", "POST", {
            body: values.get("body"),
            date: values.get("date"),
            shared: values.has("shared"),
          });
        } finally {
          submit.disabled = false;
        }
        await detail(p.id);
      });
    };
    target.append(form);
  } else if (!hostedWorkspace) target.append(btn("Sign in to add notes or files", openAuth));
  if (data.files.length || !hostedWorkspace) target.append(el("h3", "Files"));
  for (const f of data.files) {
    const row = el("div", undefined, "file"),
      a = el("a", f.name);
    a.href = "/api/files/" + f.id;
    a.download = f.name;
    row.append(a, el("small", `${Math.ceil(f.size / 1024)} KB`));
    if (
      f.owner === session.user?.id ||
      (session.user?.role === "admin" && f.shared)
    )
      row.append(
        deleteButton("Delete", async () => {
          await api("/files/" + f.id, "DELETE");
          await detail(p.id);
        }),
      );
    target.append(row);
  }
  if (session.user) {
    const upload = el("form"),
      file = input("file", "", "file");
    file.required = true;
    file.accept =
      ".pdf,.png,.jpg,.jpeg,.webp,.txt,.csv,.gpx,.geojson,.json,.kml";
    upload.append(
      formLabel("Upload file (20 MB max)", file),
      checkbox("shared", "Share this file"),
      el("p", SHARE_HINT, "muted"),
    );
    const b = el("button", "Upload");
    upload.append(b);
    upload.onsubmit = (e) => {
      e.preventDefault();
      guard(async () => {
        const f = file.files[0];
        if (!f) return;
        if (f.size > 20 * 1024 * 1024)
          throw Error("Maximum file size is 20 MB");
        b.disabled = true;
        try {
          await api("/places/" + p.id + "/files", "POST", f, {
            "X-File-Name": encodeURIComponent(f.name),
            "X-File-Shared": String(upload.elements.shared.checked),
            "Content-Type": "application/octet-stream",
          });
          await detail(p.id);
        } finally {
          b.disabled = false;
        }
      });
    };
    target.append(upload);
  }
  showGeometry(p.geometry);
}
function placeMissing(target) {
  const box = el("div", undefined, "missing"),
    actions = el("div", undefined, "actions");
  actions.append(btn("Back to map", () => (location.hash = "/")));
  if (!session.user) actions.append(btn("Sign in", openAuth, "primary"));
  box.append(
    el("h2", "This place doesn't exist or is private"),
    el(
      "p",
      session.user
        ? "It may have been deleted, or it belongs to someone else."
        : "If it is one of your private places, sign in to see it.",
      "muted",
    ),
    actions,
  );
  target.replaceChildren(box);
}
function downloadJSON(data, name) {
  const url = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    ),
    a = el("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function renderJournal() {
  const stillCurrent = viewContext();
  const target = $("journal");
  target.replaceChildren(
    el("h2", "My notes"),
    el("p", "Notes linked to places.", "muted"),
  );
  if (!session.user) {
    target.append(el("p", "Sign in to view your notes."), btn("Sign in", openAuth, "primary"));
    return;
  }
  const data = await api("/journal");
  if (!stillCurrent() || view() !== "journal") return;
  for (const n of data.notes) {
    const entry = el("article", undefined, "note"),
      a = el(n.place_available ? "a" : "span", n.place_name);
    if (n.place_available) a.href = "#/place/" + n.place_id;
    entry.append(
      a,
      ...(n.date ? [el("p", n.date, "muted")] : []),
      el("p", n.body),
      noteControls(n, renderJournal, n.place_available),
    );
    target.append(entry);
  }
  if (!data.notes.length) target.append(el("p", "No notes yet.", "muted"));
  if (data.files?.length) {
    target.append(el("h3", "Files from unavailable places"));
    for (const f of data.files) {
      const row = el("div", undefined, "file"),
        a = el("a", f.name);
      a.href = "/api/files/" + f.id;
      a.download = f.name;
      row.append(
        a,
        deleteButton("Delete", async () => {
          await api("/files/" + f.id, "DELETE");
          await renderJournal();
        }),
      );
      target.append(row);
    }
  }
}
function select(name, values, value, labels = {}) {
  const s = el("select");
  s.name = name;
  for (const v of values) {
    const o = el("option", labels[v] ?? v);
    o.value = v;
    s.append(o);
  }
  s.value = value;
  return s;
}
function section(title, open, ...children) {
  const d = el("details", undefined, "form-section");
  d.open = open;
  d.append(el("summary", title), ...children);
  return d;
}
// Enter in a helper field must not submit the whole place form.
function onEnter(field, action) {
  field.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    if (action) action();
  });
}
let linkChoice = { from: "", to: "" },
  backHash = "/",
  lastListHash = "/";
let previousView = view(), browseViewport = null;
async function edit(id, example = false) {
  const intended = location.hash;
  if (!requireUser({ run: () => (location.hash = intended) })) {
    location.hash = "/";
    return;
  }
  const stillCurrent = viewContext();
  let p = null;
  if (id) {
    try {
      p = (await api("/places/" + id)).place;
    } catch (e) {
      if (!stillCurrent()) return;
      if (![401, 403, 404, 422].includes(e.status)) throw e;
      placeMissing($("editor"));
      return;
    }
  }
  let sample = null;
  if (example && !p) {
    const response = await fetch("/example-place.json");
    if (!response.ok) throw Error("Example unavailable. Add a place from the map instead.");
    sample = await response.json();
  }
  if (!stillCurrent()) return;
  if (p && !canEdit(p)) {
    placeMissing($("editor"));
    message("Only the owner can edit this place");
    return;
  }
  linkChoice = { from: "", to: "" };
  draft = p
    ? structuredClone(p)
    : sample || {
        name: "",
        region: "",
        type: "Cave",
        access: "Unknown",
        lat: "",
        lng: "",
        description: "",
        rules: "",
        source_url: "",
        permit_url: "",
        permission: "",
        sensitive: false,
        precision: "exact",
        geometry: { type: "FeatureCollection", features: [] },
      };
  try {
    draft.geometry = W.normalize(draft.geometry).geometry;
  } catch (e) {
    message("Map could not be prepared for editing: " + e.message);
  }
  const target = $("editor"),
    form = el("form");
  target.replaceChildren();
  const top = el("div", undefined, "row");
  top.append(
    el("h2", p ? "Edit place" : "Add place"),
    btn("Cancel", () => (location.hash = p ? "/place/" + p.id : "/")),
  );
  target.append(top);
  const name = input("name", draft.name);
  name.required = true;
  name.maxLength = 160;
  form.append(
    formLabel("Name", name),
    formLabel(
      "Type",
      select(
        "type",
        [
          "Cave",
          "Lava tube",
          "Tunnel",
          "Storm drain",
          "Catacomb",
          "Mine",
          "Heritage site",
          "Other",
        ],
        draft.type,
      ),
    ),
  );
  const coords = el("div", undefined, "form-grid");
  for (const [label, key, min, max] of [
    ["Latitude", "lat", -90, 90],
    ["Longitude", "lng", -180, 180],
  ]) {
    const i = input(key, draft[key], "number");
    i.required = true;
    i.step = "any";
    i.min = min;
    i.max = max;
    i.addEventListener("invalid", () =>
      i.setCustomValidity(i.validity.valueMissing ? "Pick the place point on the map first" : ""),
    );
    i.addEventListener("input", () => i.setCustomValidity(""));
    coords.append(formLabel("Map pin " + label.toLowerCase(), i));
  }
  const locate = el("div", undefined, "actions");
  locate.append(
    btn("Pick point on map", () => beginDraw("centre")),
    btn("View point", () => {
      const lat = Number(form.elements.lat.value),
        lng = Number(form.elements.lng.value);
      if (
        Number.isFinite(lat) &&
        Number.isFinite(lng) &&
        Math.abs(lat) <= 90 &&
        Math.abs(lng) <= 180
      )
        map.setView([lat, lng], 16);
    }),
  );
  form.append(
    el(
      "p",
      "Map pin: the one point shown in lists and on the main map. Entrances, exits and connections go in the map section below.",
      "muted",
    ),
    coords,
    locate,
  );
  coords.addEventListener("input", updateDraftPoint);

  const details = [
    formLabel("Region", input("region", draft.region)),
    formLabel(
      "Access",
      select(
        "access",
        [
          "Unknown",
          "Tour",
          "Trail",
          "Viewpoint",
          "Permit",
          "Permission",
          "Closed",
        ],
        draft.access,
      ),
    ),
  ];
  for (const [label, key, rows] of [
    ["Description", "description", 3],
    ["Access rules", "rules", 2],
  ]) {
    const area = el("textarea");
    area.name = key;
    area.rows = rows;
    area.value = draft[key];
    details.push(formLabel(label, area));
  }
  form.append(
    section("Description and access", false, ...details),
    section(
      "Source and permit links",
      false,
      requiredToPublish("Source link", input("source_url", draft.source_url, "url")),
      formLabel(
        "Permit / booking link",
        input("permit_url", draft.permit_url, "url"),
      ),
    ),
    section(
      "Privacy and publication",
      false,
      el(
        "p",
        "Places are saved as private. Submit for public review from the place page when ready.",
        "muted",
      ),
      formLabel(
        "Location precision",
        select("precision", ["exact", "regional"], draft.precision, {
          exact: "Marked point (unverified)",
          regional: "Approximate area",
        }),
      ),
      requiredToPublish("Publication permission", input("permission", draft.permission)),
      el(
        "p",
        "Publication permission: who agreed this place may be shown publicly, and how (for example \u201cOwner, by email 2026-10-01\u201d or \u201cPublic park page\u201d). Reviewers read it before publishing.",
        "muted",
      ),
      checkbox("sensitive", "Sensitive location — keep private"),
    ),
  );
  form.elements.sensitive.checked = draft.sensitive;

  const pointName = input("point-name", "");
  pointName.maxLength = 120;
  pointName.placeholder = "e.g. Upper entrance";
  const addPoint = () => {
    if (!pointName.value.trim()) {
      message("Name the point first");
      pointName.focus();
      return;
    }
    beginDraw("point");
  };
  onEnter(pointName, addPoint);
  const pointGrid = el("div", undefined, "form-grid");
  pointGrid.append(
    formLabel("Point name", pointName),
    formLabel(
      "Role",
      select("point-role", W.ROLES, "entrance", ROLE_LABELS),
    ),
  );
  const pointActions = el("div", undefined, "actions");
  pointActions.append(btn("Add point on map", addPoint));
  const passageName = input("passage-name", "");
  passageName.maxLength = 120;
  onEnter(passageName);
  const passageActions = el("div", undefined, "actions");
  passageActions.append(btn("Draw passage", () => beginDraw("passage")));
  const imported = input("geometry-import", "", "file");
  imported.accept = ".geojson,.json";
  imported.onchange = () =>
    guard(async () => {
      const f = imported.files[0];
      const importingDraft = draft, stillHere = viewContext();
      imported.value = "";
      if (!f) return;
      if (f.size > 512 * 1024) throw Error("Map file is too large (512 KB max)");
      let result;
      try {
        result = W.normalize(JSON.parse(await f.text()));
      } catch (e) {
        throw Error(
          "Import failed, current map kept: " +
            (e instanceof SyntaxError ? "the file is not valid JSON" : e.message),
        );
      }
      if (!stillHere() || draft !== importingDraft) return;
      const count = result.geometry.features.length,
        current = draft.geometry.features.length;
      if (
        current &&
        !confirm(`Replace the ${current} current map features with ${count} from ${f.name}?`)
      )
        return;
      setGeometry(result.geometry);
      message(
        `Imported ${count} map features.` +
          (result.warnings.length
            ? ` ${result.warnings.length} adjusted: ${result.warnings[0]}`
            : ""),
      );
    });
  const lists = el("div");
  lists.id = "geometry-list";
  const mapping = section(
    "Map: entrances, exits and connections",
    draft.geometry.features.length > 0,
    el(
      "p",
      "Connections are straight lines between two points: a sketch, not a measured underground route.",
      "muted",
    ),
    pointGrid,
    formLabel(
      "Point access",
      select(
        "point-access",
        ["Unknown", "Open", "Locked", "Closed", "Permission"],
        "Unknown",
      ),
    ),
    pointActions,
    lists,
    section(
      "Advanced: draw passage or import GeoJSON",
      false,
      formLabel("Passage name", passageName),
      passageActions,
      formLabel("Import GeoJSON (replaces current map)", imported),
    ),
  );
  mapping.id = "mapping";
  locate.after(mapping);
  const submit = el("button", "Save private place", "primary");
  submit.type = "submit";
  form.append(submit);
  form.addEventListener("input", () => (dirty = true));
  form.addEventListener("change", () => (dirty = true));
  // Fields in a closed section cannot show their validation message.
  form.addEventListener(
    "invalid",
    (e) => {
      for (let d = e.target.closest("details"); d; d = d.parentElement.closest("details"))
        d.open = true;
    },
    true,
  );
  form.onsubmit = (e) => {
    e.preventDefault();
    guard(async () => {
      if (submit.disabled) return;
      if (drawMode) throw Error("Finish or cancel map drawing first");
      const values = new FormData(form),
        payload = {};
      for (const key of [
        "name",
        "region",
        "type",
        "access",
        "description",
        "rules",
        "source_url",
        "permit_url",
        "precision",
        "permission",
      ])
        payload[key] = values.get(key);
      payload.lat = Number(values.get("lat"));
      payload.lng = Number(values.get("lng"));
      payload.sensitive = values.has("sensitive");
      payload.geometry = draft.geometry;
      if (p) payload.version = p.version;
      submit.disabled = true;
      submit.textContent = "Saving…";
      try {
        const saved = await api(
          p ? "/places/" + p.id : "/places",
          p ? "PUT" : "POST",
          payload,
        );
        dirty = false;
        await refresh();
        location.hash = "/place/" + saved.id;
      } catch (e) {
        if (e.status !== 401) throw e;
        // Session expired: keep the draft and retry the save after sign-in.
        openAuth();
        afterAuth = {
          keepView: true,
          run: () => {
            message("");
            form.requestSubmit();
          },
        };
        message("Sign in again to save. Your changes are kept.");
      } finally {
        submit.disabled = false;
        submit.textContent = "Save private place";
      }
    });
  };
  target.append(form);
  if (example) {
    const notice = el("p", "Fictional practice points. This draft stays private when saved.", "muted");
    top.after(notice);
  }
  if (p)
    target.append(
      deleteButton("Delete place", async () => {
        await api("/places/" + p.id, "DELETE");
        dirty = false;
        await refresh();
        location.hash = "/";
      }),
    );
  editorHash = location.hash;
  renderDraftGeometry();
  updateDraftPoint();
  if (p || example) jump(draft);
}
function updateDraftPoint() {
  draftPin.clearLayers();
  const form = $("editor").querySelector("form");
  if (!draft || !form || !form.elements.lat.value || !form.elements.lng.value) return;
  const lat = Number(form.elements.lat.value), lng = Number(form.elements.lng.value);
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) return;
  L.circleMarker([lat, lng], {
    radius: 8, color: "#5cc4a6", weight: 3,
    fillColor: "#ffffff", fillOpacity: 0.8, interactive: false,
  }).bindTooltip("Map pin (shown in lists)", { permanent: true, direction: "bottom", offset: [0, 10] }).addTo(draftPin);
}
function setGeometry(geometry) {
  draft.geometry = geometry;
  dirty = true;
  renderDraftGeometry();
}
// Applies a TerraWaypoints edit; a rejected edit leaves the draft unchanged.
function editGeometry(change) {
  try {
    setGeometry(change(draft.geometry));
    return true;
  } catch (e) {
    message(e.message);
    renderDraftGeometry();
    return false;
  }
}
function showPoint(f) {
  map.setView([f.geometry.coordinates[1], f.geometry.coordinates[0]], Math.max(map.getZoom(), 16));
}
function pointRow(f, index) {
  const id = f.properties.id,
    row = el("div", undefined, "geometry-item point-item"),
    name = input("", f.properties.name),
    role = select("", W.ROLES, pointRole(f), ROLE_LABELS),
    links = W.linksTo(draft.geometry, id);
  name.maxLength = 120;
  name.placeholder = "Unnamed " + pointRole(f);
  name.setAttribute("aria-label", "Point name");
  name.onchange = () => editGeometry((g) => W.renamePoint(g, id, name.value));
  onEnter(name, () => name.blur());
  role.setAttribute("aria-label", "Role");
  role.onchange = () => editGeometry((g) => W.setRole(g, id, role.value));
  let pending = false;
  const remove = btn("Remove", () => {
    if (links && !pending) {
      pending = true;
      remove.textContent = `Remove with ${links} connection${links > 1 ? "s" : ""}`;
      return;
    }
    editGeometry((g) => W.removeFeature(g, index));
  });
  row.append(name, role, btn("Show", () => showPoint(f)), remove);
  return row;
}
function renderDraftGeometry() {
  const target = $("geometry-list");
  if (!target || !draft) return;
  target.replaceChildren();
  const geo = draft.geometry,
    points = W.points(geo),
    byId = new Map(points.map((f) => [f.properties.id, f]));
  target.append(el("h4", "Points"));
  if (!points.length)
    target.append(
      el("p", "No points yet. Name a point, choose its role, then Add point on map.", "muted"),
    );
  geo.features.forEach((f, index) => {
    if (f.geometry.type === "Point") target.append(pointRow(f, index));
  });

  target.append(el("h4", "Connect two points"));
  if (points.length < 2)
    target.append(el("p", "Add at least two points to connect them.", "muted"));
  else {
    const choose = (key, label) => {
      const s = el("select");
      s.setAttribute("aria-label", label);
      const blank = el("option", label + "…");
      blank.value = "";
      s.append(blank);
      for (const f of points) {
        const o = el("option", `${W.label(f)} (${ROLE_LABELS[pointRole(f)]})`);
        o.value = f.properties.id;
        s.append(o);
      }
      s.value = byId.has(linkChoice[key]) ? linkChoice[key] : "";
      s.onchange = () => (linkChoice[key] = s.value);
      return s;
    };
    const row = el("div", undefined, "connect-row"),
      from = choose("from", "From"),
      to = choose("to", "To");
    row.append(
      from,
      to,
      btn("Connect", () => {
        const form = $("editor").querySelector("form");
        if (
          editGeometry((g) =>
            W.connect(g, from.value, to.value, {
              source_url: form.elements.source_url.value,
            }),
          )
        ) {
          // Ready to chain the next segment from the point just reached.
          linkChoice = { from: to.value, to: "" };
          renderDraftGeometry();
        }
      }),
    );
    target.append(row);
  }

  const links = geo.features
    .map((f, index) => [f, index])
    .filter(([f]) => isLink(f));
  if (links.length) {
    target.append(el("h4", "Connections"));
    for (const [f, index] of links) {
      const row = el("div", undefined, "geometry-item");
      row.append(
        el(
          "span",
          `${W.label(byId.get(f.properties.from))} → ${W.label(byId.get(f.properties.to))}`,
        ),
        btn("Remove", () => editGeometry((g) => W.removeFeature(g, index))),
      );
      target.append(row);
    }
  }

  const shapes = geo.features
    .map((f, index) => [f, index])
    .filter(([f]) => f.geometry.type !== "Point" && !isLink(f));
  if (shapes.length) {
    target.append(el("h4", "Drawn and imported passages"));
    for (const [f, index] of shapes) {
      const row = el("div", undefined, "geometry-item");
      row.append(
        el(
          "span",
          `${f.properties?.name || f.geometry.type} · ${f.properties?.confidence || "unverified"}`,
        ),
        btn("Remove", () => editGeometry((g) => W.removeFeature(g, index))),
      );
      target.append(row);
    }
  }
  showGeometry(geo);
}
function beginDraw(mode) {
  const regional = $("editor").querySelector("form")?.elements.precision?.value === "regional";
  if (map.getZoom() < 13 && !(mode === "centre" && regional)) {
    message("Zoom in to at least level 13 (street level) before placing points, so they land where you mean.");
    return;
  }
  drawMode = mode;
  drawPoints = [];
  sketch.clearLayers();
  $("drawing").hidden = false;
  $("drawing-status").textContent =
    mode === "centre"
      ? "Click the map pin location"
      : mode === "point"
        ? "Click the map to place the point"
        : "Click passage points, then Finish";
  $("finish-drawing").hidden = mode !== "passage";
}
function cancelDrawing() {
  drawMode = null;
  drawPoints = [];
  sketch.clearLayers();
  $("drawing").hidden = true;
}
map.on("click", (e) => {
  if (!drawMode) return;
  const c = [e.latlng.lng, e.latlng.lat],
    form = $("editor").querySelector("form");
  if (!form || !draft) return cancelDrawing();
  if (drawMode === "centre") {
    form.elements.lat.value = c[1].toFixed(6);
    form.elements.lng.value = c[0].toFixed(6);
    form.elements.lat.setCustomValidity("");
    form.elements.lng.setCustomValidity("");
    dirty = true;
    cancelDrawing();
    updateDraftPoint();
  } else if (drawMode === "point") {
    cancelDrawing();
    const added = editGeometry(
      (g) =>
        W.addPoint(g, {
          name: form.elements["point-name"].value,
          role: form.elements["point-role"].value,
          access: form.elements["point-access"].value,
          coordinates: c,
          source_url: form.elements.source_url.value,
        }).geometry,
    );
    if (added) form.elements["point-name"].value = "";
  } else {
    drawPoints.push(c);
    sketch.clearLayers();
    L.polyline(
      drawPoints.map((p) => [p[1], p[0]]),
      { color: "#e6aa3c", weight: 2 },
    ).addTo(sketch);
    $("drawing-status").textContent = `${drawPoints.length} points`;
  }
});
$("finish-drawing").onclick = () => {
  if (drawPoints.length < 2) return message("Add at least two points");
  const form = $("editor").querySelector("form"),
    coordinates = drawPoints;
  cancelDrawing();
  if (!form || !draft) return;
  editGeometry((g) =>
    W.addLine(g, coordinates, {
      name: form.elements["passage-name"].value,
      source_url: form.elements.source_url.value,
    }),
  );
};
$("cancel-drawing").onclick = cancelDrawing;
async function route() {
  if (view() === "discover") {
    history.replaceState(null, "", "#/");
  }
  const generation = ++routeGeneration;
  cancelDrawing();
  features.clearLayers();
  draftPin.clearLayers();
  selected = null;
  draft = null;
  dirty = false;
  editorHash = null;
  for (const id of ["detail", "editor", "journal"]) $(id).replaceChildren();
  const v = view();
  const isRecord = ["place", "catalog", "source"].includes(v);
  if (previousView === "" && isRecord) {
    browseViewport = {center: map.getCenter(), zoom: map.getZoom()};
  }
  const returnView = v === "" ? browseViewport : null;
  if (!isRecord) browseViewport = null;
  previousView = v;
  document.querySelector("main").classList.toggle("map-browse", v === "");
  if (["", "saved", "mine", "journal"].includes(v))
    lastListHash = location.hash.slice(1) || "/";
  backHash = lastListHash;
  window.TerraSources?.hide();
  window.TerraSources?.sync();
  window.TerraCatalog?.route(v);
  for (const a of document.querySelectorAll("nav a"))
    if (a.getAttribute("href").slice(2) === v)
      a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  for (const id of ["browse", "detail", "editor", "journal"])
    $(id).hidden = true;
  const id = location.hash.split("/")[2];
  renderMap();
  if (v === "reset") {
    $("browse").hidden = false;
    renderBrowse();
    authMode = "reset";
    authState();
    if (!$("auth").open) $("auth").showModal();
  } else if (v === "place") {
    $("detail").hidden = false;
    await detail(id);
    if (generation !== routeGeneration) return;
    if (selected) jump(selected);
  } else if (v === "new" || v === "edit") {
    $("editor").hidden = false;
    await edit(v === "edit" ? id : null, v === "new" && id === "example");
  } else if (v === "journal") {
    $("journal").hidden = false;
    await renderJournal();
  } else if (v === "catalog" && window.TerraCatalog) {
    $("detail").hidden = false;
    await window.TerraCatalog.showDetail(id);
    if (generation !== routeGeneration) return;
    $("sidebar").scrollTop = 0;
    requestAnimationFrame(() => map.invalidateSize());
    return;
  } else if (v === "source" && window.TerraSources) {
    $("detail").hidden = false;
    await window.TerraSources.show(id);
    if (generation !== routeGeneration) return;
    $("sidebar").scrollTop = 0;
    requestAnimationFrame(() => map.invalidateSize());
    return;
  } else if (v === "new-area" && window.TerraSources) {
    $("detail").hidden = false;
    await window.TerraSources.showCreate();
  } else {
    $("browse").hidden = false;
    renderBrowse();
    window.TerraCatalog?.renderList();
    window.TerraSources?.sync();
  }
  if (generation !== routeGeneration) return;
  document.title = selected ? selected.name + " — Terra" : "Terra";
  $("sidebar").scrollTop = 0;
  requestAnimationFrame(() => {
    if (generation !== routeGeneration) return;
    map.invalidateSize();
    if (returnView) map.stop().setView(returnView.center, returnView.zoom, {animate: false});
  });
}
// Shared map controls for sourced areas and catalog records.
window.TerraApp = {
  map,
  mapPoint,
  mapCluster,
  overview,
  sites,
  hasMapFilter,
  hostedWorkspace,
  privateFilesButton,
  api,
  el,
  btn,
  guard,
  message,
  deleteButton,
  openAuth,
  requireUser,
  link,
  places: () => places,
  backHash: () => backHash,
  viewContext,
  view,
  user: () => session.user,
  session: () => session,
  refresh,
  baseName: () => $("basemap").value,
  setBase(name) {
    if (!bases[name] || $("basemap").value === name) return;
    $("basemap").value = name;
    $("basemap").onchange();
  },
};
$("auth-form").onsubmit = (e) => {
  e.preventDefault();
  guard(async () => {
    try {
      const form = $("auth-form");
      await api(
        authMode === "reset"
          ? "/reset-password"
          : authMode === "register"
            ? "/register"
            : "/login",
        "POST",
        {
          token: location.hash.split("/")[2],
          name: $("auth-name").value,
          email: $("auth-email").value,
          password: $("auth-password").value,
        },
      );
      const next = authMode === "reset" ? null : afterAuth;
      form.reset();
      $("auth").close();
      await refresh();
      if (authMode === "reset") location.hash = "/";
      if (!next?.keepView) await route();
      if (next) await next.run();
    } catch (e) {
      $("auth-error").textContent = e.message;
    }
  });
};
$("forgot-password").onclick = () =>
  guard(async () => {
    if (!$("auth-email").reportValidity()) return;
    await api("/forgot-password", "POST", { email: $("auth-email").value });
    $("auth-error").textContent =
      "If that account exists, a reset email has been requested.";
  });
$("auth-toggle").onclick = () => {
  authMode = authMode === "login" ? "register" : "login";
  authState();
};
$("close-auth").onclick = () => $("auth").close();
$("auth").addEventListener("close", () => (afterAuth = null));
$("add-place").onclick = () => {
  if (requireUser({ run: () => (location.hash = "/new") }))
    location.hash = "/new";
};
$("account").onclick = () => {
  if (!session.user) return openAuth();
  window.TerraAccount?.sync(session);
  $("account-name").textContent =
    session.user.name + " · " + session.user.email;
  $("account-dialog").showModal();
};
$("close-account").onclick = () => $("account-dialog").close();
$("logout").onclick = () =>
  guard(async () => {
    if (dirty && !confirm("Discard unsaved changes to this place?")) return;
    dirty = false;
    await api("/logout", "POST");
    $("account-dialog").close();
    session = { user: null, csrf: null };
    window.TerraAccount?.sync(session);
    places = [];
    saved = [];
    location.hash = "/";
    await route();
    await refresh();
    await route();
  });
window.addEventListener("terra:account-changed", (event) => guard(async () => {
  dirty = false;
  $("account-dialog").close();
  $("auth").close();
  session = {user: null, csrf: null};
  places = [];
  saved = [];
  window.TerraAccount?.sync(session);
  location.hash = "/";
  await route();
  await refresh();
  await route();
  message(event.detail?.action === "deleted" ? "Account removed." : "Password updated.");
}));
$("password-form").onsubmit = (e) => {
  e.preventDefault();
  guard(async () => {
    const data = new FormData(e.target);
    try {
      await api("/password", "POST", {
        current: data.get("current"),
        password: data.get("password"),
      });
      await refreshSession();
      e.target.reset();
      $("password-status").textContent = "Password updated";
    } catch (e) {
      $("password-status").textContent = e.message;
    }
  });
};
$("basemap").onchange = () => {
  map.removeLayer(base);
  base = bases[$("basemap").value].addTo(map);
  base.bringToBack();
};
$("retry-map").onclick = () => { tileRecovery.retry(); karst.retry(); };
$("karst").onchange = () => {
  karst.setEnabled($("karst").checked);
  updateKarstInfo();
};
function updateKarstInfo() {
  const description = karst.description();
  $("karst").closest("label").title = description;
  $("karst-status").textContent = description;
}
for (const source of karst.sources) {
  const paragraph = el("p");
  paragraph.append(link(source.title, source.url), ": " + source.description);
  for (const legend of source.legends || [{title: "Legend", url: source.legendUrl}]) {
    paragraph.append(" · ", link(legend.title + (source.legends ? " legend" : ""), legend.url));
  }
  $("karst-sources").append(paragraph);
}
map.on("moveend zoomend", updateKarstInfo);
updateKarstInfo();
$("layer-info").onclick = () => $("source-dialog").showModal();
$("close-sources").onclick = () => $("source-dialog").close();
for (const id of ["search", "type", "access"])
  $(id).addEventListener(id === "search" ? "input" : "change", renderBrowse);
for (const home of document.querySelectorAll('header a[href="#/"]')) {
  home.addEventListener("click", () => {
    if (!hasMapFilter()) return;
    for (const id of ["search", "type", "access"]) $(id).value = "";
    $("type").dispatchEvent(new Event("change"));
  });
}
$("fit").onclick = () => {
  const list = filter();
  const points = list.map((p) => [p.lat, p.lng]);
  points.push(...(window.TerraCatalog?.searchPoints() || []));
  const sourceBounds = window.TerraSources?.bounds();
  if (sourceBounds?.isValid()) {
    points.push(sourceBounds.getSouthWest(), sourceBounds.getNorthEast());
  }
  if (points.length)
    map.fitBounds(
      points,
      { padding: [30, 30], maxZoom: 15 },
    );
};
// Unsaved-changes guard for the place editor. Declining restores the editor
// URL without re-routing, so the open draft is kept.
window.addEventListener("hashchange", () => {
  if (dirty && editorHash && location.hash !== editorHash) {
    if (!confirm("Discard unsaved changes to this place?")) {
      history.replaceState(null, "", editorHash);
      return;
    }
    dirty = false;
  }
  guard(route);
});
window.addEventListener("beforeunload", (e) => {
  if (!dirty) return;
  e.preventDefault();
  e.returnValue = "";
});
guard(async () => {
  await refresh();
  await route();
  const url = new URL(location.href);
  if (url.searchParams.has("register")) {
    url.searchParams.delete("register");
    history.replaceState(null, "", url);
    if (!session.user) {
      authMode = "register";
      authState();
      $("auth").showModal();
    }
  }
});
