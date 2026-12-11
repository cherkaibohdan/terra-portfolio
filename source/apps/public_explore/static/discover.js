"use strict";
// Discover: scan an area of public LiDAR for closed depressions and review
// the ranked leads. Every string from the server goes through textContent.
(() => {
  const T = window.TerraApp;
  if (!T) return;
  const { map, api, el, btn, guard, message } = T;
  const MAX_SIDE_M = 4000,
    MAX_AREA_M2 = 9e6,
    POLL_MS = 3000,
    OUTLINE_ZOOM = 16;
  const DISCLAIMER =
    "Model score ranks dips that look like mapped sinkholes. It is not the chance a cave is there. Most dips are ponds, ditches or data artifacts.";
  const STATUS = {
    new: "New",
    keep: "Kept",
    reject: "Rejected",
    cave: "Cave found",
    no_cave: "No cave",
  };
  const ACTIONS = [
    ["keep", "Keep", "1"],
    ["reject", "Reject", "2"],
    ["cave", "Cave found", "3"],
    ["no_cave", "No cave", "4"],
  ];
  const FILTERS = [["all", "All leads"], ...Object.entries(STATUS)];
  const leadLayer = L.layerGroup(),
    outlineLayer = L.layerGroup(),
    previewLayer = L.layerGroup();
  const st = {
    shown: false,
    status: null,
    searches: [],
    search: null,
    leads: [],
    index: 0,
    filter: "all",
    overlay: null,
    hill: true,
    opacity: 0.7,
    pollTimer: null,
    tickTimer: null,
    pollStart: 0,
    rect: null,
    drawing: null,
    prevBase: null,
    markers: new Map(),
    placeLinks: new Map(),
  };

  /* ---------- helpers ---------- */
  const num = (v, digits = 1, unit = "") =>
    v === null || v === undefined || !Number.isFinite(Number(v))
      ? "–"
      : Number(v).toLocaleString("en-US", {
          minimumFractionDigits: digits,
          maximumFractionDigits: digits,
        }) + unit;
  // Model score is 0-100 sinkhole-likeness from the shipped model.
  const scoreOf = (l) =>
    l.model_score !== null && l.model_score !== undefined && Number.isFinite(Number(l.model_score))
      ? Number(l.model_score)
      : null;
  function scoreScale() {
    return 100;
  }
  function scoreBin(l, scale) {
    const s = scoreOf(l);
    if (s === null) return 1;
    const f = s / scale;
    return f >= 0.75 ? 4 : f >= 0.5 ? 3 : f >= 0.25 ? 2 : 1;
  }
  function bar(l, scale) {
    const b = el("div", undefined, "scorebar"),
      i = el("i"),
      s = scoreOf(l);
    i.style.width = s === null ? "0" : Math.max(0, Math.min(100, (s / scale) * 100)) + "%";
    b.append(i);
    return b;
  }
  function measure(bounds) {
    const w = bounds.getWest(),
      e = bounds.getEast(),
      s = bounds.getSouth(),
      n = bounds.getNorth(),
      mid = ((s + n) / 2) * (Math.PI / 180),
      width = (e - w) * 111320 * Math.cos(mid),
      height = (n - s) * 110574,
      area = width * height,
      factor = Math.max(width / MAX_SIDE_M, height / MAX_SIDE_M, Math.sqrt(area / MAX_AREA_M2));
    return {
      width,
      height,
      area,
      over: width > MAX_SIDE_M || height > MAX_SIDE_M || area > MAX_AREA_M2,
      zoomIn: factor > 1 ? Math.ceil(Math.log2(factor)) : 0,
    };
  }
  function parseTime(v) {
    if (typeof v === "number") return v < 1e12 ? v * 1000 : v;
    const t = Date.parse(v);
    return Number.isFinite(t) ? t : null;
  }
  function when(v) {
    const t = parseTime(v);
    if (t === null) return "";
    const d = new Date(t);
    return d.toISOString().slice(0, 16).replace("T", " ") + " UTC";
  }
  function clock(ms) {
    const s = Math.max(0, Math.floor(ms / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  function statusKey(s) {
    return Object.hasOwn(STATUS, s) ? s : "new";
  }
  function visible() {
    return st.leads.filter((l) => st.filter === "all" || statusKey(l.status) === st.filter);
  }
  function current() {
    return st.leads[st.index] || null;
  }
  function dl(pairs, cls) {
    const d = el("dl", undefined, cls);
    for (const [k, v, vc] of pairs) {
      const wrap = cls === "stats" ? el("div") : d;
      wrap.append(el("dt", k), el("dd", v, vc));
      if (wrap !== d) d.append(wrap);
    }
    return d;
  }

  /* ---------- map layers ---------- */
  function clearResultLayers() {
    leadLayer.clearLayers();
    outlineLayer.clearLayers();
    st.markers.clear();
    if (st.overlay) {
      map.removeLayer(st.overlay);
      st.overlay = null;
    }
  }
  function gridBounds(search) {
    const b = search.grid_bounds || search.bbox;
    if (!Array.isArray(b) || b.length !== 4) return null;
    return L.latLngBounds([b[1], b[0]], [b[3], b[2]]);
  }
  function pinIcon(l, rank, scale) {
    const on = l === current() ? " on" : "";
    return L.divIcon({
      className: "",
      html: `<div class="lead-pin s${scoreBin(l, scale)} ${statusKey(l.status)}${on}">${rank}</div>`,
      iconSize: [22, 22],
    });
  }
  function drawResults() {
    clearResultLayers();
    const s = st.search;
    if (!s || s.status !== "done") return;
    const bounds = gridBounds(s);
    if (bounds) {
      st.overlay = L.imageOverlay(
        `/api/leads/searches/${encodeURIComponent(s.id)}/hillshade.png`,
        bounds,
        { opacity: st.opacity, interactive: false },
      );
      if (st.hill) st.overlay.addTo(map);
    }
    const scale = scoreScale();
    st.leads.forEach((l, i) => {
      const m = L.marker([l.lat, l.lon], {
        icon: pinIcon(l, i + 1, scale),
        title: `Lead ${i + 1}`,
        zIndexOffset: 1000 - i,
        bubblingMouseEvents: false,
      })
        .on("click", () => selectLead(i, false))
        .addTo(leadLayer);
      st.markers.set(l.id, m);
      if (Array.isArray(l.outline) && l.outline.length > 2)
        L.polygon(
          l.outline.map(([lon, lat]) => [lat, lon]),
          { color: "#1f9e7c", weight: 2, fill: false, interactive: false },
        ).addTo(outlineLayer);
    });
    syncOutlines();
  }
  function refreshPins() {
    const scale = scoreScale();
    st.leads.forEach((l, i) => st.markers.get(l.id)?.setIcon(pinIcon(l, i + 1, scale)));
  }
  function syncOutlines() {
    if (st.shown && map.getZoom() >= OUTLINE_ZOOM) outlineLayer.addTo(map);
    else map.removeLayer(outlineLayer);
  }
  function drawPreview(bounds, over) {
    previewLayer.clearLayers();
    if (!bounds) return;
    L.rectangle(bounds, {
      color: over ? "#ec7063" : "#5cc4a6",
      weight: 1.5,
      dashArray: "6 4",
      fillOpacity: 0.06,
      interactive: false,
    }).addTo(previewLayer);
  }

  /* ---------- rectangle drawing ---------- */
  function startDrawing() {
    stopDrawing();
    st.rect = null;
    previewLayer.clearLayers();
    st.drawing = { start: null, first: null, moved: false, origin: null };
    map.dragging.disable();
    map.getContainer().classList.add("draw-mode");
    map.on("mousedown", onDown).on("mousemove", onDrag).on("mouseup", onUp).on("click", onClick);
    render();
  }
  function stopDrawing() {
    if (!st.drawing) return;
    st.drawing = null;
    map.dragging.enable();
    map.getContainer().classList.remove("draw-mode");
    map.off("mousedown", onDown).off("mousemove", onDrag).off("mouseup", onUp).off("click", onClick);
  }
  function onDown(e) {
    if (e.originalEvent.button !== 0) return;
    st.drawing.start = e.latlng;
    st.drawing.origin = e.containerPoint;
    st.drawing.moved = false;
  }
  function onDrag(e) {
    const d = st.drawing,
      anchor = d.start || d.first;
    if (!anchor) return;
    if (d.start && e.containerPoint.distanceTo(d.origin) > 6) d.moved = true;
    const b = L.latLngBounds(anchor, e.latlng);
    drawPreview(b, measure(b).over);
    updateReadout(b, "draw");
  }
  function onUp(e) {
    const d = st.drawing;
    if (d.start && d.moved) {
      finishDrawing(L.latLngBounds(d.start, e.latlng));
      return;
    }
    d.start = null;
  }
  function onClick(e) {
    const d = st.drawing;
    if (!d) return;
    if (!d.first) {
      d.first = e.latlng;
      const hint = document.getElementById("disc-draw-hint");
      if (hint) hint.textContent = "Click the opposite corner.";
      return;
    }
    finishDrawing(L.latLngBounds(d.first, e.latlng));
  }
  function finishDrawing(bounds) {
    stopDrawing();
    st.rect = bounds;
    drawPreview(bounds, measure(bounds).over);
    render();
  }

  /* ---------- server ---------- */
  async function loadSearches() {
    st.searches = (await api("/leads/searches")).searches || [];
  }
  // The server returns leads already ranked (model score, then rule score).
  function rankLeads(leads) {
    return [...leads];
  }
  async function openSearch(id, fit = true) {
    const data = await api("/leads/searches/" + encodeURIComponent(id));
    if (!st.shown) return;
    st.search = data.search;
    st.leads = rankLeads(data.leads || []);
    st.index = 0;
    st.filter = "all";
    st.rect = null;
    previewLayer.clearLayers();
    history.replaceState(null, "", "#/discover/" + encodeURIComponent(st.search.id));
    if (st.search.status === "running") startPoll();
    else {
      stopPoll();
      drawResults();
      const b = gridBounds(st.search);
      if (fit && b) map.fitBounds(b, { padding: [20, 20] });
    }
    render();
  }
  function startPoll() {
    stopPoll();
    st.pollStart = parseTime(st.search.created) ?? Date.now();
    st.tickTimer = setInterval(() => {
      const e = document.getElementById("disc-elapsed");
      if (e) e.textContent = clock(Date.now() - st.pollStart);
    }, 1000);
    const poll = async () => {
      if (!st.shown || !st.search || st.search.status !== "running") return;
      try {
        const data = await api("/leads/searches/" + encodeURIComponent(st.search.id));
        if (!st.shown) return;
        if (data.search.status !== "running") {
          stopPoll();
          st.search = data.search;
          st.leads = rankLeads(data.leads || []);
          st.index = 0;
          await loadSearches().catch(() => {});
          drawResults();
          const b = gridBounds(st.search);
          if (b) map.fitBounds(b, { padding: [20, 20] });
          render();
          message(
            st.search.status === "done"
              ? `Scan finished: ${st.leads.length} leads.`
              : "Scan failed. See the error in the panel.",
          );
          return;
        }
      } catch (e) {
        message(e.message || "Could not check the scan");
      }
      st.pollTimer = setTimeout(poll, POLL_MS);
    };
    st.pollTimer = setTimeout(poll, POLL_MS);
  }
  function stopPoll() {
    clearTimeout(st.pollTimer);
    clearInterval(st.tickTimer);
    st.pollTimer = st.tickTimer = null;
  }
  async function startScan(bounds, name) {
    const m = measure(bounds);
    if (m.over) throw Error("Area is over the scan limit. Zoom in or draw a smaller area.");
    const payload = {
      west: bounds.getWest(),
      south: bounds.getSouth(),
      east: bounds.getEast(),
      north: bounds.getNorth(),
    };
    if (name) payload.name = name;
    const r = await api("/leads/searches", "POST", payload);
    clearResultLayers();
    st.search = {
      id: r.id,
      status: "running",
      name: name || "",
      bbox: [payload.west, payload.south, payload.east, payload.north],
      created: Date.now(),
    };
    st.leads = [];
    st.rect = bounds;
    drawPreview(bounds, false);
    history.replaceState(null, "", "#/discover/" + encodeURIComponent(r.id));
    await loadSearches().catch(() => {});
    const listed = st.searches.find((s) => s.id === r.id);
    if (listed?.created) st.search.created = listed.created;
    startPoll();
    render();
  }
  async function setStatus(lead, status) {
    const next = statusKey(lead.status) === status ? "new" : status;
    const r = await api("/leads/" + encodeURIComponent(lead.id), "PUT", {
      status: next,
      note: lead.note || "",
    });
    Object.assign(lead, r && r.id ? r : { status: next });
    if (next !== "new") {
      const list = visible(),
        pos = list.indexOf(lead),
        after = list.slice(pos + 1).find((l) => statusKey(l.status) === "new") || list[pos + 1];
      if (after) st.index = st.leads.indexOf(after);
    }
    refreshPins();
    render();
    focusMapOnCurrent(false);
  }

  /* ---------- selection & keys ---------- */
  function selectLead(i, pan = true) {
    if (!st.leads[i]) return;
    st.index = i;
    refreshPins();
    render();
    if (pan) focusMapOnCurrent(true);
    document
      .querySelector(`#discover .lead-row[aria-current="true"]`)
      ?.scrollIntoView({ block: "nearest" });
  }
  function focusMapOnCurrent(zoom) {
    const l = current();
    if (!l) return;
    if (zoom) map.setView([l.lat, l.lon], Math.max(map.getZoom(), 17));
    else if (!map.getBounds().pad(-0.1).contains([l.lat, l.lon])) map.panTo([l.lat, l.lon]);
  }
  function step(d) {
    const list = visible();
    if (!list.length) return;
    const pos = list.indexOf(current());
    const next = list[Math.max(0, Math.min(list.length - 1, pos < 0 ? 0 : pos + d))];
    selectLead(st.leads.indexOf(next));
  }
  document.addEventListener("keydown", (e) => {
    if (!st.shown || e.metaKey || e.ctrlKey || e.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    const a = document.activeElement || document.body,
      typing =
        a.tagName === "TEXTAREA" ||
        a.tagName === "SELECT" ||
        a.isContentEditable ||
        (a.tagName === "INPUT" && !["checkbox", "radio", "range", "button"].includes(a.type));
    if (e.key === "Escape" && st.drawing) {
      stopDrawing();
      previewLayer.clearLayers();
      render();
      return;
    }
    if (typing || !st.leads.length) return;
    const k = e.key.toLowerCase();
    const lead = current();
    if (k === "j") step(1);
    else if (k === "k") step(-1);
    else if (lead && ["1", "2", "3", "4"].includes(k))
      guard(() => setStatus(lead, ACTIONS[Number(k) - 1][0]));
    else return;
    e.preventDefault();
  });
  map.on("zoomend", syncOutlines);
  map.on("moveend", () => {
    if (st.shown && !st.rect && !st.drawing && !(st.search && st.search.status === "running"))
      updateReadout(map.getBounds(), "view");
  });

  /* ---------- rendering ---------- */
  function root() {
    return document.getElementById("discover");
  }
  function render() {
    const target = root();
    if (!target || !st.shown) return;
    target.replaceChildren();
    target.append(
      el("h2", "Discover"),
      el(
        "p",
        "Scan public LiDAR elevation for closed depressions: dips in the ground that can mark sinkholes or cave entrances.",
        "muted",
      ),
      el("p", DISCLAIMER, "disclaimer"),
    );
    if (!T.user()) {
      target.append(
        el("p", "Sign in to scan an area. Scans and reviews stay private to your account."),
        btn("Sign in", T.openAuth, "primary"),
      );
      return;
    }
    if (!st.status) {
      target.append(el("p", "Checking the lead finder…", "meta"));
      return;
    }
    if (st.status.raw_evidence) {
      const evidence = el("a", "Review raw-return evidence", "button");
      evidence.href = "/raw-evidence.html";
      target.append(evidence);
    }
    if (!st.status.available) {
      target.append(
        el("p", st.status.reason || "The lead finder is not available on this server.", "callout"),
      );
      return;
    }
    const s = st.search;
    if (s && s.status === "running") renderRunning(target, s);
    else if (s) renderResults(target, s);
    else renderScanBox(target);
    renderHistory(target);
  }
  function renderScanBox(target) {
    const box = el("div", undefined, "scan-box");
    const name = el("input");
    name.id = "disc-name";
    name.maxLength = 80;
    name.placeholder = "Optional, e.g. North ridge";
    const nameLabel = el("label", "Scan name");
    nameLabel.className = "field";
    nameLabel.append(name);
    const readout = el("div");
    readout.id = "disc-readout";
    box.append(nameLabel, readout);
    const actions = el("div", undefined, "actions");
    if (st.drawing) {
      const hint = el("p", "Drag a rectangle on the map, or click two corners.", "meta");
      hint.id = "disc-draw-hint";
      box.append(hint);
      actions.append(
        btn("Cancel drawing", () => {
          stopDrawing();
          previewLayer.clearLayers();
          render();
        }),
      );
    } else if (st.rect) {
      const go = btn("Scan this area", () => startScan(st.rect, name.value.trim()), "primary");
      go.disabled = measure(st.rect).over;
      actions.append(
        go,
        btn("Redraw", startDrawing),
        btn("Use map view", () => {
          st.rect = null;
          previewLayer.clearLayers();
          render();
        }),
      );
    } else {
      const go = btn("Scan this view", () => startScan(map.getBounds(), name.value.trim()), "primary");
      go.id = "disc-scan-view";
      actions.append(go, btn("Draw area", startDrawing));
    }
    if (!st.drawing && st.status.raw_evidence) {
      actions.append(btn("Download raw scan area", () => {
        const bounds = st.rect || map.getBounds();
        const area = {west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth()};
        const size = measure(bounds);
        if (size.width <= 0 || size.height <= 0 || Math.max(size.width, size.height) > 1500 ||
            area.west < -180 || area.east > 180 || area.north > 90 || area.south < -90) {
          throw Error("Draw an area up to 1.5 km across and within the supported longitude range.");
        }
        const link = el("a");
        const url = URL.createObjectURL(new Blob([JSON.stringify(area, null, 2)], {type: "application/json"}));
        link.href = url;
        link.download = "terra-raw-scan-area.json";
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 2000);
      }));
    }
    box.append(actions);
    target.append(box);
    updateReadout(st.rect || map.getBounds(), st.rect ? "area" : "view");
  }
  function updateReadout(bounds, source) {
    const target = document.getElementById("disc-readout");
    if (!target) return;
    const m = measure(bounds),
      sideOver = m.width > MAX_SIDE_M || m.height > MAX_SIDE_M,
      areaOver = m.area > MAX_AREA_M2;
    target.replaceChildren(
      dl(
        [
          ["Source", source === "view" ? "Current map view" : source === "draw" ? "Drawing" : "Drawn area"],
          ["Area", `${num(m.area / 1e6, 2)} km² / 9 max`, areaOver ? "over" : "ok"],
          [
            "Size",
            `${num(m.width / 1000, 2)} × ${num(m.height / 1000, 2)} km / 4 max`,
            sideOver ? "over" : "ok",
          ],
        ],
        "readout",
      ),
    );
    if (m.over)
      target.append(
        el(
          "p",
          source === "view"
            ? `Too large to scan. Zoom in ${m.zoomIn} more level${m.zoomIn > 1 ? "s" : ""}, or draw a smaller area.`
            : "Too large to scan. Draw a smaller area.",
          "danger muted",
        ),
      );
    const go = document.getElementById("disc-scan-view");
    if (go && source === "view") go.disabled = m.over;
  }
  function renderRunning(target, s) {
    const box = el("div", undefined, "scan-box"),
      line = el("p", undefined, "meta"),
      elapsed = el("span", clock(Date.now() - st.pollStart));
    elapsed.id = "disc-elapsed";
    line.append("Scanning · elapsed ", elapsed);
    box.append(
      el("h3", s.name || "Scan in progress"),
      line,
      el("div", undefined, "progress"),
      el(
        "p",
        "Downloading elevation tiles and looking for closed depressions. This page checks every 3 seconds; you can leave and come back.",
        "muted",
      ),
    );
    target.append(box);
  }
  function renderResults(target, s) {
    const head = el("div", undefined, "search-head");
    head.append(
      el("h2", s.name || "Scan " + s.id),
      el("span", s.status === "done" ? "Done" : s.status === "failed" ? "Failed" : String(s.status), "status " + (s.status === "done" ? "public" : "pending")),
    );
    target.append(head);
    target.append(
      el(
        "p",
        [
          s.status === "done" ? `${st.leads.length} leads` : "",
          s.cell_m ? `${num(s.cell_m, 1)} m cells` : "",
          when(s.created),
        ]
          .filter(Boolean)
          .join(" / "),
        "meta",
      ),
    );
    for (const n of s.notices || []) target.append(el("p", String(n), "callout"));
    if (s.status === "failed") {
      target.append(el("p", s.error || "The scan failed.", "callout"));
      target.append(actionsRow(s));
      return;
    }
    // Map tools
    const tools = el("div", undefined, "toolbar");
    const hill = el("input"),
      hillLabel = el("label");
    hill.type = "checkbox";
    hill.checked = st.hill;
    hill.onchange = () => {
      st.hill = hill.checked;
      if (st.overlay) st.hill ? st.overlay.addTo(map) : map.removeLayer(st.overlay);
    };
    hillLabel.append(hill, "Hillshade");
    const op = el("input");
    op.type = "range";
    op.min = "0.2";
    op.max = "1";
    op.step = "0.05";
    op.value = String(st.opacity);
    op.setAttribute("aria-label", "Hillshade opacity");
    op.oninput = () => {
      st.opacity = Number(op.value);
      st.overlay?.setOpacity(st.opacity);
    };
    const img = el("input"),
      imgLabel = el("label");
    img.type = "checkbox";
    img.checked = T.baseName() === "satellite";
    img.onchange = () => {
      if (img.checked) {
        st.prevBase = T.baseName();
        T.setBase("satellite");
      } else T.setBase(st.prevBase && st.prevBase !== "satellite" ? st.prevBase : "street");
    };
    imgLabel.append(img, "Imagery");
    const filter = el("select");
    filter.setAttribute("aria-label", "Show leads");
    for (const [v, label] of FILTERS) {
      const count = v === "all" ? st.leads.length : st.leads.filter((l) => statusKey(l.status) === v).length;
      const o = el("option", `${label} (${count})`);
      o.value = v;
      filter.append(o);
    }
    filter.value = st.filter;
    filter.onchange = () => {
      st.filter = filter.value;
      const list = visible();
      if (list.length && !list.includes(current())) st.index = st.leads.indexOf(list[0]);
      refreshPins();
      render();
    };
    tools.append(hillLabel, op, imgLabel, filter);
    target.append(tools);
    const legend = el("div", undefined, "legend");
    legend.append("Model score 0");
    for (const b of [1, 2, 3, 4]) legend.append(el("span", undefined, "lead-pin s" + b));
    legend.append("100");
    target.append(legend, el("p", `Pins are numbered by rank. Dip outlines show from zoom ${OUTLINE_ZOOM}.`, "meta"));

    if (!st.leads.length) {
      target.append(el("p", "No closed depressions passed the filters in this area. Try a nearby area with karst geology.", "muted"));
    } else {
      renderFocus(target);
      renderList(target);
    }
    target.append(actionsRow(s));
  }
  function renderFocus(target) {
    const l = current();
    if (!l) return;
    const scale = scoreScale(),
      rank = st.index + 1,
      card = el("article", undefined, "focus-card"),
      top = el("div", undefined, "top"),
      info = el("div");
    info.append(
      el("span", STATUS[statusKey(l.status)], "status " + (["keep", "cave"].includes(l.status) ? "public" : l.status === "new" ? "" : "private")),
      el("div", `Model score ${scoreOf(l) === null ? "–" : num(scoreOf(l), 0) + " / 100"}`, "meta"),
      bar(l, scale),
      el("div", `Rule score ${num(l.algo_score, 1)}`, "meta"),
      el("div", `${num(l.lat, 5)}, ${num(l.lon, 5)}`, "meta coord"),
    );
    top.append(el("div", "#" + rank, "rank"), info);
    card.append(top);
    const water = [l.water_mapped ? "Mapped water" : "", l.likely_water ? "Looks wet" : ""].filter(Boolean).join(", ") || "None flagged";
    card.append(
      dl(
        [
          ["Depth", num(l.depth_m, 1, " m")],
          ["Area", num(l.area_m2, 0, " m²")],
          ["Width", num(l.width_m, 1, " m")],
          ["Compact", num(l.compactness, 2)],
          ["Road", num(l.road_m, 0, " m")],
          ["Water", water],
        ],
        "stats",
      ),
    );
    const chips = el("div", undefined, "chips");
    for (const r of l.why?.for || []) chips.append(el("span", String(r), "chip for"));
    for (const r of l.why?.against || []) chips.append(el("span", String(r), "chip against"));
    if (chips.childElementCount) card.append(chips);
    const review = el("div", undefined, "review-buttons");
    for (const [key, label, k] of ACTIONS) {
      const b = btn(label, () => setStatus(l, key), key === "reject" || key === "no_cave" ? "rej" : "");
      b.append(el("kbd", k));
      b.setAttribute("aria-pressed", String(statusKey(l.status) === key));
      review.append(b);
    }
    card.append(review);
    const note = el("textarea");
    note.rows = 2;
    note.maxLength = 1000;
    note.value = l.note || "";
    note.placeholder = "Field note (private)";
    note.setAttribute("aria-label", "Lead note");
    const noteActions = el("div", undefined, "actions");
    noteActions.append(
      btn("Save note", async () => {
        const r = await api("/leads/" + encodeURIComponent(l.id), "PUT", {
          status: statusKey(l.status),
          note: note.value,
        });
        Object.assign(l, r && r.id ? r : { note: note.value });
        message("Note saved.");
      }),
      btn("Zoom to lead", () => focusMapOnCurrent(true)),
    );
    if (l.place_id) {
      const a = el("a", "Open private place", "button");
      a.href = "#/place/" + encodeURIComponent(l.place_id);
      noteActions.append(a);
    } else
      noteActions.append(
        btn("Make private place", async () => {
          const r = await api("/leads/" + encodeURIComponent(l.id) + "/place", "POST");
          l.place_id = r.place?.id || l.place_id;
          await T.refresh();
          render();
          message("Saved as a private place. Only you can see it.");
        }),
      );
    card.append(note, noteActions);
    const keys = el("div", undefined, "keys");
    for (const [k, label] of [["J", "next"], ["K", "previous"], ["1–4", "review"]]) {
      const s = el("span");
      s.append(el("kbd", k), " " + label);
      keys.append(s);
    }
    card.append(keys);
    target.append(card);
  }
  function renderList(target) {
    const list = el("ol", undefined, "lead-list"),
      scale = scoreScale(),
      shown = visible();
    for (const l of shown) {
      const i = st.leads.indexOf(l),
        li = el("li"),
        row = el("button", undefined, "lead-row" + (statusKey(l.status) !== "new" ? " done" : "")),
        mid = el("div");
      row.type = "button";
      row.setAttribute("aria-current", String(i === st.index));
      row.onclick = () => selectLead(i);
      mid.append(
        el("span", `${num(l.depth_m, 1, " m")} deep · ${num(l.area_m2, 0, " m²")}`),
        bar(l, scale),
      );
      row.append(el("span", String(i + 1), "n"), mid, el("span", STATUS[statusKey(l.status)], "tag " + statusKey(l.status)));
      li.append(row);
      list.append(li);
    }
    if (!shown.length) target.append(el("p", "No leads with this review status.", "muted"));
    target.append(list);
  }
  function actionsRow(s) {
    const actions = el("div", undefined, "actions"),
      kept = st.leads.filter((l) => statusKey(l.status) === "keep").length;
    if (s.status === "done") {
      const gpx = el("a", `Export kept to GPX (${kept})`, "button");
      gpx.href = `/api/leads/searches/${encodeURIComponent(s.id)}/export.gpx?status=keep`;
      gpx.download = "";
      if (!kept) {
        gpx.removeAttribute("href");
        gpx.setAttribute("aria-disabled", "true");
        gpx.style.opacity = "0.45";
        gpx.title = "Keep at least one lead first";
      }
      actions.append(gpx);
    }
    actions.append(
      btn("New scan", () => {
        clearResultLayers();
        st.search = null;
        st.leads = [];
        st.rect = null;
        history.replaceState(null, "", "#/discover");
        render();
      }),
      T.deleteButton("Delete scan", async () => {
        await api("/leads/searches/" + encodeURIComponent(s.id), "DELETE");
        clearResultLayers();
        st.search = null;
        st.leads = [];
        history.replaceState(null, "", "#/discover");
        await loadSearches();
        render();
      }),
    );
    return actions;
  }
  function renderHistory(target) {
    target.append(el("h3", "Your scans"));
    if (!st.searches.length) {
      target.append(el("p", "No scans yet. Zoom to an area with known sinkholes and press Scan this view.", "muted"));
      return;
    }
    const list = el("ul", undefined, "history");
    for (const s of st.searches) {
      const li = el("li"),
        a = el("a", s.name || "Scan " + s.id);
      a.href = "#/discover/" + encodeURIComponent(s.id);
      a.onclick = (e) => {
        e.preventDefault();
        guard(() => openSearch(s.id));
      };
      if (st.search?.id === s.id) a.setAttribute("aria-current", "true");
      li.append(
        a,
        el(
          "span",
          s.status === "done" ? `${s.count ?? 0} leads` : s.status === "running" ? "Running" : "Failed",
          "meta",
        ),
      );
      list.append(li);
    }
    target.append(list);
  }

  /* ---------- lifecycle (called from app.js route) ---------- */
  window.TerraDiscover = {
    async show(id) {
      st.shown = true;
      map.getContainer().classList.add("discover-on");
      leadLayer.addTo(map);
      previewLayer.addTo(map);
      render();
      const stillCurrent = T.viewContext();
      if (!st.status && T.user()) {
        try {
          st.status = await api("/leads/status");
        } catch (e) {
          if (e.status === 401) return render();
          st.status = {
            available: false,
            reason: e.status === 404 ? "The lead finder is not available on this server yet." : e.message,
          };
        }
      }
      if (!stillCurrent() || !st.shown) return;
      if (T.user() && st.status?.available) {
        await loadSearches();
        if (!stillCurrent() || !st.shown) return;
        const wanted = id ? decodeURIComponent(id) : st.search?.id;
        if (wanted && st.searches.some((s) => String(s.id) === String(wanted)))
          await openSearch(wanted, Boolean(id) && String(st.search?.id) !== String(wanted));
        else if (id) message("That scan was not found.");
        if (st.search?.status === "done") drawResults();
      } else {
        st.search = null;
        st.leads = [];
      }
      if (st.rect) drawPreview(st.rect, measure(st.rect).over);
      render();
    },
    hide() {
      if (!st.shown) return;
      st.shown = false;
      stopPoll();
      stopDrawing();
      clearResultLayers();
      map.removeLayer(leadLayer);
      map.removeLayer(outlineLayer);
      map.removeLayer(previewLayer);
      map.getContainer().classList.remove("discover-on");
    },
  };
})();
