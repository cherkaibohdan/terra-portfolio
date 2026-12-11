"use strict";

// Source circles and their observations share the main map and sidebar.
(() => {
  const T = window.TerraApp;
  if (!T) return;
  const {map, api, el, btn, guard, link, message} = T;
  const $ = id => document.getElementById(id);
  const ROOT = "/evidence-sites";
  const TYPES = ["Cave", "Lava tube", "Tunnel", "Storm drain", "Catacomb", "Mine", "Heritage site", "Other"];
  const ACCESS = {Unknown: "Unknown", Tour: "Tour", Trail: "Public trail", Viewpoint: "Viewpoint", Permit: "Permit", Permission: "Permission", Closed: "Closed"};
  const STATE = {private: "Private", pending: "Pending review", public: "Public"};
  const OUTCOME = {unverified: "Unverified location", visited: "Reported visit", not_found: "Searched, not found"};
  const SOURCE_TYPES = {government: "Government source", academic: "Academic source", organization: "Organization", forum: "Community source", other: "Source"};
  const SHOW_ON = ["", "source", "mine"];
  const FILE_LIMIT = 20 * 1024 * 1024;
  const FILE_ACCEPT = ".jpg,.jpeg,.png,.webp,.pdf,.txt,.gpx,.kml,.geojson,.json,.csv";
  const areasLayer = L.layerGroup();
  const selectedLayer = L.layerGroup();
  let areas = [];
  let loading = false;
  let error = "";
  let requestId = 0;
  let selectionId = 0;
  let opened = null;
  let pickHandler = null;
  let truncated = false;
  let loadedUser;
  let pendingDraft = null;

  function path(id, observation) {
    const base = ROOT + "/" + encodeURIComponent(id);
    return observation ? base + "/observations/" + encodeURIComponent(observation) : base;
  }

  function radiusLabel(value) {
    return value < 1000
      ? Math.round(value).toLocaleString() + " m"
      : new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(value / 1000) + " km";
  }

  const matches = window.TerraSiteGroups?.textMatches ||
    ((query, ...texts) => texts.join(" ").toLowerCase().includes(query.trim().toLowerCase()));

  function currentFilters(query = $("search").value.trim()) {
    // Session changes can reach route() before the replacement request finishes.
    if (loadedUser !== T.user()?.id) return [];
    return areas.filter(area =>
      (!query || matches(query, area.name, area.kind, area.summary)) &&
      (!$("type").value || area.kind === $("type").value) &&
      (!$("access").value || (area.access || "Unknown") === $("access").value) &&
      (T.view() !== "mine" || area.owner));
  }

  function insideView(area) {
    const bounds = map.getBounds();
    const latitudePadding = area.radius_m / 110574;
    const longitudePadding = area.radius_m / (111320 * Math.max(.1, Math.cos(area.lat * Math.PI / 180)));
    return area.lat + latitudePadding >= bounds.getSouth() &&
      area.lat - latitudePadding <= bounds.getNorth() &&
      area.lon + longitudePadding >= bounds.getWest() &&
      area.lon - longitudePadding <= bounds.getEast();
  }

  function drawArea(area, layer, selected = false) {
    if (!Number.isFinite(area.lat) || Math.abs(area.lat) > 85 ||
        !Number.isFinite(area.lon) || !Number.isFinite(area.radius_m)) return;
    const center = [area.lat, area.lon];
    const circle = selected || map.getZoom() >= 10 ? L.circle(center, {
      radius: area.radius_m, color: T.mapPoint.fillColor, weight: selected ? 2 : 1,
      fillOpacity: selected ? .12 : .05, interactive: false,
    }).addTo(layer) : null;
    const marker = L.circleMarker(center, {...T.mapPoint, radius: selected ? 7 : T.mapPoint.radius}).addTo(layer);
    marker.bindTooltip(el("span", area.name + " · " + radiusLabel(area.radius_m) + " search radius"));
    marker.on("click", () => { location.hash = "/source/" + encodeURIComponent(area.id); });
    collected?.push(circle, marker);
    return circle;
  }
  let collected = null;

  function siteEntry(area) {
    const source = (area.sources || []).find(s => /^https?:\/\//.test(s.url || ""));
    return {layer: "area", id: area.id, name: area.name, lat: area.lat, lng: area.lon, type: area.kind,
      radius_m: area.radius_m, access: ACCESS[area.access] || "", url: source?.url || "",
      label: "Survey area · " + radiusLabel(area.radius_m) + " radius",
      href: "#/source/" + encodeURIComponent(area.id), target: areasLayer,
      draw: () => {
        collected = [];
        drawArea(area, areasLayer);
        const out = collected.filter(Boolean);
        collected = null;
        return out;
      }};
  }

  // Every loaded public (or own) area passing the type and access filters joins
  // nearby same-site records, whether or not it is on screen or matches the search text.
  let contextKey = null;
  const entries = new WeakMap();
  function entryOf(area) {
    if (!entries.has(area)) entries.set(area, siteEntry(area));
    return entries.get(area);
  }
  function publishContext() {
    if (!T.sites) return;
    const key = [areas, loadedUser, $("type").value, $("access").value, T.view()];
    if (contextKey && key.every((value, index) => value === contextKey[index])) return;
    contextKey = key;
    const eligible = currentFilters("").filter(area => area.status === "public" || area.owner);
    T.sites.context("area", eligible.map(entryOf));
  }

  function drawAreaGroups(candidates) {
    const groups = new Map();
    const singles = [];
    for (const area of candidates) {
      if (!Number.isFinite(area.lat) || !Number.isFinite(area.lon) || !Number.isFinite(area.radius_m) || Math.abs(area.lat) > 85) continue;
      const key = area.lat.toFixed(5) + "," + area.lon.toFixed(5);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(area);
    }
    for (const group of groups.values()) {
      if (group.length === 1) {
        // Close in, single areas join same-site catalog records and places.
        if (T.sites) singles.push(entryOf(group[0]));
        else drawArea(group[0], areasLayer);
        continue;
      }
      const first = group[0];
      const marker = L.circleMarker([first.lat, first.lon], {
        ...T.mapCluster, radius: Math.min(26, 9 + 3.4 * Math.log10(group.length + 1)),
      }).addTo(areasLayer);
      marker.bindTooltip(el("span", String(group.length)), {
        permanent: true, direction: "center", className: "source-group-count", opacity: 1,
      });
      const popup = el("div", undefined, "source-group-popup");
      for (const area of group) {
        const anchor = el("a", area.name);
        anchor.href = "#/source/" + encodeURIComponent(area.id);
        popup.append(anchor);
      }
      marker.bindPopup(popup, {maxHeight: 260});
    }
    T.sites?.publish("area", singles);
  }

  function renderList() {
    const target = $("source-areas-list");
    if (!target) return;
    const visible = ["", "mine"].includes(T.view());
    target.hidden = !visible;
    target.replaceChildren();
    if (!visible || (T.view() === "" && !T.hasMapFilter())) return;
    const filtered = currentFilters();
    const matching = $("search").value.trim() || T.view() === "mine" ? filtered : filtered.filter(insideView);
    if (!matching.length && !loading && !error) return;
    if (error && !areas.length) {
      target.append(el("p", error, "muted search-feedback"), btn("Retry sources", load));
      return;
    }
    if (loading && !areas.length) {
      target.append(el("p", "Loading search areas…", "muted search-feedback"));
      return;
    }
    // A catalog or place card for the same site already lists this area.
    const listed = T.sites ? matching.filter(area => !T.sites.claimed(entryOf(area), ["catalog", "place"])) : matching;
    if (!listed.length && matching.length) return;
    for (const area of listed.slice(0, 30)) {
      const card = el("article", undefined, "card source-area-card");
      const heading = el("h2");
      const anchor = el("a", area.name);
      anchor.href = "#/source/" + encodeURIComponent(area.id);
      heading.append(anchor);
      card.append(heading, el("p", [area.kind, radiusLabel(area.radius_m) + " search radius",
        area.access && area.access !== "Unknown" ? ACCESS[area.access] : "",
        area.status !== "public" ? STATE[area.status] : ""].filter(Boolean).join(" · ")));
      const others = T.sites?.related(entryOf(area)) || [];
      if (others.length) card.append(T.sites.links(others, "Same site: "));
      target.append(card);
    }
    if (listed.length > 30 || truncated) target.append(el("p", "Zoom in or search to narrow the list.", "meta"));
  }

  function sync() {
    const visible = SHOW_ON.includes(T.view()) || (T.overview.active() && ["place","catalog"].includes(T.view()));
    if (visible && !map.hasLayer(areasLayer)) areasLayer.addTo(map);
    if (!visible && map.hasLayer(areasLayer)) map.removeLayer(areasLayer);
    areasLayer.clearLayers();
    publishContext();
    if (visible) {
      const all = currentFilters().filter(area => area.id !== opened?.site.id || T.view() !== "source");
      if (T.overview.active()) {
        T.overview.set("areas", loading ? null : all.map(a => ({lat: a.lat, lng: a.lon})));
        T.sites?.publish("area", []);
      } else drawAreaGroups(visibleSample(all.filter(insideView)));
    } else {
      T.overview.set("areas", []);
      T.sites?.publish("area", []);
    }
    if (!["source", "new-area"].includes(T.view())) hide();
    renderList();
  }

  function visibleSample(candidates) {
    const limit = 750;
    if (candidates.length <= limit) return candidates;
    const bounds = map.getBounds();
    const west = bounds.getWest(), south = bounds.getSouth();
    const width = Math.max(0.000001, bounds.getEast() - west);
    const height = Math.max(0.000001, bounds.getNorth() - south);
    const buckets = new Map();
    for (const area of candidates) {
      const column = Math.max(0, Math.min(19, Math.floor(20 * (area.lon - west) / width)));
      const row = Math.max(0, Math.min(11, Math.floor(12 * (area.lat - south) / height)));
      const key = row * 20 + column;
      if (!buckets.has(key)) buckets.set(key, []);
      buckets.get(key).push(area);
    }
    const sample = [];
    // Include each occupied part of the view before drawing more from a dense survey.
    for (let index = 0; sample.length < limit; index++) {
      for (const bucket of buckets.values()) {
        if (index < bucket.length) sample.push(bucket[index]);
        if (sample.length === limit) break;
      }
    }
    return sample;
  }

  async function load() {
    const ticket = ++requestId;
    const user = T.user()?.id;
    if (loadedUser !== user) {
      hide();
      if (pendingDraft?.owner !== user) pendingDraft = null;
      if (T.view() === "source") $("detail").replaceChildren(el("p", "Loading source…", "muted"));
    }
    loadedUser = user;
    loading = true;
    error = "";
    areas = [];
    sync();
    try {
      const result = [];
      let offset = 0;
      for (let page = 0; page < 15; page += 1) {
        const data = await api(ROOT + "?compact=true" + (offset ? "&offset=" + offset : ""));
        if (ticket !== requestId || user !== T.user()?.id) return;
        result.push(...data.sites);
        offset = data.next_offset;
        if (offset === null || offset === undefined) break;
      }
      if (ticket !== requestId || user !== T.user()?.id) return;
      areas = result;
      truncated = offset !== null && offset !== undefined;
    } catch (failure) {
      if (ticket !== requestId) return;
      if (failure.status !== 404) error = "Sources could not be loaded.";
    } finally {
      if (ticket === requestId) {
        loading = false;
        sync();
      }
    }
  }

  function hide() {
    selectionId += 1;
    opened = null;
    selectedLayer.clearLayers();
    if (map.hasLayer(selectedLayer)) map.removeLayer(selectedLayer);
    if (pickHandler) map.off("click", pickHandler);
    pickHandler = null;
    map.getContainer().classList.remove("source-picking");
  }

  function formField(labelText, input) {
    const label = el("label", labelText);
    label.append(input);
    return label;
  }

  function input(type, value, constraints = {}) {
    const field = el("input");
    field.type = type;
    if (value !== undefined) field.value = value;
    Object.assign(field, constraints);
    return field;
  }

  function select(values, value) {
    const field = el("select");
    for (const [key, text] of Object.entries(values)) {
      const option = el("option", text);
      option.value = key;
      field.append(option);
    }
    field.value = value;
    return field;
  }

  function action(label, perform, className) {
    const button = btn(label, async () => {
      button.disabled = true;
      try {
        await perform();
      } finally {
        button.disabled = false;
      }
    }, className);
    return button;
  }

  async function refreshArea(id, fit = false) {
    await load();
    if (T.view() === "source" && decodeURIComponent(location.hash.split("/")[2] || "") === id) {
      await show(id, {fit});
    }
  }

  function reviewControls(record, url, site) {
    const controls = el("div", undefined, "actions source-record-actions");
    if (record.owner) {
      if (record.status === "private") {
        const canShare = Array.isArray(record.sources)
          ? !record.sensitive && record.sources.length && record.radius_m >= 250
          : site.status === "public" && !site.sensitive;
        if (canShare) {
          const includePhotos = input("checkbox");
          const hasPhotos = !record.sources && record.files?.some(file => /\.(?:jpe?g|png|webp)$/i.test(file.name));
          if (hasPhotos) controls.append(formField("Include photos in review", includePhotos));
          controls.append(action("Submit for review", async () => {
            await api(url + "/submit", "POST", {include_files: hasPhotos && includePhotos.checked});
            await refreshArea(site.id);
            message("Submitted for review.");
          }));
        }
        controls.append(T.deleteButton("Delete private " + (record.sources ? "area" : "observation"), async () => {
          const stillCurrent = T.viewContext();
          await api(url, "DELETE");
          await load();
          if (!stillCurrent()) return;
          if (record.sources) location.hash = "/";
          else await show(site.id, {fit: false});
        }));
      } else {
        controls.append(action("Make private", async () => {
          await api(url + "/withdraw", "POST", {});
          await refreshArea(site.id);
          message("The record is private.");
        }));
      }
    }
    if (record.status === "pending" && T.user()?.role === "admin" && !record.owner) {
      const checked = input("checkbox");
      controls.append(formField("Source and sharing reviewed", checked));
      const sharePhotos = input("checkbox");
      if (record.files_requested) controls.append(formField("Publish submitted photos", sharePhotos));
      for (const [label, decision] of [["Publish", "approve"], ["Return", "return"]]) {
        controls.append(action(label, async () => {
          if (decision === "approve" && !checked.checked) throw Error("Confirm the source and sharing review.");
          await api(url + "/moderate", "POST", {
            decision, confirmed: checked.checked, include_files: !!record.files_requested && sharePhotos.checked,
          });
          await refreshArea(site.id);
        }));
      }
    }
    return controls;
  }

  function beginCreate(prefill = {}) {
    if (!T.user()) return T.requireUser({run: () => beginCreate(prefill)});
    const value = JSON.parse(JSON.stringify(prefill));
    for (const key of ["id", "owner", "status", "version"]) delete value[key];
    pendingDraft = {owner: T.user().id, value};
    if (T.view() === "new-area") showCreate();
    else location.hash = "/new-area";
  }

  function areaForm(site, stillCurrent) {
    const form = el("form", undefined, "source-form source-area-form");
    const name = input("text", site.name || "", {required: true, maxLength: 140});
    const kind = select(Object.fromEntries(TYPES.map(type => [type, type])), site.kind || "Cave");
    const access = select(ACCESS, site.access || "Unknown");
    const latitude = input("number", site.lat, {required: true, min: -85, max: 85, step: "any"});
    const longitude = input("number", site.lon, {required: true, min: -180, max: 180, step: "any"});
    const radius = input("number", site.radius_m, {required: true, min: 1, max: 50000, step: "any"});
    const coordinates = el("div", undefined, "source-coordinate-fields");
    coordinates.append(formField("Latitude", latitude), formField("Longitude", longitude), formField("Your search radius (m)", radius));
    const pick = btn("Pick on map", () => {
      if (pickHandler) {
        map.off("click", pickHandler);
        pickHandler = null;
        map.getContainer().classList.remove("source-picking");
        pick.textContent = "Pick on map";
        status.textContent = "Location selection cancelled.";
        return;
      }
      map.getContainer().classList.add("source-picking");
      pick.textContent = "Cancel map selection";
      status.textContent = "Click the centre of the search area.";
      pickHandler = event => {
        latitude.value = event.latlng.lat.toFixed(6);
        longitude.value = event.latlng.lng.toFixed(6);
        map.off("click", pickHandler);
        pickHandler = null;
        map.getContainer().classList.remove("source-picking");
        pick.textContent = "Pick on map";
        status.textContent = "Centre selected. Enter the search radius.";
      };
      map.on("click", pickHandler);
    });
    const method = el("textarea");
    Object.assign(method, {value: site.uncertainty_method || "", required: true, maxLength: 800, rows: 2});
    const summary = el("textarea");
    Object.assign(summary, {value: site.summary || "", maxLength: 1800, rows: 2});
    const sources = el("details", undefined, "source-extra");
    sources.open = !site.sources?.length || site.sources.some(source => !source.title || !source.url);
    sources.append(el("summary", "Source links"));
    const originals = site.sources?.length ? site.sources : [{title: "", url: "", kind: "other"}];
    const sourceFields = originals.map(original => {
      const source = {...original};
      const required = !site.id || !!site.sources?.length;
      const title = input("text", source.title || "", {required, maxLength: 140});
      const url = input("url", source.url || "", {required, maxLength: 1000});
      const locator = input("text", source.locator || "", {maxLength: 240});
      const fields = el("div", undefined, "source-edit-citation");
      fields.append(formField("Source title", title), formField("Source URL", url), formField("Page or section", locator));
      sources.append(fields);
      return {source, title, url, locator};
    });
    const sensitive = input("checkbox");
    sensitive.checked = !!site.sensitive;
    const extra = el("details", undefined, "source-extra");
    extra.append(el("summary", "More details"), formField("Type", kind), formField("Notes", summary),
      formField("Access", access), formField("Sensitive location; keep private", sensitive));
    form.append(formField("Name", name), coordinates, pick, formField("Basis for this radius", method), sources, extra);
    const save = el("button", site.id ? "Save changes" : "Save private area", "primary");
    save.type = "submit";
    const status = el("p", "", "source-form-status");
    status.setAttribute("role", "status");
    form.append(el("p", "Saved privately. A search radius is not a confirmed entrance.", "meta"), save, status);
    form.onsubmit = event => {
      event.preventDefault();
      if (!form.reportValidity() || !stillCurrent()) return;
      guard(async () => {
        save.disabled = true;
        status.textContent = "";
        try {
          const payload = {
            name: name.value.trim(), kind: kind.value, access: access.value,
            lat: latitude.valueAsNumber, lon: longitude.valueAsNumber, radius_m: radius.valueAsNumber,
            uncertainty_method: method.value.trim(), summary: summary.value.trim(), sensitive: sensitive.checked,
            sources: sourceFields.filter(fields => fields.title.value.trim() || fields.url.value.trim()).map(fields => ({
              ...fields.source, title: fields.title.value.trim(), url: fields.url.value.trim(), locator: fields.locator.value.trim(),
            })),
          };
          if (site.id) payload.version = site.version;
          const reply = await api(site.id ? path(site.id) : ROOT, site.id ? "PUT" : "POST", payload);
          if (!stillCurrent()) return;
          await load();
          if (!stillCurrent()) return;
          if (site.id) await show(site.id, {fit: false});
          else location.hash = "/source/" + encodeURIComponent(reply.site.id);
          message(site.id ? "Area updated." : "Private search area saved.");
        } catch (failure) {
          if (stillCurrent()) {
            status.textContent = failure.message;
            if (failure.status === 409 && site.id) {
              status.append(" ", btn("Reload area", () => show(site.id, {fit: false, edit: true})));
            }
          }
        } finally {
          save.disabled = false;
        }
      });
    };
    return form;
  }

  function areaEditor(site, stillCurrent, expanded = false) {
    if (!site.owner) return el("span");
    const details = el("details", undefined, "source-extra source-area-editor");
    details.open = expanded;
    details.append(el("summary", "Edit area"));
    if (site.status !== "private") {
      details.append(el("p", "Make this area private before editing. Public observations will also be withdrawn; contributors keep their private records.", "meta"),
        action("Make private and edit", async () => {
          await api(path(site.id) + "/withdraw", "POST", {});
          if (!stillCurrent()) return;
          await load();
          if (stillCurrent()) await show(site.id, {fit: false, edit: true});
        }));
    } else details.append(areaForm(site, stillCurrent));
    return details;
  }

  function showCreate() {
    hide();
    const target = $("detail");
    const current = T.user();
    const prefill = pendingDraft?.owner === current?.id ? pendingDraft.value : {};
    pendingDraft = null;
    if (!current) {
      target.replaceChildren(el("h2", "New search area"), btn("Sign in", () => T.requireUser({run: () => beginCreate()})));
      return;
    }
    const stillCurrent = T.viewContext();
    const top = el("div", undefined, "row");
    top.append(el("h2", "New search area"), btn("Cancel", () => { location.hash = T.backHash(); }));
    target.replaceChildren(top, areaForm(prefill || {}, stillCurrent));
    document.title = "New search area — Terra";
  }

  function fileList(files) {
    const list = el("ul", undefined, "source-files");
    for (const file of files || []) {
      const item = el("li");
      const anchor = el("a", file.name);
      anchor.href = "/api/evidence-files/" + encodeURIComponent(file.id);
      item.append(anchor);
      list.append(item);
    }
    return list;
  }

  async function attachFiles(url, files) {
    const failures = [];
    for (const file of files) {
      try {
        await api(url + "/files", "POST", file, {"X-File-Name": encodeURIComponent(file.name)});
      } catch (failure) {
        failures.push(file.name + ": " + failure.message);
      }
    }
    return failures;
  }

  function validateFiles(files) {
    if (files.length > 12) throw Error("Choose up to twelve files.");
    if (files.some(file => !file.size || file.size > FILE_LIMIT)) throw Error("Choose files between 1 byte and 20 MB.");
  }

  function attachmentForm(site, record, holder) {
    const details = el("details", undefined, "source-extra");
    details.append(el("summary", "Attach files"));
    const files = input("file", undefined, {multiple: true, accept: FILE_ACCEPT});
    details.append(formField("Photos or documents", files));
    details.append(action("Upload", async () => {
      const selected = [...files.files];
      validateFiles(selected);
      if (!selected.length) throw Error("Select a file.");
      const failures = await attachFiles(path(site.id, record.id), selected);
      await refreshArea(site.id);
      message(failures.length ? failures.join(" ") : "Files saved privately.");
    }));
    holder.append(details);
  }

  function observationCard(site, record) {
    const card = el("article", undefined, "card source-observation");
    card.append(el("h3", OUTCOME[record.kind] || "Observation"));
    card.append(el("p", [
      record.owner ? "Yours" : "Community report",
      STATE[record.status],
      record.approximate ? "Approximate location" : "Private location",
      record.radius_m > 0 ? radiusLabel(record.radius_m) + " radius" : "",
    ].filter(Boolean).join(" · "), "meta"));
    if (record.trip_notes) card.append(el("p", record.trip_notes, "source-note"));
    if (record.orientation !== "unknown") card.append(el("p", "Reported layout " + record.orientation, "meta"));
    if (record.rope_notes) card.append(el("p", "Reported rope information " + record.rope_notes, "source-note"));
    if (record.files?.length) card.append(fileList(record.files));
    if (record.owner && record.status === "private") attachmentForm(site, record, card);
    card.append(reviewControls(record, path(site.id, record.id), site));
    return card;
  }

  function contributionForm(site, stillCurrent) {
    const details = el("details", undefined, "source-extra source-contribution");
    details.append(el("summary", "Add a location, note or files"));
    if (!T.user()) {
      details.append(btn("Sign in", () => T.requireUser({keepView: true, run: () => show(site.id, {fit: false})})));
      return details;
    }
    if (site.status !== "public" && !site.owner) return details;
    const form = el("form", undefined, "source-form");
    const latitude = input("number", undefined, {required: true, min: -90, max: 90, step: "any"});
    const longitude = input("number", undefined, {required: true, min: -180, max: 180, step: "any"});
    const radius = input("number", undefined, {required: true, min: 1, max: 50000, step: "any"});
    const row = el("div", undefined, "source-coordinate-fields");
    row.append(formField("Latitude", latitude), formField("Longitude", longitude), formField("Accuracy radius (m)", radius));
    const pick = btn("Pick on map", () => {
      if (pickHandler) {
        map.off("click", pickHandler);
        pickHandler = null;
        map.getContainer().classList.remove("source-picking");
        pick.textContent = "Pick on map";
        status.textContent = "Location selection cancelled.";
        return;
      }
      map.getContainer().classList.add("source-picking");
      pick.textContent = "Cancel selection";
      status.textContent = "Choose the observation location on the map.";
      pickHandler = event => {
        latitude.value = event.latlng.lat.toFixed(6);
        longitude.value = event.latlng.wrap().lng.toFixed(6);
        map.off("click", pickHandler);
        pickHandler = null;
        map.getContainer().classList.remove("source-picking");
        pick.textContent = "Pick on map";
        status.textContent = "Location selected. Enter its accuracy radius.";
      };
      map.on("click", pickHandler);
    });
    const note = el("textarea");
    note.rows = 3;
    note.maxLength = 3000;
    const outcome = select(OUTCOME, "unverified");
    outcome.addEventListener("change", () => { radius.min = outcome.value === "unverified" ? "1" : "0"; });
    const files = input("file", undefined, {multiple: true, accept: FILE_ACCEPT});
    const extra = el("details", undefined, "source-extra");
    extra.append(el("summary", "Trip details"));
    const orientation = select({unknown: "Unknown", horizontal: "Horizontal", vertical: "Vertical", mixed: "Mixed"}, "unknown");
    const ropes = el("textarea");
    ropes.rows = 2;
    ropes.maxLength = 1000;
    extra.append(formField("Reported layout", orientation), formField("Reported rope sections and lengths", ropes));
    form.append(row, pick, formField("Field status", outcome), formField("Observation or trip notes", note), extra,
      formField("Photos or documents", files), el("p", "Saved privately. Sharing is a separate review.", "meta"));
    const save = el("button", "Save private observation", "primary");
    save.type = "submit";
    const status = el("p", "", "source-form-status");
    status.setAttribute("role", "status");
    form.append(save, status);
    form.onsubmit = event => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      guard(async () => {
        save.disabled = true;
        try {
          const selected = [...files.files];
          validateFiles(selected);
          const result = await api(path(site.id) + "/observations", "POST", {
            lat: latitude.valueAsNumber, lon: longitude.valueAsNumber, radius_m: radius.valueAsNumber,
            kind: outcome.value, trip_notes: note.value.trim(), orientation: orientation.value, rope_notes: ropes.value.trim(),
          });
          const failures = await attachFiles(path(site.id, result.observation.id), selected);
          if (stillCurrent()) await refreshArea(site.id);
          message(failures.length ? "Observation saved. " + failures.join(" ") : "Private observation saved.");
        } catch (failure) {
          if (stillCurrent()) status.textContent = failure.message;
        } finally {
          save.disabled = false;
        }
      });
    };
    details.append(form);
    return details;
  }

  async function show(rawId, options = {}) {
    hide();
    const ticket = selectionId;
    const stillCurrent = T.viewContext();
    const target = $("detail");
    let id;
    try {
      id = decodeURIComponent(rawId || "");
    } catch {
      id = "";
    }
    target.replaceChildren(el("p", "Loading source…", "muted"));
    let data;
    try {
      data = await api(path(id));
    } catch (failure) {
      if (ticket !== selectionId || !stillCurrent()) return;
      target.replaceChildren(el("h2", failure.status === 404 ? "Source area unavailable" : "Could not load source area"),
        el("p", failure.status === 404 ? "It may be private or have been removed." : failure.message, "muted"),
        btn("Back to map", () => { location.hash = "/"; }));
      return;
    }
    if (ticket !== selectionId || !stillCurrent()) return;
    opened = data;
    const site = data.site;
    document.title = site.name + " — Terra";
    selectedLayer.addTo(map);
    const circle = drawArea(site, selectedLayer, true);
    if (circle && options.fit !== false) map.fitBounds(circle.getBounds(), {padding: [40, 40], maxZoom: 16});
    for (const observation of data.observations) {
      if (!Number.isFinite(observation.lat) || Math.abs(observation.lat) > 85 ||
          !Number.isFinite(observation.lon)) continue;
      const marker = L.circleMarker([observation.lat, observation.lon], {
        ...T.mapPoint,
      }).addTo(selectedLayer);
      marker.bindTooltip(el("span", OUTCOME[observation.kind] + (observation.owner ? " · yours" : "")));
      if (observation.approximate && observation.radius_m > 0) {
        L.circle([observation.lat, observation.lon], {
          radius: observation.radius_m, color: T.mapPoint.fillColor, weight: 1, dashArray: "4 4", fillOpacity: .03,
        }).addTo(selectedLayer);
      }
    }
    const top = el("div", undefined, "row");
    top.append(el("h2", site.name), btn("Back", () => { location.hash = T.backHash(); }));
    target.replaceChildren(top, el("p", [site.kind, STATE[site.status], site.access && site.access !== "Unknown" ? ACCESS[site.access] : "Access unknown",
      radiusLabel(site.radius_m) + " search radius"].join(" · "), "muted"));
    if (site.summary) target.append(el("p", site.summary, "source-note"));
    if (T.sites) {
      // Refilled as the catalog viewport and places arrive after a deep link.
      const box = el("div");
      const self = {layer: "area", id: site.id, name: site.name, lat: site.lat, lng: site.lon, type: site.kind, radius_m: site.radius_m};
      const fill = () => {
        const others = T.sites.related(self);
        box.replaceChildren(...(others.length ? [T.sites.links(others, "Other records at this site: ")] : []));
      };
      fill();
      const stop = T.sites.watch(() => (ticket === selectionId && stillCurrent() ? fill() : stop()));
      target.append(box);
    }
    const evidence = el("details", undefined, "source-extra");
    evidence.append(el("summary", "Sources and location estimate"));
    evidence.append(el("p", site.uncertainty_method, "source-note"));
    for (const [index, source] of site.sources.entries()) {
      const card = el("article", undefined, "source-citation");
      card.append(link(source.title, source.url));
      card.append(el("p", [SOURCE_TYPES[source.kind] || "Source", source.locator].filter(Boolean).join(" · "), "meta"));
      if (source.excerpt) {
        card.append(el("p", source.excerpt, "source-note"));
        const snapshot = el("a", "Download saved source note");
        snapshot.href = "/api" + path(site.id) + "/sources/" + index + "/snapshot";
        card.append(snapshot);
      }
      evidence.append(card);
    }
    target.append(evidence);
    if (T.hostedWorkspace) target.append(T.privateFilesButton());
    else target.append(areaEditor(site, stillCurrent, options.edit), reviewControls(site, path(site.id), site));
    if (data.observations.length) {
      target.append(el("h3", "Observations"));
      for (const observation of data.observations) target.append(observationCard(site, observation));
    }
    if (!T.hostedWorkspace) target.append(contributionForm(site, stillCurrent));
    sync();
  }

  for (const id of ["search", "type", "access"]) {
    $(id).addEventListener(id === "search" ? "input" : "change", sync);
  }
  map.on("moveend", sync);
  T.sites?.onClaims(renderList);
  window.TerraSources = {
    load, sync, renderList, show, hide, beginCreate, showCreate,
    bounds() {
      const bounds = L.latLngBounds([]);
      if (!SHOW_ON.includes(T.view())) return bounds;
      for (const area of currentFilters()) {
        if (!Number.isFinite(area.lat) || Math.abs(area.lat) > 85 || !Number.isFinite(area.lon)) continue;
        // Leaflet Circle.getBounds needs an attached map. Compute a conservative
        // geographic envelope directly so Fit map also works for offscreen areas.
        const dy = area.radius_m / 110000;
        const edgeLatitude = Math.min(89, Math.abs(area.lat) + dy);
        const dx = area.radius_m / (110000 * Math.cos(edgeLatitude * Math.PI / 180));
        bounds.extend([area.lat - dy, area.lon - dx]);
        bounds.extend([area.lat + dy, area.lon + dx]);
      }
      return bounds;
    },
  };
  guard(load);
})();
