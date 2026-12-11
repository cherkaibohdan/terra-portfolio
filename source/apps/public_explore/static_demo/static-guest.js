/* Static, same-origin guest reads for the existing Terra map. */
(() => {
  "use strict";
  const remoteFetch = window.fetch.bind(window);
  const base = new URL("data/", document.currentScript.src);
  const overviewFile = document.currentScript.dataset.overviewFile;
  const cache = new Map();
  const MAX_ITEMS = 1500;
  const notFound = () => Object.assign(new Error("Record not found"), {status: 404});
  const invalid = message => Object.assign(new Error(message), {status: 422});

  async function loadFile(key) {
    const result = await remoteFetch(new URL(key + ".bin?v=crossings-1", base), {credentials: "omit"});
    if (!result.ok) throw new Error("Map data could not be loaded.");
    const bytes = new Uint8Array(await result.arrayBuffer());
    if (bytes[0] !== 31 || bytes[1] !== 139) return JSON.parse(new TextDecoder().decode(bytes));
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).json();
  }
  function load(key) {
    let promise = cache.get(key);
    if (!promise) {
      promise = loadFile(key).catch(error => {
        if (cache.get(key) === promise) cache.delete(key);
        throw error;
      });
    }
    cache.delete(key);
    cache.set(key, promise);
    const shardKeys = [...cache.keys()].filter(k => k.startsWith("map-") && k !== "map-index");
    if (shardKeys.length > 24) cache.delete(shardKeys[0]);
    return promise;
  }
  function inBox(row, box) {
    return row[3] >= box[0] && row[2] >= box[1] && row[3] <= box[2] && row[2] <= box[3];
  }
  function overlaps(a, b) {
    return a[2] >= b[0] && a[3] >= b[1] && a[0] <= b[2] && a[1] <= b[3];
  }
  function argumentsForView(params) {
    const box = (params.get("bbox") || "").split(",").map(Number);
    if (box.length !== 4 || !box.every(Number.isFinite) || Math.max(Math.abs(box[0]),Math.abs(box[2])) > 540 ||
        Math.max(Math.abs(box[1]), Math.abs(box[3])) > 90) throw invalid("Invalid map bounds");
    box[0] = Math.max(-180,box[0]);
    box[2] = Math.min(180,box[2]);
    if (box[0] >= box[2] || box[1] >= box[3]) throw invalid("Invalid map bounds");
    const zoom = params.get("zoom") ? Number(params.get("zoom")) : Math.max(0, Math.min(22, Math.trunc(Math.log2(360 / (box[2]-box[0]))) + 2));
    if (!Number.isInteger(zoom) || zoom < 0 || zoom > 22) throw invalid("Invalid zoom");
    return {box, zoom};
  }
  function item(r, index) {
    const s = index.strings;
    const kind = s.kind[r[5]], type = s.type[r[4]];
    const fallback = kind || type;
    return {id:r[0], name:r[1] || fallback.charAt(0).toUpperCase() + fallback.slice(1).toLowerCase(),
      lat:r[2],lng:r[3],type,kind,access:s.access[r[6]],source:s.source[r[7]],place_id:r[15],source_url:r[10],
      region:[s.region[r[8]],s.country[r[9]]].filter(Boolean).join(", ")};
  }
  async function detail(id, index) {
    let hash = 0;
    for (const char of id) hash = (hash * 31 + char.codePointAt(0)) & 63;
    const part = (await load("ids-" + hash))[id];
    if (typeof part !== "number") throw notFound();
    const r = (await load("map-" + part)).find(x => x[0] === id);
    if (!r) throw notFound();
    const s = index.strings, basic = item(r,index);
    const source = (await load("sources")).sources.find(x => x.source === basic.source);
    return {record:{...basic,region:s.region[r[8]],country:s.country[r[9]],source_url:r[10],description:r[11],
      retrieved:s.retrieved[r[12]],license:s.license[r[13]],attribution:s.attribution[r[14]],rules:index.rules,
      license_url:source.license_url,source_title:source.title,image:r[17],wiki:r[18],extra:r[19] || {},duplicate_of:null}};
  }
  function types(params, index) {
    if (!params.get("types")) return () => true;
    const allowed = ["Cave","Lava tube","Tunnel","Storm drain","Catacomb","Mine","Heritage site","Other"];
    const values = params.get("types").split(",").map(x => x.trim()).filter(Boolean);
    if (values.length > allowed.length || values.some(x => !allowed.includes(x))) throw invalid("Unknown place type");
    const selected = new Set(values.map(x => index.strings.type.indexOf(x)));
    return value => selected.has(value);
  }
  async function viewportRows(box, index, accept, signal) {
    const parts = index.bounds.map((bounds, i) => overlaps(bounds,box) ? i : -1).filter(i => i >= 0);
    const rows = [];
    for (let start = 0; start < parts.length; start += 6) {
      signal?.throwIfAborted();
      const groups = await Promise.all(parts.slice(start, start + 6).map(i => load("map-" + i)));
      for (const group of groups) for (const r of group) if (accept(r[4]) && inBox(r,box)) rows.push(r);
    }
    return rows;
  }
  function groupCounts(groups, gx, gy, count, latSum, lngSum) {
    const key = gx + "," + gy;
    let value = groups.get(key);
    if (!value) { value = [0,0,0]; groups.set(key,value); }
    value[0] += count; value[1] += latSum; value[2] += lngSum;
  }
  function clusterResult(groups, box, zoom) {
    const clusters = [];
    let total = 0;
    for (const [count, latSum, lngSum] of groups.values()) {
      const lat = latSum/count, lng = lngSum/count;
      if (lng >= box[0] && lat >= box[1] && lng <= box[2] && lat <= box[3]) {
        clusters.push({count,lat,lng}); total += count;
      }
    }
    return {clusters,total,zoom};
  }
  // The packed index counts every catalog record at zoom 9, split by access and type.
  // Coarser views sum whole child cells. Panning can never change a cell's membership.
  async function overviewViewport(params, box, zoom, accept) {
    const {cells, access, depth = 9} = await load(overviewFile);
    const wanted = params.get("access");
    const divisor = 2 ** (depth - zoom), step = 90 / 2 ** zoom;
    const west = Math.floor((box[0] + 180) / step), east = Math.floor((box[2] + 180) / step);
    const south = Math.floor((box[1] + 90) / step), north = Math.floor((box[3] + 90) / step);
    const groups = new Map();
    let total = 0;
    for (const [leafX, leafY, type, accessId, count] of cells) {
      if (!accept(type) || (wanted && access[accessId] !== wanted)) continue;
      const x = Math.floor(leafX / divisor), y = Math.floor(leafY / divisor);
      if (x < west || x > east || y < south || y > north) continue;
      const key = x + "," + y;
      let group = groups.get(key);
      if (!group) {
        group = {lat: (y + 0.5) * step - 90, lng: (x + 0.5) * step - 180, count: 0};
        groups.set(key, group);
      }
      group.count += count;
      total += count;
    }
    return {clusters: [...groups.values()], total, zoom, accessFiltered: true};
  }

  async function viewport(params, index, accept, signal) {
    const args = argumentsForView(params), box = args.box;
    if (overviewFile && args.zoom < 10) return overviewViewport(params, box, args.zoom, accept);
    const zoom = args.zoom, wanted = params.get("access");
    let rows = await viewportRows(box, index, accept, signal);
    if (wanted) rows = rows.filter(r => (window.TerraAustinPins?.get(r[0])?.access || index.strings.access[r[6]]) === wanted);
    if (rows.length > MAX_ITEMS || zoom < 10) {
      const groups = new Map(), step = 90 / 2 ** zoom;
      for (const r of rows) groupCounts(groups, Math.floor((r[3]+180)/step), Math.floor((r[2]+90)/step), 1, r[2], r[3]);
      return {...clusterResult(groups,box,zoom), accessFiltered:true};
    }
    return {items:rows.map(r => item(r,index)),total:rows.length,zoom};
  }
  async function featured(params,index,accept,signal) {
    const {box, zoom} = argumentsForView(params);
    const candidates = zoom < 9 ? await load("highlights") : await viewportRows(box,index,accept,signal);
    const selected = candidates.filter(r => r[16] !== null && r[16] >= (zoom < 9 ? 2 : 0) && inBox(r,box) && accept(r[4]));
    if (zoom >= 9) selected.sort((a,b) => b[16]-a[16] || a[20]-b[20]);
    const limit = Math.max(1,Math.min(60,Number(params.get("limit") || 40)));
    const cells = new Set(), items = [], step = 180/2**zoom;
    for (const r of selected) {
      const key = Math.floor((r[3]+180)/step) + "," + Math.floor((r[2]+90)/step);
      if (cells.has(key)) continue;
      cells.add(key);
      items.push({...item(r,index),image:r[17],wiki:r[18],description:r[11].slice(0,200)});
      if (items.length >= limit) break;
    }
    return {items,total:selected.length};
  }
  // Apostrophes drop out ("Pluto’s" reads "plutos") and a trailing plural s is optional.
  const fold = value => value.normalize("NFD").replace(/\p{M}/gu,"").toLowerCase().replace(/['’‘`´ʼ]/g,"");
  const tokens = value => fold(value).match(/[\p{L}\p{N}]+/gu) || [];
  const wordMatches = (word, token) => token.startsWith(word) || (word.length > 3 && word.endsWith("s") && token === word.slice(0,-1));
  async function search(params,index,accept,signal) {
    const query = params.get("q").trim();
    if (query.length > 100) throw invalid("Search text is too long");
    const words = tokens(query).slice(0,8), matches = [];
    if (!words.length) return {items:[],total:0,query};
    const names = await load("names"), frequencies = words.map(() => 0);
    for (let i = 0; i < names.length; i++) {
      if (i % 10000 === 0) {
        await new Promise(resolve => setTimeout(resolve,0));
        signal?.throwIfAborted();
      }
      const n = names[i];
      const parts = n[6] || (n[6] = tokens(n[0]));
      const counts = words.map((word,j) => {
        let n = 0;
        for (const t of parts) if (wordMatches(word,t)) n++;
        if (n) frequencies[j]++;
        return n;
      });
      if (accept(n[3]) && counts.every(Boolean)) matches.push({n,counts});
    }
    const priorities = (await load("sources")).sources;
    const priority = source => priorities.find(detail => detail.source === index.strings.source[source]).priority;
    for (const match of matches) {
      const {n,counts} = match;
      match.score = counts.reduce((acc,tf,j) => acc + Math.log(1+(names.length-frequencies[j]+0.5)/(frequencies[j]+0.5)) *
        tf/(tf + 1.2*(0.25 + 0.75*n[6].length/1.5)), 0);
      match.prefix = fold(n[0]).startsWith(fold(query)) ? 0 : 1;
      match.priority = priority(n[4]);
    }
    matches.sort((a,b) => b.score-a.score || a.n[5]-b.n[5]);
    const top = matches.slice(0,300).sort((a,b) => a.prefix-b.prefix || a.priority-b.priority);
    const items = await Promise.all(top.slice(0,50).map(async ({n}) => item((await load("map-"+n[1]))[n[2]],index)));
    return {items,total:items.length,query};
  }
  async function read(path, params, signal) {
    if (path === "session") return {user:null, csrf:null, observations_available:true, password_reset_available:false,
      recovery_code_available:false, recovery_code_configured:false};
    if (path === "health") return {ok:true};
    if (path === "places") return {places:await load("places")};
    if (path.startsWith("places/")) {
      const place = (await load("places")).find(p => p.id === path.slice(7));
      if (!place) throw notFound();
      return {place,notes:[],files:[]};
    }
    if (path === "evidence-sites" || path.startsWith("evidence-sites/")) {
      const circles = await load("circles");
      async function circleAt(i) {return {...circles[i],...(await load("circles-"+Math.floor(i/500)))[i%500]};}
      if (path !== "evidence-sites") {
        const i = circles.findIndex(c => c.id === path.slice(15));
        if (i < 0) throw notFound();
        return {site:await circleAt(i),observations:[]};
      }
      const offset = Number(params.get("offset") || 0);
      if (!Number.isInteger(offset) || offset < 0 || offset > 100000) throw invalid("Invalid search offset");
      const compact = ["true","1"].includes(params.get("compact")), limit = compact ? 1000 : 200;
      let sites = circles.slice(offset,offset+limit);
      if (!compact) sites = await Promise.all(sites.map((_,i) => circleAt(offset+i)));
      return {sites, next_offset: offset+limit < circles.length ? offset+limit : null};
    }
    if (path === "catalog-overview") {
      const index = await load("map-index"), accept = types(params, index);
      const packed = await load(overviewFile), access = params.get("access");
      const points = [];
      for (const [, , type, accessId, count, lat, lng] of packed.cells) {
        if (accept(type) && (!access || access === packed.access[accessId]))
          points.push([lat / 100000, lng / 100000, count]);
      }
      return {points};
    }
    if (path === "catalog/sources") return load("sources");
    if (path === "catalog" || path.startsWith("catalog/")) {
      const index = await load("map-index"), accept = types(params,index);
      if (path === "catalog/featured") return featured(params,index,accept,signal);
      if (path.startsWith("catalog/")) return detail(decodeURIComponent(path.slice(8)),index);
      return params.get("q") ? search(params,index,accept,signal) : viewport(params,index,accept,signal);
    }
    throw notFound();
  }
  window.fetch = async (input, options = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    if (url.origin !== location.origin || !url.pathname.startsWith("/api/")) return remoteFetch(input,options);
    if ((url.pathname === "/api/workspace" || url.pathname.startsWith("/api/workspace/"))
        && document.documentElement?.dataset.hosted === "true") return remoteFetch(input,options);
    const method = (options.method || (input instanceof Request && input.method) || "GET").toUpperCase();
    const signal = options.signal || (input instanceof Request ? input.signal : undefined);
    if (!["GET","HEAD"].includes(method)) return Response.json({detail:"Read-only shared map."},{status:405});
    try {
      signal?.throwIfAborted();
      const data = await read(url.pathname.slice(5),url.searchParams,signal);
      signal?.throwIfAborted();
      return method === "HEAD" ? new Response(null) : Response.json(data);
    } catch (error) {
      if (error.name === "AbortError") throw error;
      return Response.json({detail:error.message}, {status:error.status || 503});
    }
  };
})();
