"use strict";

const $ = id => document.getElementById(id);
const ROOT = "/api/evidence-sites";
const KINDS = ["Cave", "Tunnel", "Mine", "Lava tube", "Catacomb", "Storm drain", "Heritage site", "Other"];
const FIELD_LABELS = {unverified: "Unverified location", visited: "Reported visit", not_found: "Searched, not found"};
const ORIENTATIONS = {unknown: "Unknown", vertical: "Vertical", horizontal: "Horizontal", mixed: "Mixed"};
const PRIVACY = {private: "Private", pending: "Awaiting review", public: "Public"};
const SOURCE_LABELS = {government: "Government source", academic: "Academic source", organization: "Organization", forum: "Forum", other: "Other source"};
const FILE_LIMIT = 20 * 1024 * 1024;
const PHOTO_NAME = /\.(?:png|jpe?g|webp)$/i;
const GEO_CENTER = [39.0, -98.0];
let session = {user: null, csrf: null};
let areas = [];
let nextOffset = null;
let detail = null;
let selected = null;
let viewEpoch = 0;
let mutationPending = false;
let map = null;
let mapGeometry = null;
let mapDrafts = null;
let areaCircle = null;
let pickMode = "";
let currentAreaDraft = null;
let streetLayer = null;
let tileRecovery = null;
let mapAttribution = null;
let basemapContext = null;
let gridAttributionVisible = true;
const circleDraft = {revision: 0, imageRevision: 0, sourceUrl: "", image: null, controls: [], pick: "landmark"};

function el(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function putText(id, text) {
  $(id).textContent = text;
}

function status(text) {
  putText("status", text);
}

function sitePath(id) {
  return ROOT + "/" + encodeURIComponent(id);
}

function observationPath(site, observation) {
  return sitePath(site) + "/observations/" + encodeURIComponent(observation);
}

async function api(path, method = "GET", payload, extraHeaders = {}) {
  const headers = {...extraHeaders};
  let body;
  if (method !== "GET") {
    if (!session.csrf) throw new Error("Sign in through Terra to save this.");
    headers["X-CSRF-Token"] = session.csrf;
    if (payload instanceof File) {
      body = payload;
    } else if (payload !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(payload);
    }
  }
  const result = await fetch(path, {method, headers, body, credentials: "same-origin", cache: "no-store"});
  const value = await result.json().catch(() => ({}));
  if (result.ok) return value;
  if (result.status === 401 || (result.status === 403 && method !== "GET")) {
    const changed = await reloadSession();
    if (changed) {
      if (method !== "GET") await loadAreas();
      throw new Error("Your session changed. Sign in through Terra and try again.");
    }
  }
  throw new Error(typeof value.detail === "string" ? value.detail : "Terra could not complete the request.");
}

function setOptions(select, labels) {
  select.replaceChildren(...Object.entries(labels).map(([value, title]) => {
    const option = el("option", title);
    option.value = value;
    return option;
  }));
}

function button(text, click, className) {
  const control = el("button", text, className);
  control.type = "button";
  if (click) control.addEventListener("click", click);
  return control;
}

function card(title) {
  const box = el("article", null, "record");
  box.append(el("h3", title));
  return box;
}

function paragraph(text, className) {
  return el("p", text, className);
}

function externalLink(url, label) {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    if (!["https:", "http:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
    const link = el("a", label);
    link.href = parsed.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.referrerPolicy = "no-referrer";
    return link;
  } catch {
    return null;
  }
}

function coordinatePair(lat, lon) {
  return Number.isFinite(lat) && Number.isFinite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
}

function coordsFromInputs(latId, lonId) {
  const lat = $(latId).valueAsNumber;
  const lon = $(lonId).valueAsNumber;
  return coordinatePair(lat, lon) ? [lat, lon] : null;
}

function distanceLabel(meters) {
  if (!Number.isFinite(meters)) return "";
  return new Intl.NumberFormat(undefined, {maximumFractionDigits: 1})
    .format(meters < 1000 ? meters : meters / 1000) + (meters < 1000 ? " m" : " km");
}

function coordinatesLabel(lat, lon, digits = 5) {
  if (!coordinatePair(lat, lon)) return "Coordinates unavailable";
  return lat.toFixed(digits) + ", " + lon.toFixed(digits);
}

function createMap() {
  if (map) return;
  map = L.map("area-map", {attributionControl: false, minZoom: 2, maxZoom: 19, scrollWheelZoom: false});
  map.setView(GEO_CENTER, 4);
  mapGeometry = L.featureGroup().addTo(map);
  mapDrafts = L.featureGroup().addTo(map);
  mapAttribution = L.control.attribution({prefix: false}).addTo(map);
  mapAttribution.addAttribution("Coordinate grid");
  streetLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  });
  tileRecovery = TerraTiles.watch(map, [{name: "Street map", layer: streetLayer}], failed => {
    $("map-layer-error").hidden = !failed.length;
  });
  L.control.scale({imperial: false}).addTo(map);
  map.on("click", handleMapClick);
  const drawCenter = () => {
    const center = map.getCenter().wrap();
    putText("map-center", "Map center " + coordinatesLabel(center.lat, center.lng));
  };
  map.on("moveend", drawCenter);
  drawCenter();
}

function setMapContext(context, defaultStreetMap) {
  if (basemapContext === context) return;
  // Remove the old tiles before moving the view to a private draft.
  if (map.hasLayer(streetLayer)) map.removeLayer(streetLayer);
  $("street-map").checked = defaultStreetMap;
  basemapContext = context;
}

function applyStreetMap() {
  if (!map) return;
  const enabled = $("street-map").checked;
  if (enabled && !map.hasLayer(streetLayer)) streetLayer.addTo(map);
  if (!enabled && map.hasLayer(streetLayer)) map.removeLayer(streetLayer);
  if (enabled && gridAttributionVisible) mapAttribution.removeAttribution("Coordinate grid");
  if (!enabled && !gridAttributionVisible) mapAttribution.addAttribution("Coordinate grid");
  gridAttributionVisible = !enabled;
}

function fitBounds(layer) {
  if (!map || !layer?.getBounds().isValid()) return;
  map.invalidateSize();
  map.fitBounds(layer.getBounds(), {padding: [24, 24], maxZoom: 16, animate: false});
}

function renderMap(refit) {
  if (!detail) return;
  const {site, observations} = detail;
  $("area-map-region").hidden = false;
  createMap();
  setMapContext(site.id + ":" + site.status, site.status === "public");
  mapGeometry.clearLayers();
  putText("area-title", site.name);
  putText("area-summary", [site.kind, PRIVACY[site.status], distanceLabel(site.radius_m) + " estimated radius"].filter(Boolean).join(" · "));
  const centerAvailable = coordinatePair(site.lat, site.lon) && Math.abs(site.lat) <= 85;
  areaCircle = centerAvailable && Number.isFinite(site.radius_m)
    ? L.circle([site.lat, site.lon], {radius: site.radius_m, color: "#6fdabf", fillOpacity: .13, weight: 2, interactive: false})
    : null;
  if (areaCircle) {
    mapGeometry.addLayer(areaCircle);
    if (refit) fitBounds(areaCircle);
  }
  for (const row of observations) {
    if (!coordinatePair(row.lat, row.lon) || Math.abs(row.lat) > 85) continue;
    const center = [row.lat, row.lon];
    const color = row.approximate ? "#fed89a" : "#abc9ff";
    if (row.approximate && row.radius_m > 0) {
      L.circle(center, {radius: row.radius_m, color, fillOpacity: .05, weight: 1, dashArray: "4 4", interactive: false}).addTo(mapGeometry);
    }
    const dot = L.circleMarker(center, {radius: 6, color: "#182025", fillColor: color, fillOpacity: 1, weight: 2});
    const label = FIELD_LABELS[row.kind] || "Reported location";
    dot.bindTooltip(el("span", row.approximate ? label + " · approximate" : label));
    dot.on("click", () => {
      const record = $("observation-" + row.id);
      record?.scrollIntoView({block: "nearest"});
      record?.focus({preventScroll: true});
    });
    mapGeometry.addLayer(dot);
  }
  if (refit && !areaCircle) fitBounds(mapGeometry);
  map.invalidateSize();
  applyStreetMap();
}

function updatePickMode(mode) {
  pickMode = mode;
  $("area-map").classList.toggle("picking", !!mode);
  $("choose-location").setAttribute("aria-pressed", String(mode === "observation"));
  $("draw-area").setAttribute("aria-pressed", String(mode.startsWith("area-")));
}

function fieldPin(refit = false) {
  if (!map || !$("new-area-region").hidden) return;
  mapDrafts.clearLayers();
  const point = coordsFromInputs("latitude", "longitude");
  if (!point || Math.abs(point[0]) > 85) return;
  const pin = L.circleMarker(point, {
    radius: 7, color: "#f4dd91", fillOpacity: .5, weight: 2, interactive: false,
  }).addTo(mapDrafts);
  const radius = $("observation-radius").valueAsNumber;
  if (Number.isFinite(radius) && radius > 0) {
    L.circle(point, {radius, color: "#f4dd91", fillOpacity: .08, weight: 1, interactive: false}).addTo(mapDrafts);
  }
  if (refit) map.panTo(pin.getLatLng(), {animate: false});
}

function updateAreaDraft(refit) {
  if (!map || $("new-area-region").hidden) return;
  mapDrafts.clearLayers();
  const center = coordsFromInputs("new-area-lat", "new-area-lon");
  if (!center || Math.abs(center[0]) > 85) return;
  const radius = $("new-area-radius").valueAsNumber;
  if (Number.isFinite(radius) && radius > 0) {
    L.circle(center, {radius, color: "#6fdabf", fillOpacity: .19, weight: 2, interactive: false}).addTo(mapDrafts);
    if (refit) fitBounds(mapDrafts);
  } else {
    L.circleMarker(center, {radius: 5, color: "#6fdabf", interactive: false}).addTo(mapDrafts);
    if (refit) map.setView(center, 10, {animate: false});
  }
}

function handleMapClick(event) {
  const original = event.latlng.wrap();
  const point = [original.lat, original.lng];
  if (Math.abs(point[0]) > 85) return;
  if (pickMode === "area-center") {
    currentAreaDraft = point;
    $("new-area-lat").value = point[0].toFixed(6);
    $("new-area-lon").value = point[1].toFixed(6);
    $("new-area-radius").value = "";
    updateAreaDraft(false);
    updatePickMode("area-edge");
    putText("new-area-location-status", "Now set an edge of the estimated search area.");
  } else if (pickMode === "area-edge") {
    const distance = Math.round(map.distance(currentAreaDraft, point));
    if (distance < 1) {
      putText("new-area-location-status", "Pick a point farther from the center.");
      return;
    }
    if (distance > 50000) {
      putText("new-area-location-status", "Zoom in and select an edge within 50 km of the center.");
      return;
    }
    $("new-area-radius").value = distance;
    putText("new-area-location-status", distanceLabel(distance) + " estimated radius. You can adjust it before saving.");
    updateAreaDraft(false);
    updatePickMode("");
  } else if (pickMode === "observation") {
    $("latitude").value = point[0].toFixed(6);
    $("longitude").value = point[1].toFixed(6);
    putText("location-status", "Location set. You can adjust the coordinates before saving.");
    updatePickMode("");
    fieldPin();
    $("observation-note").focus();
  }
}

function renderAreas() {
  const filter = $("area-filter").value.trim().toLowerCase();
  const rows = areas.filter(site => (site.name + " " + site.kind).toLowerCase().includes(filter));
  const holder = $("area-list");
  holder.replaceChildren();
  if (!rows.length) {
    holder.append(el("li", filter ? "No matching areas." : "No search areas yet.", "hint"));
    return;
  }
  for (const site of rows) {
    const li = el("li");
    const action = button(site.name, () => {
      if (!mutationPending) openArea(site.id).catch(error => status(error.message));
    });
    action.setAttribute("aria-current", String(site.id === selected));
    action.append(el("small", [site.kind, PRIVACY[site.status], distanceLabel(site.radius_m)].filter(Boolean).join(" · ")));
    li.append(action);
    holder.append(li);
  }
}

function renderSources(site) {
  const holder = $("source-list");
  holder.replaceChildren();
  if (site.uncertainty_method) {
    const method = card("How the radius was estimated");
    method.append(paragraph(site.uncertainty_method, "record-note"));
    holder.append(method);
  }
  if (site.summary) {
    const summary = card("Area summary");
    summary.append(paragraph(site.summary, "record-note"));
    holder.append(summary);
  }
  if (!site.sources?.length) {
    holder.append(paragraph("No source evidence is attached.", "hint"));
  } else {
    for (const [index, source] of site.sources.entries()) {
      const box = card(source.title);
      box.append(paragraph([SOURCE_LABELS[source.kind] || "Source", source.locator].filter(Boolean).join(" · "), "hint"));
      if (source.excerpt) box.append(paragraph(source.excerpt, "record-note"));
      const links = el("p", null, "record-links");
      const original = externalLink(source.url, "Open original source");
      if (original) links.append(original);
      if (source.excerpt) {
        const cached = el("a", "Download saved extract");
        cached.href = sitePath(site.id) + "/sources/" + index + "/snapshot";
        cached.download = "";
        links.append(cached);
      }
      if (links.childElementCount) box.append(links);
      holder.append(box);
    }
  }
  holder.append(moderationControls(site, sitePath(site.id)));
}

function mutation(control, action, feedback = status) {
  return async function () {
    if (mutationPending) return;
    mutationPending = true;
    if (control) control.disabled = true;
    feedback("");
    try {
      await action();
    } catch (error) {
      feedback(error.message);
    } finally {
      mutationPending = false;
      if (control) control.disabled = false;
    }
  };
}

function moderationControls(record, path) {
  const controls = el("div", null, "record-links");
  if (!session.user || !record) return controls;
  const isSite = Array.isArray(record.sources);
  if (record.owner && record.status === "private") {
    const discard = button(isSite ? "Delete private area" : "Delete private observation");
    discard.onclick = mutation(discard, async () => {
      const question = isSite
        ? "Delete this private search area and your linked observations and files?"
        : "Delete this private observation and its files?";
      if (!window.confirm(question)) return;
      await api(path, "DELETE");
      await loadAreas(isSite ? null : selected, !isSite);
      status(isSite ? "Private search area deleted." : "Private observation deleted.");
    });
    controls.append(discard);
  }
  if (record.owner && record.status === "private" && !record.sensitive) {
    const canSubmit = isSite ? record.sources.length > 0 && record.radius_m >= 250 : detail.site.status === "public" && !detail.site.sensitive;
    if (canSubmit) {
      const includeFiles = el("input");
      includeFiles.type = "checkbox";
      if (!isSite && record.files?.some(file => PHOTO_NAME.test(file.name))) {
        const label = el("label", null, "check");
        label.append(includeFiles, " Also submit photos for review");
        controls.append(label);
      }
      const submit = button("Submit for review");
      submit.onclick = mutation(submit, async () => {
        const payload = includeFiles.checked ? {include_files: true} : {};
        await api(path + "/submit", "POST", payload);
        await loadAreas(selected, true);
        status("Submitted for review.");
      });
      controls.append(submit);
    } else if (isSite && record.radius_m < 250 && record.sources.length) {
      controls.append(paragraph("Public search areas require a radius of at least 250 m.", "hint"));
    }
  }
  if (record.owner && ["pending", "public"].includes(record.status)) {
    const label = record.status === "pending" ? "Withdraw from review" : "Remove from public view";
    const withdraw = button(label);
    withdraw.onclick = mutation(withdraw, async () => {
      const question = isSite ? label + " and hide its linked public observations?" : label + "?";
      if (!window.confirm(question)) return;
      await api(path + "/withdraw", "POST", {});
      await loadAreas(selected, true);
      status("Record is private.");
    });
    controls.append(withdraw);
  }
  if (session.user.role === "admin" && record.status === "pending" && !record.owner) {
    const reviewer = el("details");
    reviewer.append(el("summary", "Review public sharing"));
    reviewer.append(paragraph("Check the source, access restrictions, and location sensitivity before approving.", "hint"));
    const includeFiles = el("input");
    includeFiles.type = "checkbox";
    if (record.files_requested && !isSite) {
      const label = el("label", null, "check");
      label.append(includeFiles, " Include sanitized copies of photos after reviewing their contents");
      reviewer.append(label);
    }
    for (const [decision, label] of [["approve", "Approve public sharing"], ["return", "Return to private"]]) {
      const action = button(label);
      action.onclick = mutation(action, async () => {
        if (!window.confirm(label + "?")) return;
        const payload = {decision, confirmed: true};
        if (decision === "approve" && includeFiles.checked) payload.include_files = true;
        await api(path + "/moderate", "POST", payload);
        await loadAreas(selected, true);
        status(decision === "approve" ? "Public sharing approved." : "Returned to private.");
      });
      reviewer.append(action);
    }
    controls.append(reviewer);
  }
  return controls;
}

function renderObservationFiles(box, observation, site) {
  if (observation.files?.length) {
    const list = el("ul");
    for (const file of observation.files) {
      const item = el("li");
      const download = el("a", file.name);
      download.href = "/api/evidence-files/" + encodeURIComponent(file.id);
      download.download = "";
      item.append(download);
      list.append(item);
    }
    box.append(list);
  }
  if (!observation.owner || observation.status !== "private") return;
  const appendFiles = el("details");
  appendFiles.append(el("summary", "Attach photos or documents"));
  const fileField = el("input");
  fileField.type = "file";
  fileField.multiple = true;
  fileField.accept = $("observation-files").accept;
  const label = el("label", "Select files");
  label.append(fileField);
  const upload = button("Upload selected files");
  upload.onclick = mutation(upload, async () => {
    const files = [...fileField.files];
    verifyFiles(files);
    if (!files.length) throw new Error("Select a file to attach.");
    const failures = await uploadFiles(observationPath(site.id, observation.id), files);
    await refreshOpenArea(site.id, true);
    status(failures.length ? failures.join(" ") : "Attachments saved.");
  });
  appendFiles.append(label, upload);
  box.append(appendFiles);
}

function renderObservations(rows, site) {
  const holder = $("observation-list");
  holder.replaceChildren();
  if (!rows.length) holder.append(paragraph("No location-linked observations have been added.", "hint"));
  for (const observation of rows) {
    const box = card(FIELD_LABELS[observation.kind] || "Reported location");
    box.id = "observation-" + observation.id;
    box.tabIndex = -1;
    const coordinates = coordinatesLabel(observation.lat, observation.lon, observation.approximate ? 2 : 5);
    const location = observation.approximate ? "Approximate location" : "Private location";
    box.append(paragraph([
      observation.owner ? "Your observation" : "Community observation",
      PRIVACY[observation.status],
      location + " " + coordinates,
      observation.radius_m > 0 ? distanceLabel(observation.radius_m) + " radius" : "",
    ].filter(Boolean).join(" · "), "hint"));
    if (observation.orientation && observation.orientation !== "unknown") {
      box.append(paragraph("Reported layout " + (ORIENTATIONS[observation.orientation] || observation.orientation)));
    }
    if (observation.rope_notes) {
      box.append(paragraph("Reported rope information", "hint"));
      box.append(paragraph(observation.rope_notes, "record-note"));
    }
    if (observation.trip_notes) box.append(paragraph(observation.trip_notes, "record-note"));
    renderObservationFiles(box, observation, site);
    box.append(moderationControls(observation, observationPath(site.id, observation.id)));
    holder.append(box);
  }
}

function updateContribution() {
  const site = detail?.site;
  $("contribution-region").hidden = !site;
  $("sign-in-prompt").hidden = !!session.user;
  $("contribution-form").hidden = !session.user || (site?.status !== "public" && !site?.owner);
  const canShare = site?.status === "public" && !site.sensitive;
  $("sharing-fields").hidden = !canShare;
  if (!canShare) $("share-publicly").checked = false;
  putText("sharing-status", canShare ? "Sharing requires review. Public viewers receive an approximate location." : "This observation stays in your account.");
  $("file-fields").hidden = false;
  updateShareButton();
}

function updateShareButton() {
  const sharing = $("share-publicly").checked;
  const includeAvailable = sharing && [...$("observation-files").files].some(file => PHOTO_NAME.test(file.name));
  $("sharing-files-fields").hidden = !includeAvailable;
  if (!includeAvailable) $("include-files").checked = false;
  putText("save-observation", sharing ? "Save and submit for review" : "Save private observation");
}

function resetContribution() {
  $("contribution-form").reset();
  $("observation-radius").required = true;
  $("observation-radius").min = "1";
  putText("form-status", "");
  putText("location-status", "Enter coordinates or set a location on the map.");
  updatePickMode("");
  if (mapDrafts) mapDrafts.clearLayers();
  updateShareButton();
}

function showArea(refit) {
  if (!$("new-area-region").hidden) resetCircleDraft();
  $("new-area-region").hidden = true;
  $("source-region").hidden = false;
  $("observation-region").hidden = false;
  renderMap(refit);
  renderSources(detail.site);
  renderObservations(detail.observations, detail.site);
  updateContribution();
  fieldPin();
}

function hideArea() {
  if (!$("new-area-region").hidden) resetCircleDraft();
  for (const id of ["area-map-region", "source-region", "observation-region", "contribution-region", "new-area-region"]) {
    $(id).hidden = true;
  }
  mapGeometry?.clearLayers();
  mapDrafts?.clearLayers();
  areaCircle = null;
  if (map && streetLayer && map.hasLayer(streetLayer)) map.removeLayer(streetLayer);
  basemapContext = null;
  $("source-list").replaceChildren();
  $("observation-list").replaceChildren();
}

async function loadAreas(preferred, preserve = false) {
  const epoch = ++viewEpoch;
  const response = await api(ROOT);
  if (epoch !== viewEpoch) return;
  areas = response.sites || [];
  nextOffset = response.next_offset ?? null;
  $("more-areas").hidden = nextOffset === null;
  $("search-workspace").hidden = false;
  $("start-area").hidden = !session.user;
  const existing = areas.find(site => site.id === preferred);
  const next = existing || areas[0];
  renderAreas();
  if (next) {
    await openArea(next.id, preserve && next.id === selected);
  } else {
    selected = detail = null;
    resetContribution();
    hideArea();
  }
}

async function loadMoreAreas() {
  if (nextOffset === null) return;
  const epoch = viewEpoch;
  const response = await api(ROOT + "?offset=" + encodeURIComponent(nextOffset));
  if (epoch !== viewEpoch) return;
  const known = new Set(areas.map(site => site.id));
  areas.push(...response.sites.filter(site => !known.has(site.id)));
  nextOffset = response.next_offset ?? null;
  $("more-areas").hidden = nextOffset === null;
  renderAreas();
}

async function openArea(id, preserve = false) {
  const epoch = ++viewEpoch;
  const next = await api(sitePath(id));
  if (epoch !== viewEpoch) return;
  const changingArea = selected !== id || !$("new-area-region").hidden;
  detail = {site: next.site, observations: next.observations || []};
  selected = id;
  if (changingArea || !preserve) resetContribution();
  renderAreas();
  showArea(changingArea || !preserve);
}

async function refreshOpenArea(id, preserve = true) {
  if (selected === id) await openArea(id, preserve);
}

async function reloadSession() {
  const response = await fetch("/api/session", {cache: "no-store", credentials: "same-origin"});
  if (!response.ok) throw new Error("Could not load your Terra session.");
  const latest = await response.json();
  const changed = latest.user?.id !== session.user?.id || latest.csrf !== session.csrf;
  session = latest;
  putText("account-state", session.user?.name ? "Signed in as " + session.user.name : "Viewing public areas");
  if (changed) {
    viewEpoch += 1;
    selected = detail = null;
    areas = [];
    nextOffset = null;
    $("more-areas").hidden = true;
    resetContribution();
    $("new-area-form").reset();
    $("area-list").replaceChildren();
    hideArea();
  }
  return changed;
}

function beginArea() {
  if (!session.user || mutationPending) return;
  $("new-area-form").reset();
  resetCircleDraft();
  $("new-area-import").open = false;
  $("new-area-source").open = false;
  $("new-source-id").value = "";
  $("new-source-kind").value = "other";
  $("new-area-sensitive").checked = true;
  putText("area-form-status", "");
  putText("area-import-status", "");
  putText("new-area-location-status", "Set a center and radius, or use the map.");
  resetContribution();
  $("new-area-region").hidden = false;
  $("source-region").hidden = true;
  $("observation-region").hidden = true;
  $("contribution-region").hidden = true;
  $("area-map-region").hidden = false;
  createMap();
  setMapContext("new-area", false);
  applyStreetMap();
  mapGeometry.clearLayers();
  map.invalidateSize();
  putText("area-title", "New search area");
  putText("area-summary", "Zoom to the grid coordinates, or enter a center below.");
  $("new-area-name").focus();
}

function importedText(value, limit) {
  if (typeof value !== "string") return "";
  const text = value.trim();
  if ([...text].length > limit || /[\u0000-\u0008\u000B\u000C\u000E-\u001F\uD800-\uDFFF]/u.test(text)) {
    throw new Error("The evidence contains text that is too long or uses unsupported characters.");
  }
  return text;
}

function applyCircleEvidence(evidence) {
  const {lat, lon, radius_m: radius} = evidence;
  const method = importedText(evidence.uncertainty_method, 800);
  if (!coordinatePair(lat, lon) || Math.abs(lat) > 85 || !Number.isFinite(radius) || radius < 1 || radius > 50000 || !method) {
    throw new Error("The circle needs valid coordinates, a radius from 1 to 50,000 m, and an estimation method.");
  }
  $("new-area-lat").value = lat;
  $("new-area-lon").value = lon;
  $("new-area-radius").value = radius;
  $("new-area-method").value = method;
  updatePickMode("");
  updateAreaDraft(true);
  putText("new-area-location-status", distanceLabel(radius) + " estimated radius.");
}

function circleValue(id) {
  const value = $(id).value.trim();
  return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value) ? Number(value) : NaN;
}

function circleNumber(id, label, low, high) {
  const number = circleValue(id);
  if (!Number.isFinite(number) || number < low || number > high) {
    throw new Error(label + " must be between " + low + " and " + high + ".");
  }
  return number;
}

function invalidatePendingCircle() {
  const estimate = $("circle-estimate");
  if (!estimate.disabled) return;
  circleDraft.revision += 1;
  estimate.disabled = false;
  putText("circle-estimate-status", "Evidence changed. Preview the estimate again.");
}

function renderCircleMarkers() {
  const holder = $("circle-image-markers");
  holder.replaceChildren();
  if (!circleDraft.image) return;
  const {width, height} = circleDraft.image;
  function marker(x, y, text, target = false) {
    if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || y < 0 || x >= width || y >= height) return;
    const pin = el("span", text, "circle-image-marker" + (target ? " is-target" : ""));
    pin.style.left = 100 * x / width + "%";
    pin.style.top = 100 * y / height + "%";
    holder.append(pin);
  }
  circleDraft.controls.forEach(({x, y}, index) => marker(x, y, index + 1));
  marker(circleValue("circle-control-x"), circleValue("circle-control-y"), "+");
  marker(circleValue("circle-target-x"), circleValue("circle-target-y"), "×", true);
}

function renderCircleControls() {
  const list = $("circle-control-list");
  list.replaceChildren(...circleDraft.controls.map(({x, y, lat, lon}, index) => {
    const row = el("li", `Pixel ${x}, ${y} → ${coordinatesLabel(lat, lon, 6)}`);
    const remove = button("Remove", () => {
      invalidatePendingCircle();
      circleDraft.controls.splice(index, 1);
      renderCircleControls();
      $("circle-add-landmark").focus();
    });
    remove.setAttribute("aria-label", `Remove landmark ${index + 1}`);
    row.append(remove);
    return row;
  }));
  renderCircleMarkers();
}

function setCirclePick(target) {
  circleDraft.pick = target;
  $("circle-pick-landmark").setAttribute("aria-pressed", String(target === "landmark"));
  $("circle-pick-place").setAttribute("aria-pressed", String(target === "place"));
  putText("circle-picker-status", target === "landmark"
    ? "Click a landmark, then enter its known coordinates below."
    : "Click the center of the marked place on the image.");
}

function clearCircleImage() {
  circleDraft.image = null;
  circleDraft.controls = [];
  $("circle-map-image").removeAttribute("src");
  $("circle-image-workspace").hidden = true;
  for (const id of ["circle-control-x", "circle-control-y", "circle-control-lat", "circle-control-lon",
    "circle-target-x", "circle-target-y"]) $(id).value = "";
  renderCircleControls();
}

function resetCircleDraft() {
  circleDraft.revision += 1;
  circleDraft.imageRevision += 1;
  circleDraft.sourceUrl = "";
  $("area-circle-tools").open = false;
  $("circle-evidence-kind").value = "distance";
  $("circle-map-file").value = "";
  $("circle-estimate").disabled = false;
  clearCircleImage();
  renderCircleMode();
}

function renderCircleMode() {
  const fromImage = $("circle-evidence-kind").value === "map";
  $("circle-image-fields").hidden = !fromImage;
  $("circle-distance-fields").hidden = fromImage;
  putText("circle-estimate-status", "");
}

async function loadCircleImage() {
  invalidatePendingCircle();
  const token = ++circleDraft.imageRevision;
  clearCircleImage();
  const file = $("circle-map-file").files[0];
  if (!file) return;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 12 * 1024 ** 2) {
    throw new Error("Choose a PNG, JPEG, or WebP map image up to 12 MB.");
  }
  const reader = new FileReader();
  const url = await new Promise((resolve, reject) => {
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("The map image could not be read."));
    reader.readAsDataURL(file);
  });
  const candidate = new Image();
  candidate.src = url;
  await candidate.decode().catch(() => { throw new Error("The map image could not be opened."); });
  if (token !== circleDraft.imageRevision) return;
  const width = candidate.naturalWidth;
  const height = candidate.naturalHeight;
  if (width > 10000 || height > 10000 || width * height > 32_000_000) {
    throw new Error("Choose a smaller image, up to 10,000 pixels on a side and 32 megapixels.");
  }
  circleDraft.image = {width, height};
  $("circle-map-image").src = url;
  $("circle-image-workspace").hidden = false;
  setCirclePick("landmark");
}

function pickCirclePixel(event) {
  if (!circleDraft.image) return;
  const bounds = event.currentTarget.getBoundingClientRect();
  if (bounds.width < 1 || bounds.height < 1) return;
  invalidatePendingCircle();
  const {width, height} = circleDraft.image;
  const x = Math.max(0, Math.min(width - 1, Math.floor((event.clientX - bounds.left) / bounds.width * width)));
  const y = Math.max(0, Math.min(height - 1, Math.floor((event.clientY - bounds.top) / bounds.height * height)));
  const landmark = circleDraft.pick === "landmark";
  const prefix = landmark ? "circle-control-" : "circle-target-";
  $(prefix + "x").value = x;
  $(prefix + "y").value = y;
  putText("circle-picker-status", landmark ? "Landmark selected. Enter its known coordinates and add it." : "Marked place selected.");
  renderCircleMarkers();
  if (landmark) $("circle-control-lat").focus({preventScroll: true});
}

function addCircleControl() {
  if (circleDraft.controls.length >= 40) throw new Error("Use at most 40 landmarks.");
  const point = {
    x: circleNumber("circle-control-x", "Landmark X", 0, (circleDraft.image?.width ?? 100001) - 1),
    y: circleNumber("circle-control-y", "Landmark Y", 0, (circleDraft.image?.height ?? 100001) - 1),
    lat: circleNumber("circle-control-lat", "Landmark latitude", -80, 80),
    lon: circleNumber("circle-control-lon", "Landmark longitude", -180, 180),
  };
  if (circleDraft.controls.some(({x, y}) => x === point.x && y === point.y)) {
    throw new Error("That image point is already a landmark.");
  }
  invalidatePendingCircle();
  circleDraft.controls.push(point);
  for (const id of ["circle-control-x", "circle-control-y", "circle-control-lat", "circle-control-lon"]) {
    $(id).value = "";
  }
  renderCircleControls();
  putText("circle-estimate-status", `${circleDraft.controls.length} landmarks added.`);
}

function circleEstimateInput() {
  const kind = $("circle-evidence-kind").value;
  if (kind === "map") {
    if (circleDraft.controls.length < 4) throw new Error("Add at least four landmarks.");
    return {
      kind, controls: circleDraft.controls,
      pin: {
        x: circleNumber("circle-target-x", "Marked place X", 0, (circleDraft.image?.width ?? 100001) - 1),
        y: circleNumber("circle-target-y", "Marked place Y", 0, (circleDraft.image?.height ?? 100001) - 1),
        uncertainty_px: circleNumber("circle-pin-uncertainty", "Mark uncertainty", .5, 10000),
      },
      control_accuracy_m: circleNumber("circle-control-accuracy", "Landmark uncertainty", 1, 50000),
    };
  }
  const anchorRole = $("circle-anchor-role").value.trim();
  const distance = $("circle-reported-distance").value.trim();
  if (!anchorRole || !distance) throw new Error("Name the known place and enter the reported distance.");
  const margin = $("circle-distance-margin").value.trim();
  return {
    kind, anchor_role: anchorRole, distance_value: distance, distance_unit: $("circle-distance-unit").value,
    lat: circleNumber("circle-anchor-lat", "Known latitude", -85, 85),
    lon: circleNumber("circle-anchor-lon", "Known longitude", -180, 180),
    margin_m: margin ? circleNumber("circle-distance-margin", "Extra uncertainty", 0, 50000) : 0,
  };
}

async function previewEvidenceCircle() {
  const revision = circleDraft.revision;
  const estimate = $("circle-estimate");
  const source = $("new-source-url").value.trim();
  const title = $("new-source-title").value.trim();
  if (!title || !externalLink(source, "")) {
    $("new-area-source").open = true;
    $(title ? "new-source-url" : "new-source-title").focus();
    putText("circle-estimate-status", "Add the source title and link before estimating.");
    return;
  }
  try {
    const payload = {...circleEstimateInput(), source_url: source, source_title: title};
    estimate.disabled = true;
    const value = await api("/api/evidence-circle", "POST", payload);
    if (revision !== circleDraft.revision || $("new-area-region").hidden) return;
    if (source !== $("new-source-url").value.trim()) throw new Error("The source link changed. Estimate again for the current link.");
    applyCircleEvidence(value);
    circleDraft.sourceUrl = source;
    putText("circle-estimate-status", `Draft circle · ${distanceLabel(value.radius_m)}. Review the center and radius before saving.`);
  } catch (error) {
    if (revision === circleDraft.revision) putText("circle-estimate-status", error.message);
  } finally {
    if (revision === circleDraft.revision) estimate.disabled = false;
  }
}

function readImportedDistance(evidence) {
  if (!["anchor_role", "distance_value", "distance_unit"].some(key => Object.hasOwn(evidence, key))) return null;
  const role = importedText(evidence.anchor_role, 120);
  const value = evidence.distance_value;
  const unit = evidence.distance_unit;
  const reported = importedText(evidence.reported_distance, 100);
  if (!role || !Number.isFinite(value) || value <= 0 || value > 1000000 ||
      ![...$("circle-distance-unit").options].some(option => option.value === unit)) {
    throw new Error("The distance clue needs a landmark, positive distance, and a supported unit.");
  }
  return {role, value, unit, reported};
}

function prefillDistanceClue(clue) {
  invalidatePendingCircle();
  $("area-circle-tools").open = true;
  $("circle-evidence-kind").value = "distance";
  renderCircleMode();
  $("circle-anchor-role").value = clue.role;
  $("circle-reported-distance").value = clue.value;
  $("circle-distance-unit").value = clue.unit;
  for (const id of ["circle-anchor-lat", "circle-anchor-lon", "circle-distance-margin"]) $(id).value = "";
  putText("circle-estimate-status", (clue.reported ? `Source distance: ${clue.reported}. ` : "") +
    "Verify the landmark and enter its coordinates.");
}

function importAreaEvidence() {
  const input = $("new-area-import-json");
  const evidence = JSON.parse(input.value);
  if (!evidence || typeof evidence !== "object" || Array.isArray(evidence)) {
    throw new Error("Paste one source record or uncertainty circle object.");
  }
  if (Object.hasOwn(evidence, "title") || Object.hasOwn(evidence, "url")) {
    const title = importedText(evidence.title, 140);
    const url = importedText(evidence.url, 1000);
    const locator = importedText(evidence.locator, 240);
    const excerpt = importedText(evidence.excerpt, 800);
    const sourceId = importedText(evidence.source_id, 100);
    if (!title || !externalLink(url, "")) throw new Error("The source record needs a title and an HTTP(S) URL.");
    const clue = readImportedDistance(evidence);
    $("new-source-title").value = title;
    $("new-source-url").value = url;
    $("new-source-kind").value = typeof evidence.kind === "string" && Object.hasOwn(SOURCE_LABELS, evidence.kind) ? evidence.kind : "other";
    $("new-source-locator").value = locator;
    $("new-source-excerpt").value = excerpt;
    $("new-source-id").value = sourceId;
    $("new-area-source").open = true;
    if (clue) prefillDistanceClue(clue);
    putText("area-import-status", clue ? "Source and reported distance filled in." : "Source fields filled in. Review them before saving.");
  } else {
    applyCircleEvidence(evidence);
    circleDraft.sourceUrl = "";
    putText("area-import-status", "Circle previewed. Review the coordinates and radius before saving.");
  }
  input.value = "";
}

function verifyFiles(files) {
  if (files.length > 6) throw new Error("Attach up to six files at a time.");
  if (files.some(file => file.size <= 0 || file.size > FILE_LIMIT)) {
    throw new Error("Each file must be between 1 byte and 20 MB.");
  }
}

async function uploadFiles(path, files) {
  const failures = [];
  for (const file of files) {
    try {
      await api(path + "/files", "POST", file, {"X-File-Name": encodeURIComponent(file.name)});
    } catch (error) {
      failures.push(file.name + ": " + error.message);
    }
  }
  return failures;
}

function ropeNotes() {
  const raw = $("rope-lengths").value.trim();
  if (!raw) return "";
  const sections = raw.split(",").map(section => section.trim());
  if (sections.length > 16 || sections.some(section => !/^\d+(?:\.\d+)?$/.test(section) || Number(section) <= 0 || Number(section) > 10000)) {
    throw new Error("Enter up to 16 positive rope lengths, separated by commas.");
  }
  return sections.join(", ") + " " + $("rope-unit").value + " across " + sections.length + (sections.length === 1 ? " section" : " sections");
}

async function saveObservation() {
  const site = detail?.site;
  const coordinates = coordsFromInputs("latitude", "longitude");
  if (!site || !coordinates) throw new Error("Set a valid location for the observation.");
  const kind = $("field-status").value;
  const radius = $("observation-radius").valueAsNumber;
  if (kind === "unverified" && !Number.isFinite(radius)) {
    throw new Error("Enter a location accuracy radius for an unverified observation.");
  }
  const files = [...$("observation-files").files];
  verifyFiles(files);
  const sharing = $("share-publicly").checked && !$("sharing-fields").hidden;
  const includeFiles = sharing && $("include-files").checked;
  const payload = {
    lat: coordinates[0], lon: coordinates[1], kind,
    orientation: $("entrance-type").value,
    rope_notes: ropeNotes(),
    trip_notes: $("observation-note").value.trim(),
  };
  payload.radius_m = Number.isFinite(radius) ? radius : 0;
  const save = await api(sitePath(site.id) + "/observations", "POST", payload);
  const observation = save.observation || save;
  if (!observation.id) throw new Error("Terra did not return the new observation ID.");
  const path = observationPath(site.id, observation.id);
  const failures = await uploadFiles(path, files);
  if (!failures.length && sharing) {
    try {
      await api(path + "/submit", "POST", includeFiles ? {include_files: true} : {});
    } catch (error) {
      failures.push("Sharing request: " + error.message);
    }
  }
  resetContribution();
  await refreshOpenArea(site.id, true);
  status(failures.length
    ? "Observation saved privately. " + failures.join(" ") + " You can retry from the saved observation."
    : sharing ? "Observation submitted for review." : "Private observation saved.");
}

async function saveArea() {
  const coordinates = coordsFromInputs("new-area-lat", "new-area-lon");
  if (!coordinates) throw new Error("Enter a valid center.");
  const radius = $("new-area-radius").valueAsNumber;
  if (!Number.isFinite(radius) || radius < 1) throw new Error("Enter an estimated radius in meters.");
  const title = $("new-source-title").value.trim();
  const url = $("new-source-url").value.trim();
  if ((title || url) && (!title || !externalLink(url, ""))) throw new Error("Enter a title and a valid HTTP(S) link for the source.");
  if (circleDraft.sourceUrl && (url !== circleDraft.sourceUrl || !title)) {
    $("new-area-source").open = true;
    $("area-circle-tools").open = true;
    throw new Error("Keep the source link for this estimate, or estimate a new circle from its replacement.");
  }
  const payload = {
    name: $("new-area-name").value.trim(), kind: $("new-area-kind").value,
    lat: coordinates[0], lon: coordinates[1], radius_m: radius,
    uncertainty_method: $("new-area-method").value.trim(), summary: $("new-area-summary").value.trim(),
    sensitive: $("new-area-sensitive").checked,
    sources: title ? [{
      title, url, kind: $("new-source-kind").value,
      source_id: $("new-source-id").value,
      locator: $("new-source-locator").value.trim(), excerpt: $("new-source-excerpt").value.trim(),
    }] : [],
  };
  const created = await api(ROOT, "POST", payload);
  const site = created.site || created;
  if (!site.id) throw new Error("Terra did not return the new search area ID.");
  updatePickMode("");
  await loadAreas(site.id);
  status("Private search area saved.");
}

function wire() {
  $("street-map").addEventListener("change", applyStreetMap);
  $("retry-street-map").addEventListener("click", () => tileRecovery?.retry());
  setOptions($("field-status"), FIELD_LABELS);
  setOptions($("entrance-type"), ORIENTATIONS);
  setOptions($("new-area-kind"), Object.fromEntries(KINDS.map(kind => [kind, kind])));
  setOptions($("new-source-kind"), SOURCE_LABELS);
  $("new-source-kind").value = "other";
  putText("file-hint", "Up to 20 MB per file and 100 MB per account. Documents stay private. Reviewers can approve a sanitized copy of a photo.");
  $("new-source-url").addEventListener("input", () => { $("new-source-id").value = ""; });
  $("area-circle-tools").addEventListener("input", invalidatePendingCircle);
  $("circle-evidence-kind").addEventListener("change", renderCircleMode);
  $("circle-map-file").addEventListener("change", async () => {
    const next = circleDraft.imageRevision + 1;
    putText("circle-estimate-status", "");
    try {
      await loadCircleImage();
    } catch (error) {
      if (next === circleDraft.imageRevision) putText("circle-estimate-status", error.message);
    }
  });
  $("circle-pick-landmark").addEventListener("click", () => setCirclePick("landmark"));
  $("circle-pick-place").addEventListener("click", () => setCirclePick("place"));
  $("circle-map-image").addEventListener("click", pickCirclePixel);
  for (const id of ["circle-control-x", "circle-control-y", "circle-target-x", "circle-target-y"]) {
    $(id).addEventListener("input", renderCircleMarkers);
  }
  $("circle-add-landmark").addEventListener("click", () => {
    try {
      addCircleControl();
    } catch (error) {
      putText("circle-estimate-status", error.message);
    }
  });
  $("circle-estimate").addEventListener("click", previewEvidenceCircle);
  $("apply-area-import").addEventListener("click", () => {
    try {
      importAreaEvidence();
    } catch (error) {
      putText("area-import-status", error instanceof SyntaxError ? "Paste one valid JSON object." : error.message);
    }
  });
  $("field-status").addEventListener("change", () => {
    const uncertain = $("field-status").value === "unverified";
    $("observation-radius").required = uncertain;
    $("observation-radius").min = uncertain ? "1" : "0";
  });
  $("observation-radius").required = true;
  $("area-filter").addEventListener("input", renderAreas);
  $("more-areas").onclick = mutation($("more-areas"), loadMoreAreas);
  $("share-publicly").addEventListener("change", updateShareButton);
  $("observation-files").addEventListener("change", updateShareButton);
  for (const id of ["latitude", "longitude", "observation-radius"]) {
    $(id).addEventListener("change", () => fieldPin());
  }
  for (const id of ["new-area-lat", "new-area-lon", "new-area-radius"]) {
    $(id).addEventListener("change", () => updateAreaDraft(false));
  }
  $("reset-map").addEventListener("click", () => {
    if ($("new-area-region").hidden) fitBounds(areaCircle || mapGeometry);
    else updateAreaDraft(true);
  });
  $("choose-location").addEventListener("click", () => {
    const cancel = pickMode === "observation";
    updatePickMode(cancel ? "" : "observation");
    putText("location-status", cancel ? "Enter coordinates or set a location on the map." : "Select the observation location in the map above.");
    if (!cancel) $("area-map").scrollIntoView({block: "nearest"});
  });
  $("draw-area").addEventListener("click", () => {
    const cancel = pickMode.startsWith("area-");
    updatePickMode(cancel ? "" : "area-center");
    putText("new-area-location-status", cancel ? "Set a center and radius, or use the map." : "Select the center of the search area on the map above.");
    if (!cancel) $("area-map").scrollIntoView({block: "nearest"});
  });
  $("preview-area").addEventListener("click", () => {
    updatePickMode("");
    const center = coordsFromInputs("new-area-lat", "new-area-lon");
    if (!center || Math.abs(center[0]) > 85) {
      putText("new-area-location-status", "Enter coordinates between 85° south and 85° north to preview on the map.");
      return;
    }
    const radius = $("new-area-radius").valueAsNumber;
    if (Number.isFinite(radius) && (radius < 1 || radius > 50000)) {
      $("new-area-radius").reportValidity();
      return;
    }
    updateAreaDraft(true);
    putText("new-area-location-status", radius > 0 ? distanceLabel(radius) + " estimated radius." : "Center set. Enter an estimated radius.");
    $("area-map").scrollIntoView({block: "nearest"});
  });
  $("start-area").addEventListener("click", beginArea);
  $("cancel-area").addEventListener("click", () => {
    if (mutationPending) return;
    resetCircleDraft();
    $("new-area-region").hidden = true;
    updatePickMode("");
    if (detail) showArea(true);
    else hideArea();
  });
  const submitArea = mutation($("save-area"), saveArea, message => putText("area-form-status", message));
  const submitObservation = mutation($("save-observation"), saveObservation, message => putText("form-status", message));
  $("new-area-form").addEventListener("submit", event => { event.preventDefault(); submitArea(); });
  $("contribution-form").addEventListener("submit", event => { event.preventDefault(); submitObservation(); });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    reloadSession().then(changed => changed && loadAreas()).catch(error => status(error.message));
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) reloadSession().then(changed => changed && loadAreas()).catch(error => status(error.message));
  });
}

async function initialize() {
  wire();
  await reloadSession();
  await loadAreas();
}

initialize().catch(error => status(error.message));
