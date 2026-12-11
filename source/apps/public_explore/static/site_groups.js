"use strict";
// One small map dot per physical site or dense cluster of alike features. Every
// dot is a fixed 5 px circle with a larger invisible hit target at every zoom;
// it never draws ground extent, search radii or a bigger selected symbol.
//
// Two separate questions are answered here:
//  1. Same site (identity). Catalog records, curated places and survey areas that
//     carry the same specific name and sit close together are one site: they get
//     one card, one "other records" list and one dot. Different names never merge
//     and generic labels ("Adit", "Mine 3") never merge by name.
//  2. Dense small area (visual only). Catalog points of the same kind of feature
//     that sit within a few tens of metres of each other (whatever they are
//     called, named or not) share one dot so a mining district or a field of
//     unlabelled entrances stays readable. This is only a drawing decision: the
//     popup lists every record with its own name, source, access and link, and
//     no list, count or card treats the cluster as one cave.
// Both passes are bounded: a group or cluster may never grow wider than its span
// limit, however many records chain together. Survey areas and Terra places are
// never absorbed by the visual pass, so a research search radius is never
// swallowed by a dot (areas still join a same-name site by name).
//
// Public interface for other map modules: when a dot's popup opens, a
// "terra:site-popup" CustomEvent is dispatched on document. event.detail is
//   { container, title, kind, records, refresh }
// container: the popup's root element; append extra blocks to it (after the lists).
// kind: "site" (one same-site group), "cluster" (several records or sites close
//   together) . records: plain copies of every record shown, each with
//   {layer, id, name, lat, lng, type, label, access, href, url}; fetch richer
//   detail by id. refresh(): call after changing container so Leaflet re-measures it.
// The popup (and container) is rebuilt after a redraw, which fires the event again
// with a new container; key any cache on record ids, not on the container.
(function (root) {
  const NAMED_LINK_M = 600, // same name, separate entrances or a shifted source coordinate
    AREA_LINK_M = 750, // beyond the radius: planning areas often center on a trailhead or visitor site
    AREA_LINK_MAX_M = 2000,
    UNNAMED_LINK_M = 15, // generic labels such as "Cave" only when the points overlap
    SITE_SPAN_M = 1200, // widest spread of one named site's point records: homonyms cannot chain
    UNNAMED_SPAN_M = 30, // the same for records with no specific name: a trail of generic points is not one site
    AREA_SPAN_M = 4000, // the same limit for a site that has only survey-area centers
    VISUAL_LINK_M = 60, // alike features this close can share a dot
    VISUAL_SPAN_M = 150, // corner-to-corner width limit for a cluster (a wider same-site group stays as is)
    VISUAL_MIN_RECORDS = 3, // two close points stay two dots; a dense area has at least this many
    VISUAL_MAX_RECORDS = 60, // keeps one popup list readable
    CELL = 0.02, // spatial index cell in degrees latitude (~2.2 km), wider than any link
    JOIN_ZOOM = 9, // below this, survey areas and catalog records draw as count clusters
    DOT_PX = 5, // visible radius of every site or cluster dot
    HIT_PX = 11, // invisible hit target radius
    HIT_TOUCH_PX = 16; // the same on a coarse (touch) pointer
  // Words that do not identify a site by themselves.
  const GENERIC = new Set(("cave cavern grotto mine adit shaft tunnel lava tube storm drain catacomb heritage site other " +
    "sinkhole sink pit hole entrance prospect quarry unnamed unknown no name of the and open placer gravel trench workings " +
    "working stope drift incline winze tailings dump diggings excavation").split(" "));
  const LAYER_ORDER = { place: 0, catalog: 1, area: 2 };

  const keys = new Map();
  function siteKey(name) {
    const raw = String(name || "");
    let key = keys.get(raw);
    if (key === undefined) {
      if (keys.size > 50000) keys.clear();
      keys.set(raw, (key = computeKey(raw)));
    }
    return key;
  }
  function computeKey(name) {
    let s = String(name || "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
      .replace(/['’‘`´ʼ]/g, "") // "Pluto’s" and "Plutos" read the same
      .replace(/&/g, " and ")
      .replace(/[^\p{L}\p{N}]+/gu, " ");
    s = (" " + s + " ")
      // Entrance designators name a part of one site, not a different site.
      .replace(/ (?:entrance|entry|portal|opening|mouth)s?(?: no)?(?: (?:\d+|[a-z]|[ivx]+))?(?= )/g, " ")
      // Terra survey-area names end in a planning suffix.
      .replace(/ (?:planning|approach|search|survey) area $/, " ")
      .replace(/^ the /, " ");
    const words = s.trim().split(/\s+/).filter(Boolean)
      .map((w) => (w.length > 3 && w.endsWith("s") && !w.endsWith("ss") ? w.slice(0, -1) : w));
    // "Adit", "Adit 2" and "Shaft #7" are labels, not names.
    return words.every((w) => GENERIC.has(w) || /^\d+$/.test(w)) ? "" : words.join(" ");
  }

  function meters(a, b) {
    const rad = Math.PI / 180,
      dLat = (b.lat - a.lat) * rad,
      dLng = (b.lng - a.lng) * rad,
      h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(dLng / 2) ** 2;
    return 2 * 6371008.8 * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function linkDistance(a, b) {
    const reach = Math.max(a.radius_m || 0, b.radius_m || 0);
    return reach ? Math.min(AREA_LINK_MAX_M, Math.max(NAMED_LINK_M, reach + AREA_LINK_M)) : NAMED_LINK_M;
  }

  // The kind of feature, for "alike" tests. Caves and lava tubes read as one kind.
  const kinds = new Map();
  function family(e) {
    const raw = e.type || "";
    let kind = kinds.get(raw);
    if (kind === undefined) {
      kind = String(raw).trim().toLowerCase();
      kinds.set(raw, (kind = kind === "lava tube" ? "cave" : kind));
    }
    return kind;
  }
  // Whether two records could be drawn as one dense cluster (a drawing-only link).
  const dotRecord = (e) => e.layer !== "area" && e.layer !== "place" && finite(e);
  const alike = (a, b) => dotRecord(a) && dotRecord(b) && family(a) === family(b);
  const looksAlike = (a, b) => alike(a, b) && meters(a, b) <= VISUAL_LINK_M;

  // Whether two records could belong to one site (before the ambiguity rule below).
  function mayLink(a, b) {
    const ka = siteKey(a.name), kb = siteKey(b.name);
    if (ka && kb) return ka === kb && meters(a, b) <= linkDistance(a, b);
    return (a.type || "") === (b.type || "") && meters(a, b) <= UNNAMED_LINK_M;
  }
  // Either link, without measuring pairs that can match neither (or are over 2 km apart).
  const mayCluster = (a, b) => Math.abs(a.lat - b.lat) <= 0.019 && (mayLink(a, b) || looksAlike(a, b));

  const uid = (e) => (e.layer || "") + "\u0000" + e.id;
  const finite = (e) => Number.isFinite(e.lat) && Number.isFinite(e.lng);

  // Grid over records so neighbors are found without scanning every source.
  function spatialIndex(entries) {
    const cells = new Map(),
      scale = (y) => Math.max(0.05, Math.cos((y + 0.5) * CELL * Math.PI / 180)),
      key = (y, lng) => y + "," + Math.floor(lng * scale(y) / CELL);
    for (const e of entries) {
      if (!finite(e)) continue;
      const k = key(Math.floor(e.lat / CELL), e.lng);
      if (!cells.has(k)) cells.set(k, []);
      cells.get(k).push(e);
    }
    return {
      size: entries.length,
      near(p) {
        const out = [], y0 = Math.floor(p.lat / CELL);
        for (let y = y0 - 1; y <= y0 + 1; y++) {
          const x0 = Math.floor(p.lng * scale(y) / CELL);
          for (let x = x0 - 1; x <= x0 + 1; x++) {
            const list = cells.get(y + "," + x);
            if (list) out.push(...list);
          }
        }
        return out;
      },
    };
  }

  // Calls visit(i, j, metres) for every pair of points (i < j) within maxM of each other.
  function nearPairs(points, maxM, visit) {
    const n = points.length;
    if (n < 2) return;
    if (n <= 16) {
      for (let i = 0; i < n; i++)
        for (let j = i + 1; j < n; j++) {
          const d = meters(points[i], points[j]);
          if (d <= maxM) visit(i, j, d);
        }
      return;
    }
    const step = maxM / 111320, // cell edge in degrees latitude
      scale = (y) => Math.max(0.05, Math.cos((y + 0.5) * step * Math.PI / 180)),
      col = (lng, y) => Math.floor(lng * scale(y) / step),
      cells = new Map();
    points.forEach((p, i) => {
      const y = Math.floor(p.lat / step), k = y + "," + col(p.lng, y);
      if (!cells.has(k)) cells.set(k, []);
      cells.get(k).push(i);
    });
    points.forEach((p, i) => {
      const y0 = Math.floor(p.lat / step);
      for (let y = y0 - 1; y <= y0 + 1; y++) {
        const x0 = col(p.lng, y);
        for (let x = x0 - 1; x <= x0 + 1; x++)
          for (const j of cells.get(y + "," + x) || []) {
            if (j <= i) continue;
            const d = meters(p, points[j]);
            if (d <= maxM) visit(i, j, d);
          }
      }
    });
  }

  // Bounding boxes bound how wide a merged set may grow, so chains of close
  // neighbors cannot stretch into one long "site" or "cluster".
  const boxOf = (e) => ({ s: e.lat, n: e.lat, w: e.lng, e: e.lng });
  const unionBox = (a, b) => (!a ? b : !b ? a : { s: Math.min(a.s, b.s), n: Math.max(a.n, b.n), w: Math.min(a.w, b.w), e: Math.max(a.e, b.e) });
  const diagonal = (b) => (b ? meters({ lat: b.s, lng: b.w }, { lat: b.n, lng: b.e }) : 0);
  // parts[i] = { pts: box of point positions or null, any: box of every position, weight, named }.
  // join(i, j) refuses a merge that would exceed the span limit or the weight limit,
  // unless the merge adds no width beyond the wider of the two parts.
  function merger(parts, limit, maxWeight = Infinity) {
    const parent = parts.map((_, i) => i), data = parts.slice();
    const find = (i) => { while (parent[i] !== i) i = parent[i] = parent[parent[i]]; return i; };
    const span = (p) => diagonal(p.pts || p.any);
    function join(i, j) {
      const a = find(i), b = find(j);
      if (a === b) return true;
      const x = data[a], y = data[b],
        next = { pts: unionBox(x.pts, y.pts), any: unionBox(x.any, y.any), weight: x.weight + y.weight, named: x.named || y.named },
        width = span(next);
      if (next.weight > maxWeight || (width > limit(next) && width > Math.max(span(x), span(y)))) return false;
      parent[b] = a;
      data[a] = next;
      return true;
    }
    return { find, join };
  }

  // Seeds plus every indexed record reachable through possible links.
  function expand(seeds, near, limit = 500, link = mayLink) {
    const found = new Map(), queue = [];
    const add = (e) => {
      if (found.has(uid(e))) return;
      found.set(uid(e), e);
      queue.push(e);
    };
    seeds.filter(finite).forEach(add);
    while (queue.length && found.size < limit) {
      const e = queue.pop();
      for (const n of near(e)) if (!found.has(uid(n)) && link(e, n)) add(n);
    }
    return [...found.values()];
  }

  // Same-site groups. Returns arrays of entries; singletons stay alone. Entries need
  // name, lat, lng; optional type and radius_m (survey areas).
  function groupSites(entries) {
    const items = entries.filter(finite),
      siteKeys = items.map((e) => siteKey(e.name)),
      byKey = new Map();
    const dsu = merger(
      items.map((e, i) => ({ pts: e.layer === "area" ? null : boxOf(e), any: boxOf(e), weight: 1, named: Boolean(siteKeys[i]) })),
      (part) => (part.pts ? (part.named ? SITE_SPAN_M : UNNAMED_SPAN_M) : AREA_SPAN_M));
    items.forEach((e, i) => {
      if (!siteKeys[i]) return;
      if (!byKey.has(siteKeys[i])) byKey.set(siteKeys[i], []);
      byKey.get(siteKeys[i]).push(i);
    });
    // Same name: nearest pairs first, so a farther record can only join a site
    // whose points still fit inside the span limit.
    const named = [];
    for (const list of byKey.values())
      nearPairs(list.map((i) => items[i]), AREA_LINK_MAX_M, (a, b, d) => {
        const i = list[a], j = list[b];
        if (d <= linkDistance(items[i], items[j])) named.push([d, i, j]);
      });
    const order2 = (p, q) => p[0] - q[0] || p[1] - q[1] || p[2] - q[2];
    named.sort(order2);
    for (const [, i, j] of named) dsu.join(i, j);
    // Unnamed records: same broad type and overlapping points only. They first join
    // each other, then attach to a named site only when exactly one is in reach, so
    // a generic "Cave" node never chains two differently named caves together.
    const unnamed = [], attach = [];
    nearPairs(items, UNNAMED_LINK_M, (i, j) => {
      if ((items[i].type || "") !== (items[j].type || "")) return;
      if (!siteKeys[i] && !siteKeys[j]) unnamed.push([meters(items[i], items[j]), i, j]);
      else if (!siteKeys[i] || !siteKeys[j]) attach.push(siteKeys[i] ? [j, i] : [i, j]);
    });
    unnamed.sort(order2);
    for (const [, i, j] of unnamed) dsu.join(i, j);
    const reach = new Map(); // unnamed component -> set of named roots in reach
    for (const [u, n] of attach) {
      const c = dsu.find(u);
      if (!reach.has(c)) reach.set(c, new Set());
      reach.get(c).add(dsu.find(n));
    }
    for (const [c, roots] of reach) if (roots.size === 1) dsu.join(c, [...roots][0]);
    const groups = new Map();
    items.forEach((e, i) => {
      const r = dsu.find(i);
      if (!groups.has(r)) groups.set(r, []);
      groups.get(r).push(e);
    });
    return [...groups.values()].map(order);
  }

  function order(group) {
    return group.slice().sort((a, b) =>
      (LAYER_ORDER[a.layer] ?? 3) - (LAYER_ORDER[b.layer] ?? 3) || Boolean(siteKey(b.name)) - Boolean(siteKey(a.name)));
  }

  // Dense small areas of alike features, as arrays of same-site groups (a lone
  // record is a group of one). Only catalog points take part; survey areas and
  // Terra places always keep their own identity and radius. A cluster needs at
  // least two groups and VISUAL_MIN_RECORDS records, never spans more than
  // VISUAL_SPAN_M and holds at most VISUAL_MAX_RECORDS records. Every input
  // group appears in exactly one cluster.
  function visualClusters(groups) {
    const units = [];
    groups.forEach((group, index) => {
      const dots = group.filter(dotRecord);
      if (!dots.length) return;
      const counts = new Map();
      for (const e of dots) counts.set(family(e), (counts.get(family(e)) || 0) + 1);
      const kind = [...counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))[0][0];
      const points = group.filter((e) => e.layer !== "area"),
        box = points.map(boxOf).reduce(unionBox);
      units.push({ index, group, dots, kind, part: { pts: box, any: box, weight: group.length } });
    });
    const owner = [], spots = [];
    units.forEach((u, k) => u.dots.forEach((dot) => { owner.push(k); spots.push(dot); }));
    const best = new Map(); // "a,b" -> nearest distance between two groups of one kind
    nearPairs(spots, VISUAL_LINK_M, (i, j, d) => {
      const a = owner[i], b = owner[j];
      if (a === b || units[a].kind !== units[b].kind) return;
      const key = Math.min(a, b) + "," + Math.max(a, b);
      if (!(best.get(key) <= d)) best.set(key, d);
    });
    const edges = [...best].map(([key, d]) => [d, ...key.split(",").map(Number)]);
    edges.sort((p, q) => p[0] - q[0] || p[1] - q[1] || p[2] - q[2]);
    const dsu = merger(units.map((u) => u.part), () => VISUAL_SPAN_M, VISUAL_MAX_RECORDS);
    for (const [, a, b] of edges) dsu.join(a, b);
    const members = new Map();
    units.forEach((u, k) => {
      const r = dsu.find(k);
      if (!members.has(r)) members.set(r, []);
      members.get(r).push(u);
    });
    const placed = new Map(); // group index -> its cluster
    for (const list of members.values()) {
      const records = list.reduce((sum, u) => sum + u.group.length, 0);
      if (list.length > 1 && records >= VISUAL_MIN_RECORDS) {
        const cluster = list.sort((a, b) => b.group.length - a.group.length || a.index - b.index).map((u) => u.group);
        for (const u of list) placed.set(u.index, cluster);
      } else for (const u of list) placed.set(u.index, [u.group]);
    }
    const out = [], done = new Set();
    groups.forEach((group, index) => {
      const cluster = placed.get(index) || [group];
      if (done.has(cluster)) return;
      done.add(cluster);
      out.push(cluster);
    });
    return out;
  }

  // Where a set of records is drawn: the point record closest to their middle, so
  // the dot sits on a real position and never moves with zoom or the viewport.
  function anchor(records) {
    const points = records.filter((e) => e.layer !== "area"),
      use = points.length ? points : records,
      lat = use.reduce((s, e) => s + e.lat, 0) / use.length,
      lng = use.reduce((s, e) => s + e.lng, 0) / use.length,
      cos = Math.cos(lat * Math.PI / 180);
    let best = use[0], low = Infinity;
    for (const e of use) {
      const d = (e.lat - lat) ** 2 + ((e.lng - lng) * cos) ** 2;
      if (d < low - 1e-18 || (Math.abs(d - low) <= 1e-18 && uid(e) < uid(best))) [best, low] = [e, d];
    }
    return { lat: best.lat, lng: best.lng };
  }

  // Display name and dot position for a same-site group.
  function summary(group) {
    const named = group.find((e) => e.layer !== "area" && siteKey(e.name)) || group.find((e) => siteKey(e.name)) || group[0];
    return {
      name: named.layer === "area" ? String(named.name).replace(/\s+(?:planning|approach|search|survey) area$/i, "") : named.name,
      ...anchor(group),
    };
  }

  // Search text for places and survey areas: accents and apostrophes drop out
  // ("Pluto’s" reads "Plutos") and a trailing plural s is optional.
  function searchWords(value) {
    return String(value || "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
      .replace(/['’‘`´ʼ]/g, "").match(/[\p{L}\p{N}]+/gu) || [];
  }
  function wordMatches(word, token) {
    return token.startsWith(word) || (word.length > 3 && word.endsWith("s") && token === word.slice(0, -1));
  }
  function textMatches(query, ...texts) {
    const words = searchWords(query);
    if (!words.length) return true;
    const tokens = searchWords(texts.join(" "));
    return tokens.join(" ").includes(words.join(" ")) || words.every((w) => tokens.some((t) => wordMatches(w, t)));
  }

  // Map coordinator: each layer publishes its visible single records with a draw()
  // callback; overlapping same-site records and dense clusters are drawn once here
  // instead. Layers may also provide context: every loaded record that passes the
  // current filters, so a site keeps its members when one is just off screen.
  const plain = ({ layer, id, name, lat, lng, type, label, access, href, url }) => ({ layer, id, name, lat, lng, type, label, access, href, url });
  function createSiteLayer({ map, L, el, style }) {
    const layer = L.layerGroup().addTo(map),
      published = new Map(),
      context = new Map(),
      claims = new Map(),
      watchers = new Set(),
      claimWatchers = new Set(),
      drawn = [];
    let groups = [],
      clusters = [],
      covered = new Set(), // records drawn by a site or cluster dot
      selected = null,
      shownIndex = spatialIndex([]),
      shownIds = new Set(),
      contextIndex = null,
      hits = []; // the clickable marker of each dot
    // Context records that are not already shown (rebuilt whenever either set changes).
    const contextNear = (p) => {
      if (!contextIndex) contextIndex = spatialIndex([...context.values()].flat().filter((e) => !shownIds.has(uid(e))));
      return contextIndex.near(p);
    };
    const near = (p) => shownIndex.near(p).concat(contextNear(p));
    const notify = (set) => { for (const fn of [...set]) fn(); };
    // The full site of the given records: shown and context records in reach.
    function groupOf(seeds) {
      const ids = new Set(seeds.map(uid));
      return order(groupSites(expand(seeds, near)).filter((g) => g.some((e) => ids.has(uid(e)))).flat());
    }
    function links(entries, prefix) {
      const p = el("p", prefix, "meta");
      entries.forEach((e, i) => {
        const a = el("a", e.layer === "catalog" ? e.label || e.name : e.layer === "area" ? "Survey area" : e.label || "Terra place");
        a.href = e.href;
        a.title = e.name;
        if (i) p.append(", ");
        p.append(a);
      });
      return p;
    }
    // What a dot says about itself. One same-site group names itself; anything else
    // is described as nearby records, never as one place.
    function describe(cluster) {
      const records = cluster.flat(),
        sites = cluster.filter((g) => g.length > 1),
        loose = cluster.filter((g) => g.length === 1).flat();
      if (sites.length === 1) {
        const name = summary(sites[0]).name;
        return { title: name, kind: "site", records, tip: `${name} · ${sites[0].length} records` + (loose.length ? ` · ${loose.length} nearby` : "") };
      }
      const kinds = new Set(records.filter(dotRecord).map((e) => e.type || "")),
        kind = kinds.size === 1 ? [...kinds][0] : "";
      const title = `${records.length} nearby records`;
      return { title, kind: "cluster", records, tip: title + (kind ? " · " + kind : "") };
    }
    function popup(cluster, info) {
      const box = el("div", undefined, "site-group-popup"),
        sites = cluster.filter((g) => g.length > 1),
        loose = cluster.filter((g) => g.length === 1).flat();
      box.append(el("strong", info.title));
      if (sites.length === 1) box.append(el("p", `${sites[0].length} records at this site`, "meta"), rows(sites[0]));
      else {
        box.append(el("p", "Close together on the map. Each is its own record, not necessarily the same place.", "meta"));
        for (const g of sites) box.append(el("strong", summary(g).name), el("p", `${g.length} records at this site`, "meta"), rows(g));
      }
      // Differently named or unlabelled records nearby keep their own names and links;
      // sharing ground does not make them the same site.
      if (loose.length) {
        if (sites.length) box.append(el("p", "Nearby, recorded separately", "meta"));
        box.append(rows(loose));
      }
      return box;
    }
    function rows(entries) {
      const list = el("ul");
      for (const e of entries) {
        const row = el("li"),
          a = el("a", e.name);
        a.href = e.href;
        a.onclick = () => map.closePopup?.();
        row.append(a, el("span", " · " + [e.label, e.access && e.access !== "Unknown" ? e.access : ""].filter(Boolean).join(" · "), "meta"));
        if (e.url) {
          const src = el("a", "source");
          src.href = e.url;
          src.target = "_blank";
          src.rel = "noopener noreferrer";
          row.append(el("span", " · ", "meta"), src);
        }
        list.append(row);
      }
      return list;
    }
    const hitRadius = () => (root.matchMedia?.("(pointer: coarse)")?.matches ? HIT_TOUCH_PX : HIT_PX);
    function redraw() {
      const openSite = hits.find((marker) => marker.isPopupOpen?.())?.options.siteMember;
      for (const [target, obj] of drawn.splice(0)) target?.removeLayer?.(obj);
      layer.clearLayers();
      hits = [];
      const shown = [...published.values()].flat();
      shownIndex = spatialIndex(shown);
      shownIds = new Set(shown.map(uid));
      contextIndex = null;
      // Close in, records just off screen still join their site's or cluster's dot.
      const close = !(map.getZoom?.() < JOIN_ZOOM);
      const candidates = close && context.size ? expand(shown, contextNear, shown.length + 500, mayCluster) : shown;
      const all = groupSites(candidates);
      groups = all.filter((g) => g.some((e) => shownIds.has(uid(e))));
      clusters = visualClusters(all).filter((c) => c.some((g) => g.some((e) => shownIds.has(uid(e)))));
      covered = new Set();
      const dots = [];
      for (const cluster of clusters) {
        const records = cluster.flat();
        if (records.length === 1) {
          // A lone record draws its own symbol.
          if (shownIds.has(uid(records[0]))) {
            const out = records[0].draw?.();
            for (const obj of [].concat(out || [])) drawn.push([records[0].target, obj]);
          }
          continue;
        }
        dots.push({ cluster, records, info: describe(cluster), at: anchor(records) });
      }
      // A tap target never reaches past the midpoint to the nearest neighbouring dot, so the center of
      // every visible dot belongs to its own target; it never shrinks below the visible dot.
      const centers = dots.map(({ at }) => map.latLngToContainerPoint?.([at.lat, at.lng])),
        reach = hitRadius();
      for (const [k, { cluster, records, info, at }] of dots.entries()) {
        let radius = reach;
        if (centers[k]) for (const [j, other] of centers.entries()) if (j !== k && other) radius = Math.min(radius, Math.hypot(other.x - centers[k].x, other.y - centers[k].y) / 2);
        radius = Math.max(DOT_PX, radius);
        const members = records.map(uid);
        members.forEach((id) => covered.add(id));
        const here = [at.lat, at.lng],
          emphasized = members.includes(selected);
        // The visible dot is always the same small size; selecting only thickens its outline.
        L.circleMarker(here, { color: "#123b32", weight: 1.5, fillColor: "#60c9aa", fillOpacity: 1, ...style, radius: DOT_PX,
          ...(emphasized ? { color: "#e6ebee", weight: 3 } : {}), interactive: false, className: "site-dot" }).addTo(layer);
        let box = null;
        const hit = L.circleMarker(here, { radius, stroke: false, fill: true, fillColor: "#000", fillOpacity: 0,
          bubblingMouseEvents: false, className: "site-hit", siteMember: members[0] });
        // A popup on a path opens where it was clicked; open it at the dot, so the one pan that
        // brings it into view is worked out from the dot (this runs before the popup's own click handler).
        hit.on?.("click", (e) => { if (e) e.latlng = L.latLng(here); });
        hit.bindTooltip(el("span", info.tip), { direction: "top", offset: [0, -6] })
          .bindPopup(() => {
            if (!box) {
              box = popup(cluster, info);
              announce(box, info, () => hit.getPopup?.()?.update?.());
            }
            return box;
          }, { maxHeight: Math.min(280, Math.max(70, (map.getSize?.().y ?? 400) - 85)) })
          .addTo(layer);
        // Any other way of opening it is anchored to the dot too. Moving it must not pan again:
        // a second pan stops the first, whose moveend redraws this layer and closes the popup mid-call.
        hit.on?.("popupopen", (e) => {
          const options = e.popup?.options;
          if (!options) return void e.popup?.setLatLng?.(here);
          const auto = options.autoPan;
          options.autoPan = false;
          try { e.popup.setLatLng(here); } finally { options.autoPan = auto; }
        });
        hits.push(hit);
        // Loading the viewport after Leaflet pans a popup into view redraws the layer.
        if (openSite && members.includes(openSite)) {
          const options = hit.getPopup().options;
          options.autoPan = false;
          hit.openPopup();
          options.autoPan = true;
        }
      }
      notify(watchers);
    }
    function announce(container, info, refresh) {
      const doc = root.document;
      if (typeof doc?.dispatchEvent !== "function" || typeof root.CustomEvent !== "function") return;
      doc.dispatchEvent(new root.CustomEvent("terra:site-popup", {
        detail: { container, title: info.title, kind: info.kind, records: info.records.map(plain), refresh } }));
    }
    return {
      publish(key, entries) {
        if (!entries?.length && !published.get(key)?.length) return;
        published.set(key, entries || []);
        redraw();
      },
      // Records that may join a site without being drawn (all loaded, filtered, not clipped).
      context(key, entries) {
        if (!entries?.length && !context.get(key)?.length) return;
        context.set(key, entries || []);
        contextIndex = null;
        redraw();
      },
      // Same-site groups with a shown record, and the visual clusters of those groups
      // (each cluster an array of groups). Only drawing uses the clusters.
      groups: () => groups,
      clusters: () => clusters,
      // Whether a dot already draws this record, so a detail view adds no marker of its own.
      covers: (entry) => covered.has(uid(entry)),
      // Emphasize the dot that holds the opened record (null clears).
      select(entry) {
        const id = entry ? uid(entry) : null;
        if (id === selected) return;
        selected = id;
        redraw();
      },
      groupSites,
      groupOf,
      links,
      // Other records that belong with this one (for detail panels and lists).
      related(entry) {
        const id = uid(entry);
        return groupOf([entry]).filter((e) => uid(e) !== id);
      },
      // Re-run fn whenever shown or context records change; returns a stop function.
      watch(fn) {
        watchers.add(fn);
        return () => watchers.delete(fn);
      },
      // Result lists claim the records their cards already present, so a site gets
      // one card. Lists skip records claimed by the owners they rank below.
      claim(owner, entries) {
        const next = new Set(entries.map(uid)), prev = claims.get(owner) || new Set();
        if (next.size === prev.size && [...next].every((u) => prev.has(u))) return;
        claims.set(owner, next);
        notify(claimWatchers);
      },
      claimed(entry, owners) {
        return owners.some((owner) => claims.get(owner)?.has(uid(entry)));
      },
      onClaims(fn) {
        claimWatchers.add(fn);
        return () => claimWatchers.delete(fn);
      },
    };
  }

  const limits = Object.freeze({ NAMED_LINK_M, UNNAMED_LINK_M, SITE_SPAN_M, UNNAMED_SPAN_M, AREA_SPAN_M, VISUAL_LINK_M, VISUAL_SPAN_M,
    VISUAL_MIN_RECORDS, VISUAL_MAX_RECORDS, DOT_PX, HIT_PX, HIT_TOUCH_PX });
  const api = { siteKey, meters, groupSites, visualClusters, summary, anchor, createSiteLayer, textMatches, searchWords, wordMatches,
    spatialIndex, expand, nearPairs, family, limits };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.TerraSiteGroups = api;
})(typeof window === "object" ? window : globalThis);
