"use strict";
// Open-data catalog of underground places: a light canvas layer on the Map
// view, a detail panel, search matches and source credits. Catalog records
// are not reviewed by Terra; adopting one (Save / Add note) turns it into a
// normal public place so the existing save, notes and files flows apply.
// Every server string goes through textContent.
(() => {
  const T = window.TerraApp;
  if (!T) return;
  const { map, api, el, btn, guard, message } = T;
  const $ = (id) => document.getElementById(id);
  const LIST_MAX = 100,
    MOVE_DEBOUNCE = 250,
    SEARCH_DEBOUNCE = 300,
    ATTRIBUTION = "Catalog: © OpenStreetMap contributors, Wikidata, USGS, BRGM &amp; others",
    SHOWN_VIEWS = ["", "catalog", "place", "source"],
    PAD_ZOOM = 12,
    PAD_DEG = 0.01; // ~1 km, beyond the 600 m same-name link
  const renderer = L.canvas({ padding: 0.25, tolerance: 5 }),
    layer = L.layerGroup(),
    highlight = L.layerGroup().addTo(map);
  const st = {
    on: localStorage.getItem("terra.catalog") !== "off",
    result: null, // last viewport response
    error: "",
    loading: false,
    search: null, // { q, items } or null
    searchError: "",
    moveTimer: null,
    searchTimer: null,
    viewAbort: null,
    searchAbort: null,
    flyOnOpen: true,
    sources: null,
    attributed: false,
    claimed: [], // records the current list's cards present
  };
  const thumb = (file, width) =>
    "https://commons.wikimedia.org/wiki/Special:FilePath/" + encodeURIComponent(file) + "?width=" + width;
  function photo(file, width, alt, onFail) {
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.referrerPolicy = "no-referrer";
    img.alt = alt || "";
    img.src = thumb(file, width);
    img.onerror = () => (onFail ? onFail(img) : img.remove());
    return img;
  }
  // Keep viewport clusters on one canvas rather than creating a DOM node for each count.
  const Sym = L.CircleMarker.extend({
    _updatePath() {
      const r = this._renderer;
      if (!r._drawing || this._empty()) return;
      const ctx = r._ctx,
        p = this._point,
        s = this._radius,
        o = this.options;
      ctx.beginPath();
      ctx.arc(p.x, p.y, s, 0, 2 * Math.PI);
      r._fillStroke(ctx, this);
      if (o.label) {
        ctx.globalAlpha = 1;
        ctx.fillStyle = "#e6ebee";
        ctx.font = "600 11px system-ui, -apple-system, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(o.label, p.x, p.y + 0.5);
      }
    },
  });
  function short(n) {
    if (n < 1000) return String(n);
    if (n < 10000) return (Math.round(n / 100) / 10).toString().replace(/\.0$/, "") + "k";
    if (n < 1e6) return Math.round(n / 1000) + "k";
    return (Math.round(n / 1e5) / 10).toString().replace(/\.0$/, "") + "M";
  }
  const fmt = (n) => Number(n).toLocaleString("en-US");

  /* ---------- viewport loading ---------- */
  function visible() {
    return st.on && SHOWN_VIEWS.includes(T.view());
  }
  function typeFilter() {
    return $("type").value;
  }
  function accessOk(item) {
    const a = $("access").value;
    return !a || item.access === a;
  }
  function viewParams() {
    const b = map.getBounds(),
      clamp = (v, m) => Math.max(-m, Math.min(m, v));
    // Close in, fetch a margin around the view so a site whose records straddle
    // the edge keeps all of them (and the same circle) at every zoom.
    const pad = map.getZoom() >= PAD_ZOOM ? PAD_DEG : 0,
      padLng = pad / Math.max(0.2, Math.cos((b.getSouth() + b.getNorth()) * Math.PI / 360));
    let w = b.getWest() - padLng,
      e = b.getEast() + padLng;
    if (e - w >= 360) {
      w = -180;
      e = 180;
    }
    const params = new URLSearchParams({
      bbox: [clamp(w, 180), clamp(b.getSouth() - pad, 90), clamp(e, 180), clamp(b.getNorth() + pad, 90)]
        .map((v) => v.toFixed(5))
        .join(","),
      zoom: String(Math.round(map.getZoom())),
    });
    if (typeFilter()) params.set("types", typeFilter());
    if (T.overview.active()) params.set("overview", "1");
    if ($("access").value) params.set("access", $("access").value);
    return params;
  }
  async function getJSON(path, signal) {
    const response = await fetch("/api" + path, { credentials: "same-origin", signal });
    let data;
    try {
      data = await response.json();
    } catch {
      throw Error("Catalog unavailable");
    }
    if (!response.ok)
      throw Object.assign(Error(typeof data.detail === "string" ? data.detail : "Catalog unavailable"), {
        status: response.status,
      });
    return data;
  }
  function catalogPath() {
    if (!T.overview.active()) return "/catalog?" + viewParams();
    const filters = new URLSearchParams();
    if (typeFilter()) filters.set("types", typeFilter());
    if ($("access").value) filters.set("access", $("access").value);
    return "/catalog-overview?" + filters;
  }
  function scheduleLoad(delay = MOVE_DEBOUNCE) {
    if (T.overview.active() && st.result?.overviewOnly && st.resultView === catalogPath() && !st.error) {
      clearTimeout(st.moveTimer);
      st.viewAbort?.abort();
      draw();
      return;
    }
    st.viewAbort?.abort();
    if (visible() && T.overview.active()) T.overview.set("catalog", null);
    clearTimeout(st.moveTimer);
    st.moveTimer = setTimeout(load, delay);
  }
  async function load() {
    st.viewAbort?.abort();
    if (!visible()) return;
    const controller = new AbortController();
    st.viewAbort = controller;
    st.loading = true;
    try {
      const path = catalogPath();
      const data = await getJSON(path, controller.signal);
      if (controller.signal.aborted) return;
      if (data.points) {
        const clusters = data.points.map(([lat, lng, count]) => ({lat, lng, count}));
        st.result = {overviewOnly: true, clusters, total: clusters.reduce((sum, c) => sum + c.count, 0)};
      } else st.result = data;
      st.resultView = path;
      st.error = "";
    } catch (e) {
      if (e.name === "AbortError") return;
      st.error = e.message || "Catalog unavailable";
    } finally {
      if (st.viewAbort === controller) st.loading = false;
    }
    draw();
    renderList();
  }
  function curatedIds() {
    return new Set(T.places().map((p) => p.id));
  }
  function siteEntry(item) {
    return {
      layer: "catalog", id: item.id, name: item.name, lat: item.lat, lng: item.lng, type: item.type,
      access: item.access, label: [item.source.toUpperCase(), item.kind || item.type].filter(Boolean).join(" · "),
      url: httpUrl(item.source_url || ""), href: "#/catalog/" + encodeURIComponent(item.id), item,
    };
  }
  function symbol(item) {
    return new Sym([item.lat, item.lng], {
      renderer,
      ...T.mapPoint,
      bubblingMouseEvents: false,
    })
      .bindTooltip(() => el("span", [item.name, item.type].filter(Boolean).join(" · ")), { direction: "top", offset: [0, -4] })
      .on("click", () => {
        st.flyOnOpen = false;
        location.hash = "/catalog/" + encodeURIComponent(item.id);
      })
      .addTo(layer);
  }
  // Loaded records that pass the filters; inView keeps only those on screen.
  function eligible(items) {
    const adopted = curatedIds();
    return items.filter((item) => accessOk(item) && !(item.place_id && adopted.has(item.place_id)));
  }
  function inView(items) {
    const b = map.getBounds();
    return items.filter((item) => b.contains(L.latLng(item.lat, item.lng)));
  }
  function draw() {
    layer.clearLayers();
    const r = st.result;
    if (T.overview.active()) {
      let entries = null;
      if (!visible()) entries = [];
      else if (r?.overviewOnly && st.resultView === catalogPath()) {
        entries = r.clusters;
      }
      T.overview.set("catalog", entries);
      T.sites?.context("catalog", []);
      T.sites?.publish("catalog", []);
      return;
    }
    if (!visible() || !r || r.clusters) {
      T.sites?.context("catalog", []);
      T.sites?.publish("catalog", []);
    }
    if (!visible() || !r || r.overviewOnly) return;
    if (r.clusters) {
      // These server counts are grouped by type only.
      if ($("access").value && !r.accessFiltered) return;
      for (const c of r.clusters) {
        const radius = Math.min(26, 9 + 3.4 * Math.log10(c.count + 1));
        new Sym([c.lat, c.lng], {
          renderer,
          radius,
          ...T.mapCluster,
          label: short(c.count),
          bubblingMouseEvents: false,
        })
          .on("click", () => map.setView([c.lat, c.lng], Math.min(map.getZoom() + 2, 18)))
          .addTo(layer);
      }
      return;
    }
    const loaded = eligible(r.items),
      shown = inView(loaded);
    if (!T.sites) return shown.forEach(symbol);
    // Off-screen records in the margin still shape their site's circle.
    T.sites.context("catalog", loaded.map(siteEntry));
    T.sites.publish("catalog", shown.map((item) => ({ ...siteEntry(item), target: layer, draw: () => symbol(item) })));
  }
  function setShown() {
    const show = visible();
    if (!show) {
      T.sites?.publish("catalog", []);
      T.overview.set("catalog", []);
    }
    if (show && !map.hasLayer(layer)) layer.addTo(map);
    if (!show && map.hasLayer(layer)) map.removeLayer(layer);
    const attr = map.attributionControl;
    if (attr && show !== st.attributed) {
      if (show) attr.addAttribution(ATTRIBUTION);
      else attr.removeAttribution(ATTRIBUTION);
      st.attributed = show;
    }
    $("catalog-list").hidden = !(st.on && T.view() === "");
  }

  /* ---------- sidebar list ---------- */
  function card(item) {
    const c = el("article", undefined, "card catalog-card"),
      h = el("h2"),
      a = el("a", item.name);
    a.href = "#/catalog/" + encodeURIComponent(item.id);
    a.onclick = () => (st.flyOnOpen = true);
    h.append(a);
    c.append(h, el("p", [item.type, item.kind && item.kind.toLowerCase() !== item.type.toLowerCase() ? item.kind : "", item.region || "", item.access !== "Unknown" ? item.access : "", item.source.toUpperCase()].filter(Boolean).join(" · ")));
    return c;
  }
  // Records of one site as a single card: the first record links as the title,
  // every other record (catalog, place or survey area) keeps its own deep link.
  function groupCard(group) {
    const c = card(group[0].item);
    const records = el("details");
    const count = group.length - 1;
    records.append(el("summary", count + (count === 1 ? " related record" : " related records")), sameSite(group.slice(1), ""));
    c.append(records);
    return c;
  }
  function sameSite(entries, prefix = "Same site: ") {
    const p = el("p", prefix, "meta");
    entries.forEach((e, i) => {
      const a = el("a", e.layer === "catalog" ? e.label : e.layer === "area" ? "Survey area" : "Terra place");
      a.href = e.href;
      a.title = e.name;
      a.onclick = () => (st.flyOnOpen = true);
      if (i) p.append(document.createTextNode(", "));
      p.append(a);
    });
    return p;
  }
  // One card per site: matching records plus every loaded record of that site
  // (other catalog sources, curated places, survey areas), on screen or not.
  function cards(items, max) {
    const seeds = T.sites ? T.sites.groupSites(items.map(siteEntry)) : items.map((item) => [siteEntry(item)]),
      key = (e) => e.layer + "\u0000" + e.id,
      groups = [],
      owner = new Map(); // record key -> its card's group
    for (const matched of seeds) {
      if (groups.length >= max) break;
      if (!T.sites) {
        groups.push(matched);
        continue;
      }
      // Matching records lead, so the card title is a search hit.
      const full = [...matched, ...T.sites.groupOf(matched).filter((e) => !matched.some((m) => key(m) === key(e)))];
      const group = full.map(key).map((k) => owner.get(k)).find(Boolean);
      if (!group) groups.push(full);
      else for (const e of full) if (!group.some((g) => key(g) === key(e))) group.push(e);
      for (const e of full) owner.set(key(e), group || full);
    }
    for (const group of groups) $("catalog-list").append(group.length > 1 ? groupCard(group) : card(group[0].item));
    st.claimed.push(...groups.flat());
    return seeds.length;
  }
  function renderList() {
    st.claimed = [];
    try {
      list();
    } finally {
      T.sites?.claim("catalog", st.claimed);
    }
  }
  function list() {
    setShown();
    const target = $("catalog-list");
    target.replaceChildren();
    if (target.hidden || !T.hasMapFilter()) return;
    const q = $("search").value.trim();
    const feedback = text => target.append(el("p", text, "muted search-feedback"));
    if (q.length >= 2) {
      if (st.searchError) return feedback(st.searchError);
      if (st.search?.q !== q) return feedback("Searching…");
      const adopted = curatedIds();
      cards(st.search.items.filter((item) => accessOk(item) && (!item.place_id || !adopted.has(item.place_id))), Infinity);
      if (st.search.items.length >= 50) feedback("Showing the first 50 catalog matches.");
      return;
    }
    if (q) return;
    if (st.error) return feedback(st.error);
    const r = st.result;
    if (!r) return feedback("Loading places…");
    if (r.overviewOnly) {
      const bounds = map.getBounds();
      if (!r.clusters.some(p => bounds.contains([p.lat, p.lng]))) return;
    }
    if (r.clusters && r.total) return feedback("Zoom in to see individual places.");
    const items = inView(eligible(r.items || []));
    if (cards(items, LIST_MAX) > LIST_MAX) feedback("Zoom in to narrow these results.");
  }
  function scheduleSearch() {
    clearTimeout(st.searchTimer);
    st.searchAbort?.abort();
    const q = $("search").value.trim();
    st.searchError = "";
    if (q.length < 2 || !st.on) {
      st.search = null;
      renderList();
      return;
    }
    renderList();
    st.searchTimer = setTimeout(async () => {
      const controller = new AbortController();
      st.searchAbort = controller;
      const params = new URLSearchParams({ q });
      if (typeFilter()) params.set("types", typeFilter());
      try {
        const data = await getJSON("/catalog?" + params, controller.signal);
        if (controller.signal.aborted) return;
        // Notable-place sources (NPS, Wikidata) first; FTS order within each group.
        const notable = (i) => (i.source === "nps" || i.source === "wikidata" ? 0 : 1);
        st.search = { q, items: data.items.map((i, n) => [i, n]).sort((x, y) => notable(x[0]) - notable(y[0]) || x[1] - y[1]).map((x) => x[0]) };
      } catch (e) {
        if (e.name === "AbortError") return;
        st.searchError = e.message || "Catalog search failed";
      }
      renderList();
    }, SEARCH_DEBOUNCE);
  }

  /* ---------- detail panel ---------- */
  async function adopt(rec) {
    const result = await api("/catalog/" + encodeURIComponent(rec.id) + "/adopt", "POST");
    rec.place_id = result.place_id;
    await T.refresh();
    return result.place_id;
  }
  function whenReady(selector, action, tries = 120) {
    const found = document.querySelector(selector);
    if (found) return action(found);
    if (tries > 0) requestAnimationFrame(() => whenReady(selector, action, tries - 1));
  }
  function signedIn(run) {
    return T.requireUser({ run });
  }
  async function saveRecord(rec) {
    if (!signedIn(() => guard(() => saveRecord(rec)))) return;
    const id = await adopt(rec);
    await api("/saves/" + id, "PUT", { saved: true });
    await T.refresh();
    message("Saved. Notes and files for this place are below.");
    location.hash = "/place/" + id;
  }
  async function noteRecord(rec) {
    if (!signedIn(() => guard(() => noteRecord(rec)))) return;
    const id = await adopt(rec);
    location.hash = "/place/" + id;
    whenReady("#detail textarea[name=body]", (box) => {
      box.scrollIntoView({ block: "center" });
      box.focus();
    });
  }
  function copyButton(text) {
    const b = btn("Copy", async () => {
      try {
        await navigator.clipboard.writeText(text);
        b.textContent = "Copied";
      } catch {
        b.textContent = "Copy failed";
      }
      setTimeout(() => (b.textContent = "Copy"), 1600);
    });
    b.setAttribute("aria-label", "Copy coordinates");
    return b;
  }
  function httpUrl(url) {
    try {
      const u = new URL(url);
      return ["http:", "https:"].includes(u.protocol) ? u.href : "";
    } catch {
      return "";
    }
  }
  function mark(rec, self) {
    highlight.clearLayers();
    // A site or cluster dot already draws (and emphasizes) this record; add nothing on top.
    if (T.overview.active() || (self && T.sites.covers(self))) return;
    // The opened record stays a normal-size dot; only its outline is lighter and thicker.
    L.circleMarker([rec.lat, rec.lng], {
      ...T.mapPoint, color: "#e6ebee", weight: 3, interactive: false,
    }).addTo(highlight);
  }
  async function showDetail(rawId) {
    const stillCurrent = T.viewContext(),
      target = $("detail"),
      fly = st.flyOnOpen;
    st.flyOnOpen = true;
    let id = "";
    try {
      id = decodeURIComponent(rawId || "");
    } catch {
      id = "";
    }
    target.replaceChildren(el("p", "Loading catalog record…", "muted"));
    let rec;
    try {
      rec = (await getJSON("/catalog/" + encodeURIComponent(id))).record;
    } catch (e) {
      if (!stillCurrent()) return;
      const box = el("div", undefined, "missing"),
        actions = el("div", undefined, "actions");
      actions.append(btn("Back to map", () => (location.hash = "/")));
      box.append(el("h2", e.status === 404 ? "This catalog record was not found" : "Catalog unavailable"),
        el("p", e.status === 404 ? "It may have been removed in a later import." : e.message, "muted"), actions);
      target.replaceChildren(box);
      return;
    }
    if (!stillCurrent()) return;
    document.title = rec.name + " — Terra";
    const top = el("div", undefined, "row");
    top.append(el("h2", rec.name), btn("Back", () => (location.hash = T.backHash())));
    const kind = rec.kind && rec.kind.toLowerCase() !== rec.type.toLowerCase() ? rec.kind : "";
    target.replaceChildren(
      top,
      el("p", [rec.type, kind, [rec.region, rec.country].filter(Boolean).join(", "), rec.access !== "Unknown" ? rec.access : "Access unknown"].filter(Boolean).join(" · "), "muted"),
    );
    if (rec.image) {
      const fig = el("figure", undefined, "hero");
      fig.append(photo(rec.image, 960, rec.name, () => fig.remove()));
      const cap = el("figcaption");
      cap.append(T.link("Photo: Wikimedia Commons", "https://commons.wikimedia.org/wiki/File:" + encodeURIComponent(rec.image.replace(/ /g, "_"))));
      fig.append(cap);
      target.append(fig);
    }
    if (rec.description) target.append(el("p", rec.description));
    const wikiBox = el("div", undefined, "wiki");
    target.append(wikiBox);
    if (rec.wiki) loadWiki(rec.wiki, wikiBox, !rec.image, stillCurrent);
    const coords = el("div", undefined, "coords"),
      text = `${Number(rec.lat).toFixed(6)}, ${Number(rec.lng).toFixed(6)}`;
    coords.append(el("code", text), copyButton(text));
    target.append(coords);
    const warn = el("div", undefined, "callout");
    warn.append(el("p", rec.rules || "Being on this map does not mean entry is legal or safe. Check ownership, access rules and conditions before visiting."));
    target.append(warn);
    const actions = el("div", undefined, "actions");
    const accessUrl = httpUrl(rec.extra?.access_url);
    if (accessUrl && !Array.from(target.querySelectorAll("a")).some(a => a.href === accessUrl))
      actions.append(T.link("Access information", accessUrl));
    if (T.hostedWorkspace) actions.append(T.privateFilesButton());
    else actions.append(
      btn("Save", () => saveRecord(rec), "primary"),
      btn("Add note", () => noteRecord(rec)),
    );
    if (!T.hostedWorkspace && window.TerraSources && httpUrl(rec.source_url)) actions.append(btn("Make search area", () => {
      window.TerraSources.beginCreate({
        name: rec.name.slice(0, 140), kind: rec.type, access: rec.access,
        lat: rec.lat, lon: rec.lng, radius_m: 500,
        summary: rec.description || "",
        uncertainty_method: "User-selected search radius around a source coordinate; the source's positional accuracy is unknown.",
        sources: [{
          title: (rec.source_title || rec.source || "Source").slice(0, 140), url: httpUrl(rec.source_url),
          kind: ["usmin", "mrds", "nps", "nrcan", "brgm", "vic", "gsi"].includes(rec.source) ? "government" : "organization",
          source_id: rec.id.slice(0, 100), locator: "Source record " + rec.id, excerpt: "",
        }],
      });
    }));
    target.append(actions);
    const open = el("div", undefined, "actions");
    open.append(
      T.link("Open in Google Maps", `https://www.google.com/maps/search/?api=1&query=${rec.lat},${rec.lng}`),
      T.link("Open in OSM", `https://www.openstreetmap.org/?mlat=${rec.lat}&mlon=${rec.lng}#map=17/${rec.lat}/${rec.lng}`),
    );
    target.append(open);
    if (rec.place_id) {
      const p = el("p", "Already on Terra: ", "muted"),
        a = el("a", "open place page");
      a.href = "#/place/" + encodeURIComponent(rec.place_id);
      a.onclick = (e) => {
        // Re-adopt so a missing place is recreated (adopt is idempotent).
        e.preventDefault();
        guard(async () => {
          if (!T.user()) return (location.hash = "/place/" + rec.place_id);
          location.hash = "/place/" + (await adopt(rec));
        });
      };
      p.append(a);
      target.append(p);
    }
    target.append(el("h3", "Source"));
    const src = el("p", undefined, "source-line");
    src.append(document.createTextNode((rec.source_title || rec.source) + " · "));
    const lic = httpUrl(rec.license_url);
    src.append(lic ? T.link(rec.license, lic) : document.createTextNode(rec.license));
    target.append(src, el("p", rec.attribution, "muted"));
    const recordUrl = httpUrl(rec.source_url);
    const srcActions = el("div", undefined, "actions");
    if (recordUrl) srcActions.append(T.link("View source record", recordUrl));
    srcActions.append(el("span", [rec.id, rec.retrieved ? "retrieved " + rec.retrieved.slice(0, 10) : ""].filter(Boolean).join(" · "), "meta"));
    target.append(srcActions);
    if (rec.extra?.same_as?.length)
      target.append(el("p", `Merged with ${rec.extra.same_as.length} matching record${rec.extra.same_as.length > 1 ? "s" : ""} from other sources.`, "meta"));
    if (T.sites) {
      // A deep link can open before the map, places and survey areas load; refill as they arrive.
      const box = el("div"),
        self = { layer: "catalog", id: rec.id, name: rec.name, lat: rec.lat, lng: rec.lng, type: rec.type };
      const fill = () => {
        const others = T.sites.related(self);
        box.replaceChildren(...(others.length ? [sameSite(others, "Other records at this site: ")] : []));
        mark(rec, self);
      };
      T.sites.select(self);
      fill();
      const stop = T.sites.watch(() => (stillCurrent() ? fill() : stop()));
      target.append(box);
    } else mark(rec);
    const pt = L.latLng(rec.lat, rec.lng);
    if (fly && (!map.getBounds().contains(pt) || map.getZoom() < 12)) map.flyTo(pt, Math.max(map.getZoom(), 14), { duration: 0.8 });
    else if (!map.getBounds().pad(-0.1).contains(pt)) map.panTo(pt);
  }

  async function loadWiki(url, box, wantPhoto, stillCurrent) {
    // Wikipedia's public summary API (CORS-enabled); text is CC BY-SA and credited below it.
    let u;
    try {
      u = new URL(url);
    } catch {
      return;
    }
    if (!/^[a-z-]+\.wikipedia\.org$/.test(u.hostname) || !u.pathname.startsWith("/wiki/")) return;
    try {
      const r = await fetch(`https://${u.hostname}/api/rest_v1/page/summary/${u.pathname.slice(6)}`, { credentials: "omit" });
      if (!r.ok || !stillCurrent()) return;
      const s = await r.json();
      if (!s.extract) return;
      if (wantPhoto && s.thumbnail?.source && /^https:\/\/[a-z]+\.wikimedia\.org\//.test(s.thumbnail.source)) {
        const fig = el("figure", undefined, "hero"),
          img = el("img");
        img.src = s.thumbnail.source;
        img.alt = s.title || "";
        img.referrerPolicy = "no-referrer";
        img.onerror = () => fig.remove();
        fig.append(img);
        box.append(fig);
      }
      box.append(el("p", s.extract.length > 900 ? s.extract.slice(0, 900).replace(/\s\S*$/, "") + "…" : s.extract));
      const credit = el("p", undefined, "meta");
      credit.append(T.link("Read more on Wikipedia", url), document.createTextNode(" · text CC BY-SA 4.0"));
      box.append(credit);
    } catch {
      /* summary is optional */
    }
  }

  /* ---------- sources dialog ---------- */
  async function loadSources() {
    const target = $("catalog-sources");
    if (st.sources) return;
    target.replaceChildren(el("p", "Loading catalog sources…", "muted"));
    try {
      st.sources = await getJSON("/catalog/sources");
    } catch (e) {
      target.replaceChildren(el("p", "Catalog sources unavailable: " + e.message, "muted"));
      return;
    }
    const s = st.sources;
    target.replaceChildren(
      el("h3", "Underground places catalog"),
      el("p", `${fmt(s.total)} places from open data. ${s.disclaimer}`, "muted"),
    );
    for (const x of s.sources) {
      const p = el("p", undefined, "catalog-source"),
        home = httpUrl(x.homepage),
        lic = httpUrl(x.license_url);
      p.append(home ? T.link(x.title, home) : el("span", x.title));
      p.append(document.createTextNode(` — ${fmt(x.count)} places · `));
      p.append(lic ? T.link(x.license, lic) : document.createTextNode(x.license));
      p.append(el("small", x.attribution));
      target.append(p);
    }
  }

  /* ---------- wiring ---------- */
  $("catalog-toggle").checked = st.on;
  $("catalog-toggle").onchange = () => {
    st.on = $("catalog-toggle").checked;
    localStorage.setItem("terra.catalog", st.on ? "on" : "off");
    if (!st.on) {
      st.viewAbort?.abort();
      layer.clearLayers();
    } else scheduleLoad(0);
    scheduleSearch();
  };
  map.on("moveend", () => scheduleLoad());
  $("search").addEventListener("input", scheduleSearch);
  $("type").addEventListener("change", () => {
    st.result = null;
    scheduleLoad(0);
    scheduleSearch();
  });
  $("access").addEventListener("change", () => {
    scheduleLoad(0);
    draw();
    renderList();
  });
  $("layer-info").addEventListener("click", () => guard(loadSources));

  window.TerraCatalog = {
    // Called by app.js on every route change, before the view renders.
    route(v) {
      highlight.clearLayers();
      T.sites?.select(null);
      setShown();
      if (visible() && (!st.result || st.resultView !== catalogPath())) scheduleLoad(0);
      else if (visible()) draw();
    },
    renderList,
    searchPoints() {
      const q = $("search").value.trim();
      if (!st.on || T.view() !== "" || q.length < 2 || st.search?.q !== q) return [];
      return st.search.items.filter(accessOk).map(item => [item.lat, item.lng]);
    },
    showDetail,
  };
})();
