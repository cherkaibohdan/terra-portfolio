/* Terra LiDAR Lead Review - review client.
   Plain Leaflet plus fetch. No build step, no framework, no CDN at runtime. */

const state = {
  config: null,
  projects: [],
  projectId: null,
  project: null,
  candidates: [],
  index: 0,
  markers: new Map(),
  boundaryLayer: null,
  drawing: null,
  hillshadeOverlay: null,
  contextLayer: null,
  contextFor: null,
  onlyUnreviewed: true,
};

const FIELD_LABELS = {
  cave: 'Cave',
  blocked_sink: 'Plugged sink · dig?',
  sink_no_cave: 'Sink, no cave',
  water: 'Water / tank',
  human_made: 'Human-made',
  nothing: 'Nothing there',
  not_accessible: 'No access',
};
const ROAD_HINT_M = 50;

/* Shared field geometry (also used by terra.js). */
function distanceM(lat1, lon1, lat2, lon2) {
  const r = 6371000;
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(a));
}
function bearingDeg(lat1, lon1, lat2, lon2) {
  const toRad = (d) => (d * Math.PI) / 180;
  const y = Math.sin(toRad(lon2 - lon1)) * Math.cos(toRad(lat2));
  const x = Math.cos(toRad(lat1)) * Math.sin(toRad(lat2))
    - Math.sin(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.cos(toRad(lon2 - lon1));
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}
function compassPoint(deg) {
  return ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'][Math.round(deg / 22.5) % 16];
}
function fieldDistance(m) { return m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`; }
const geo = { pos: null, watch: null, listeners: new Set() };
function startLocating(onUpdate) {
  if (onUpdate) geo.listeners.add(onUpdate);
  if (geo.watch !== null || !navigator.geolocation) return !!navigator.geolocation;
  geo.watch = navigator.geolocation.watchPosition((pos) => {
    geo.pos = pos.coords;
    geo.listeners.forEach((fn) => fn(pos.coords));
  }, (err) => banner(`Location: ${err.message}`, true), { enableHighAccuracy: true, maximumAge: 5000, timeout: 20000 });
  return true;
}
const esc = (value) => String(value ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const el = (id) => document.getElementById(id);
const fmt = (value, digits = 1, suffix = '') =>
  value === null || value === undefined || Number.isNaN(Number(value))
    ? '–'
    : `${Number(value).toFixed(digits)}${suffix}`;

/* ---------------------------------------------------------------- map ----- */

const map = L.map('map', { zoomControl: false, minZoom: 3, maxZoom: 19 }).setView([30.2072, -98.3], 14);
// Zoom sits on the right so it does not collide with the tool panel.
L.control.zoom({ position: 'topright' }).addTo(map);
L.control.scale({ imperial: true, metric: true }).addTo(map);

// USGS ImageServer exportImage as a Leaflet tile source: each 256px tile asks
// the service for exactly that tile's Web Mercator bounding box.
const UsgsImageLayer = L.TileLayer.extend({
  getTileUrl(coords) {
    const nw = this._map.unproject(coords.scaleBy(this.getTileSize()), coords.z);
    const se = this._map.unproject(
      coords.add([1, 1]).scaleBy(this.getTileSize()), coords.z);
    const a = L.Projection.SphericalMercator.project(nw);
    const b = L.Projection.SphericalMercator.project(se);
    const bbox = [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.max(a.x, b.x), Math.max(a.y, b.y)]
      .map((v) => v.toFixed(3)).join(',');
    return this._template.replace('{bbox}', bbox);
  },
  initialize(template, options) {
    this._template = template;
    L.TileLayer.prototype.initialize.call(this, '', options);
  },
});

const baseLayers = {};
function buildBaseLayers() {
  const templates = state.config.tile_templates;
  baseLayers['usgs-multidirectional'] = new UsgsImageLayer(templates.multidirectional, {
    attribution: 'Elevation: USGS 3DEP', maxZoom: 19,
  });
  baseLayers['usgs-slope'] = new UsgsImageLayer(templates.slope, {
    attribution: 'Elevation: USGS 3DEP', maxZoom: 19,
  });
  baseLayers['imagery'] = L.tileLayer(
    'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}',
    { attribution: 'USGS The National Map imagery', maxNativeZoom: 16, maxZoom: 19 });
  baseLayers['topo'] = L.tileLayer(
    'https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}',
    { attribution: 'USGS The National Map', maxZoom: 16 });
  baseLayers['osm'] = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    { attribution: '© OpenStreetMap', maxZoom: 19 });
  setBase('usgs-multidirectional');
}

let currentBase = null;
function setBase(key) {
  if (currentBase) map.removeLayer(currentBase);
  currentBase = baseLayers[key];
  if (currentBase) currentBase.addTo(map).bringToBack();
}

/* ------------------------------------------------------------- helpers ---- */

function banner(message, isError = false) {
  const node = el('banner');
  if (!message) { node.classList.add('hidden'); return; }
  node.textContent = message;
  node.classList.toggle('error', isError);
  node.classList.remove('hidden');
}

function busy(text) {
  el('busy-text').textContent = text || 'Working…';
  el('busy').classList.toggle('hidden', !text);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const text = await response.text();
  let payload = {};
  try { payload = text ? JSON.parse(text) : {}; } catch (err) { payload = { error: text }; }
  if (!response.ok) throw new Error(payload.error || `request failed (${response.status})`);
  return payload;
}

function statusLine() {
  const project = state.project;
  if (!project) { el('map-status').textContent = 'No property open.'; return; }
  const bits = [];
  if (project.is_demo) bits.push('DEMO DATA');
  bits.push(`${(project.area_m2 / 1e6).toFixed(2)} km² property`);
  if (project.dem_bounds) {
    bits.push(`DEM ${project.dem_bounds.rows}×${project.dem_bounds.cols} @ ${project.dem_bounds.cell_m.toFixed(1)} m`);
    bits.push(project.dem_source || '');
  }
  el('map-status').textContent = bits.filter(Boolean).join(' · ');
}

/* -------------------------------------------------------- boundary draw --- */

function startDrawing() {
  cancelDrawing();
  state.drawing = { points: [], line: L.polyline([], { color: '#4c9be8', dashArray: '5,5' }).addTo(map), dots: [] };
  el('btn-draw').classList.add('hidden');
  el('btn-finish').classList.remove('hidden');
  el('btn-cancel-draw').classList.remove('hidden');
  banner('Click the map to place boundary corners. Press Finish boundary when the property is enclosed (3 points minimum).');
  map.on('click', onDrawClick);
}

function onDrawClick(event) {
  const { lat, lng } = event.latlng;
  state.drawing.points.push([lng, lat]);
  state.drawing.line.setLatLngs(state.drawing.points.map(([x, y]) => [y, x]));
  const dot = L.circleMarker([lat, lng], { radius: 4, color: '#4c9be8', fillOpacity: 1 }).addTo(map);
  state.drawing.dots.push(dot);
}

function cancelDrawing() {
  if (state.drawing) {
    map.removeLayer(state.drawing.line);
    state.drawing.dots.forEach((dot) => map.removeLayer(dot));
  }
  state.drawing = null;
  map.off('click', onDrawClick);
  el('btn-draw').classList.remove('hidden');
  el('btn-finish').classList.add('hidden');
  el('btn-cancel-draw').classList.add('hidden');
}

async function finishDrawing() {
  if (!state.drawing || state.drawing.points.length < 3) {
    banner('A property boundary needs at least three corners.', true);
    return;
  }
  const boundary = state.drawing.points;
  cancelDrawing();
  const name = prompt('Name this property', 'Ryan – ranch parcel') || 'Untitled property';
  busy('Saving property…');
  try {
    const payload = await api('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ name, boundary }),
    });
    await loadProjects();
    await openProject(payload.project.id);
    banner('Property saved. Press Find depressions to query USGS 3DEP and detect candidates.');
  } catch (error) {
    banner(error.message, true);
  } finally {
    busy(null);
  }
}

/* ------------------------------------------------------------- projects --- */

async function loadProjects() {
  const payload = await api('/api/projects');
  state.projects = payload.projects;
  const select = el('project-select');
  select.innerHTML = '';
  if (!state.projects.length) {
    select.innerHTML = '<option value="">no properties yet</option>';
    return;
  }
  for (const project of state.projects) {
    const option = document.createElement('option');
    option.value = project.id;
    option.textContent = `${project.name} (${project.accepted}/${project.total} accepted)`;
    select.appendChild(option);
  }
  if (state.projectId) select.value = String(state.projectId);
}

async function openProject(projectId) {
  if (!projectId) return;
  state.projectId = Number(projectId);
  const payload = await api(`/api/projects/${projectId}`);
  applyProject(payload);
  if (state.project.bbox) {
    map.fitBounds([[state.project.bbox.south, state.project.bbox.west],
      [state.project.bbox.north, state.project.bbox.east]], { padding: [30, 30] });
  }
  el('project-select').value = String(projectId);
}

function applyProject(payload) {
  state.project = payload.project;
  state.candidates = payload.candidates || [];
  state.summary = payload.summary || {};
  state.ranking = payload.ranking || {};
  renderRankNote();
  el('btn-detect').disabled = !state.project;
  drawBoundary();
  drawLocalHillshade();
  renderMarkers();
  renderCounters();
  renderList();
  renderAccepted();
  if (state.index >= state.candidates.length) state.index = 0;
  renderReview();
  statusLine();
  updateExportLinks();
  loadContext();
  renderKnownCheck();
  renderStats();
  if (payload.notices && payload.notices.length) banner(payload.notices.join(' '));
}

let meMarker = null;
let meCircle = null;
function onMyPosition(coords) {
  const latlng = [coords.latitude, coords.longitude];
  if (!meMarker) {
    meMarker = L.circleMarker(latlng, { radius: 7, color: '#fff', weight: 2, fillColor: '#3b9ce8', fillOpacity: 1 }).addTo(map);
    meCircle = L.circle(latlng, { radius: coords.accuracy, color: '#3b9ce8', weight: 1, fillOpacity: 0.08, interactive: false }).addTo(map);
    map.setView(latlng, Math.max(map.getZoom(), 16));
  } else {
    meMarker.setLatLng(latlng);
    meCircle.setLatLng(latlng).setRadius(coords.accuracy);
  }
  renderFieldNav();
}

function renderFieldNav() {
  const node = el('field-nav');
  const candidate = state.candidates[state.index];
  if (!node) return;
  if (!geo.pos || !candidate) { node.classList.add('hidden'); return; }
  const d = distanceM(geo.pos.latitude, geo.pos.longitude, candidate.lat, candidate.lon);
  const b = bearingDeg(geo.pos.latitude, geo.pos.longitude, candidate.lat, candidate.lon);
  node.classList.remove('hidden');
  node.innerHTML = `<span class="arrow" style="transform:rotate(${b}deg)">↑</span>
    <span><b>${fieldDistance(d)}</b> ${compassPoint(b)} (${Math.round(b)}°)</span>
    <span class="muted small">GPS ±${Math.round(geo.pos.accuracy)} m</span>`;
}

function nearestUnchecked() {
  if (!geo.pos) { banner('Turn on Locate me first.'); return; }
  let best = -1;
  let bestD = Infinity;
  state.candidates.forEach((c, i) => {
    if (c.status !== 'accepted' || c.field_result) return;
    const d = distanceM(geo.pos.latitude, geo.pos.longitude, c.lat, c.lon);
    if (d < bestD) { bestD = d; best = i; }
  });
  if (best < 0) { banner('No accepted leads left to field-check.'); return; }
  state.index = best;
  renderReview();
  focusCurrent(true);
}

async function loadContext(force = false) {
  if (!state.projectId) return;
  if (!force && state.contextFor === state.projectId && state.contextLayer) {
    toggleContextLayer();
    return;
  }
  if (state.contextLayer) { map.removeLayer(state.contextLayer); state.contextLayer = null; }
  state.contextFor = state.projectId;
  try {
    const ctx = await api(`/api/projects/${state.projectId}/context`);
    const group = L.layerGroup();
    (ctx.water || []).forEach((ring) => L.polygon(ring.map(([x, y]) => [y, x]), {
      color: '#3b9ce8', weight: 1, fillColor: '#3b9ce8', fillOpacity: 0.35, interactive: false,
    }).addTo(group));
    (ctx.roads || []).forEach((road) => L.polyline(road.path.map(([x, y]) => [y, x]), {
      color: road.kind === 'railroad' ? '#b197fc' : '#f59f00', weight: 2, opacity: 0.85,
      dashArray: road.kind === '4wd' ? '4,4' : null, interactive: false,
    }).addTo(group));
    state.contextLayer = group;
    toggleContextLayer();
  } catch (error) {
    state.contextLayer = null;
  }
}

function toggleContextLayer() {
  if (!state.contextLayer) return;
  if (el('toggle-context').checked) state.contextLayer.addTo(map);
  else map.removeLayer(state.contextLayer);
}

async function renderStats() {
  const box = el('review-stats');
  if (!state.projectId || !box) return;
  try {
    const st = await api(`/api/projects/${state.projectId}/stats`);
    const mins = (s) => (s === null || s === undefined ? '–' : s < 90 ? `${Math.round(s)} s` : `${(s / 60).toFixed(s < 600 ? 1 : 0)} min`);
    const field = Object.entries(st.field).map(([k, v]) => `${v} ${esc(FIELD_LABELS[k] || k)}`).join(' · ');
    box.innerHTML = `<h3>Review effort &amp; results</h3>
      <div class="statgrid">
        <div><b>${st.reviewed}/${st.detector_leads}</b><span>leads reviewed</span></div>
        <div><b>${mins(st.active_seconds)}</b><span>active review time</span></div>
        <div><b>${mins(st.seconds_per_lead)}</b><span>per lead</span></div>
        <div><b>${st.field_checked}</b><span>field-checked</span></div>
      </div>
      ${st.manual_leads ? `<p class="small">You added <b>${st.manual_leads}</b> lead${st.manual_leads > 1 ? 's' : ''} the detector missed.</p>` : ''}
      ${st.projected_total_seconds ? `<p class="small">At this pace the whole property takes about <b>${mins(st.projected_total_seconds)}</b> of review.</p>` : ''}
      ${st.field_checked ? `<p class="small">Field: ${field}. <b>${st.field_positive}</b> real sinks or caves out of ${st.field_checked} checked
        (${Math.round((st.field_hit_rate || 0) * 100)}%).</p>` : '<p class="muted small">Record what you find on the ground with the field-check buttons; this becomes the hit rate.</p>'}
      ${st.mean_score_priority_1_2 !== null && st.mean_score_priority_4_5 !== null
        ? `<p class="muted small">Your top priorities average score ${st.mean_score_priority_1_2}; your lowest ${st.mean_score_priority_4_5}${st.mean_score_rejected !== null ? `; rejected ${st.mean_score_rejected}` : ''}. ${st.mean_score_priority_1_2 > st.mean_score_priority_4_5 ? 'The algorithm agrees with you so far.' : 'You and the algorithm disagree — your ratings are the better training signal.'}</p>` : ''}
      <p class="muted small">Time is measured from your review clicks, leaving out pauses over 5 minutes.</p>`;
  } catch (error) { box.innerHTML = ''; }
}

async function renderKnownCheck() {
  const box = el('known-check');
  if (!state.projectId) { box.innerHTML = ''; return; }
  try {
    const check = await api(`/api/projects/${state.projectId}/known-check`);
    if (!check.known_caves) {
      box.innerHTML = `<h3>Detector check against your known caves</h3>
        <p class="muted small">Import your Gaia pins (KML/KMZ keeps colours: purple = confirmed cave,
        red = possible). Terra then shows how many of your confirmed caves the detector finds and how
        high it ranks them — a real accuracy number before anyone walks a new lead.</p>`;
      return;
    }
    const pct = Math.round((check.recall || 0) * 100);
    box.innerHTML = `<h3>Detector check against your known caves</h3>
      <div class="bigstat"><b>${check.found}/${check.known_caves}</b><span>confirmed caves found within
        ${check.radius_m} m · ${pct}%${check.median_rank ? ` · median rank ${check.median_rank} of ${check.detector_pins}` : ''}</span></div>
      <ul class="knownlist">${check.rows.map((row) => `<li class="${row.found ? 'hit' : 'miss'}">
        <b>${esc(row.name)}</b> ${row.found
          ? `found · rank ${row.rank} · ${row.distance_m} m away${row.likely_water ? ' · flat floor' : ''}`
          : `missed · nearest pin ${row.distance_m ?? '–'} m`}</li>`).join('')}</ul>`;
  } catch (error) {
    box.innerHTML = '';
  }
}

function drawBoundary() {
  if (state.boundaryLayer) map.removeLayer(state.boundaryLayer);
  const boundary = state.project && state.project.boundary;
  if (!boundary || boundary.length < 3) { state.boundaryLayer = null; return; }
  state.boundaryLayer = L.polygon(boundary.map(([x, y]) => [y, x]), {
    color: '#4c9be8', weight: 2, fill: false, dashArray: '6,4',
  }).addTo(map);
}

function drawLocalHillshade() {
  if (state.hillshadeOverlay) { map.removeLayer(state.hillshadeOverlay); state.hillshadeOverlay = null; }
  const bounds = state.project && state.project.dem_bounds;
  if (!bounds || !el('toggle-local-hillshade').checked) return;
  state.hillshadeOverlay = L.imageOverlay(
    `/api/projects/${state.projectId}/hillshade.png?t=${Date.now()}`,
    [[bounds.south, bounds.west], [bounds.north, bounds.east]],
    { opacity: 0.55, interactive: false },
  ).addTo(map);
  state.hillshadeOverlay.bringToBack();
}

/* -------------------------------------------------------------- markers --- */

function pinIcon(candidate, isCurrent) {
  const known = candidate.known_kind === 'confirmed_cave' ? 'known-cave'
    : candidate.known_kind === 'possible_cave' ? 'known-lead' : '';
  const mine = candidate.origin === 'manual' ? 'manual' : '';
  const hinted = candidate.origin === 'detector' && (candidate.water_mapped || candidate.likely_water
    || (candidate.road_m !== null && candidate.road_m !== undefined && candidate.road_m <= ROAD_HINT_M)) ? 'hinted' : '';
  const classes = ['pin', candidate.status, known, hinted, mine, candidate.field_result ? 'checked' : '',
    isCurrent ? 'current' : ''].join(' ');
  const label = candidate.priority ? `P${candidate.priority}` : '';
  return L.divIcon({
    className: '',
    html: `<div class="${classes}"></div>${label ? `<span class="pin-label">${label}</span>` : ''}`,
    iconSize: [14, 14],
    iconAnchor: [7, 7],
  });
}

function renderMarkers() {
  state.markers.forEach((marker) => map.removeLayer(marker));
  state.markers.clear();
  state.candidates.forEach((candidate, index) => {
    const marker = L.marker([candidate.lat, candidate.lon], {
      icon: pinIcon(candidate, index === state.index),
      title: `Lead ${candidate.local_id} · score ${fmt(candidate.score, 1)}`,
    }).addTo(map);
    marker.on('click', () => { state.index = index; renderReview(); focusCurrent(false); });
    state.markers.set(candidate.id, marker);
  });
}

function refreshMarker(candidate, isCurrent) {
  const marker = state.markers.get(candidate.id);
  if (marker) marker.setIcon(pinIcon(candidate, isCurrent));
}

let outlineLayer = null;
// Ground width (m) shown by both review pictures, so the terrain view and the aerial photo
// cover exactly the same spot: about four times the hollow's width, wider on request.
function chipSpan(candidate, wide = el('chip-wide') && el('chip-wide').checked) {
  const base = Math.min(600, Math.max(80, Math.round((candidate.width_m || 25) * 4)));
  return Math.round(wide ? Math.min(1200, base * 2.5) : base);
}

// Crosshair at the lead and its outline, drawn over the aerial photo in the same frame the
// server used (imagery_png: square of `span` metres centred on the lead).
function renderAerialMark(candidate, span) {
  const svg = el('aerial-mark');
  if (!svg) return;
  const halfLat = span / 2 / 111320;
  const halfLon = span / 2 / (111320 * Math.max(0.05, Math.cos(candidate.lat * Math.PI / 180)));
  const px = ([lon, lat]) => [
    (((lon - candidate.lon) / (2 * halfLon)) + 0.5) * 100,
    (0.5 - (lat - candidate.lat) / (2 * halfLat)) * 100,
  ];
  let outline = '';
  if (candidate.outline && candidate.outline.length >= 3) {
    const pts = candidate.outline.map((p) => px(p).map((v) => v.toFixed(2)).join(',')).join(' ');
    outline = `<polygon points="${pts}" class="mark-outline"/>`;
  }
  svg.innerHTML = `${outline}
    <line x1="50" y1="38" x2="50" y2="46" class="mark-cross"/><line x1="50" y1="54" x2="50" y2="62" class="mark-cross"/>
    <line x1="38" y1="50" x2="46" y2="50" class="mark-cross"/><line x1="54" y1="50" x2="62" y2="50" class="mark-cross"/>`;
}

function drawOutline(candidate) {
  if (outlineLayer) { map.removeLayer(outlineLayer); outlineLayer = null; }
  if (!candidate || !candidate.outline || candidate.outline.length < 3) return;
  outlineLayer = L.polygon(candidate.outline.map(([x, y]) => [y, x]), {
    color: '#e8477f', weight: 2, dashArray: '4,3', fillColor: '#e8477f', fillOpacity: 0.12, interactive: false,
  }).addTo(map);
}

function focusCurrent(zoom = true) {
  const candidate = state.candidates[state.index];
  if (!candidate) return;
  if (zoom) {
    map.setView([candidate.lat, candidate.lon], Math.max(map.getZoom(), 18), { animate: true });
  } else {
    map.panTo([candidate.lat, candidate.lon], { animate: true });
  }
  state.candidates.forEach((other, index) => refreshMarker(other, index === state.index));
}

/* --------------------------------------------------------------- review --- */

// Why the model scored this lead as it did: the measurements that moved it most.
async function renderWhy(candidate) {
  const box = el('m-why');
  if (!box) return;
  box.textContent = '';
  if (candidate.origin !== 'detector' || candidate.sinkhole_score == null) return;
  try {
    const why = await api(`/api/candidates/${candidate.id}/why`);
    if (state.candidates[state.index] !== candidate) return;  // moved on while loading
    const part = (label, items) => (items.length
      ? `<div><span class="k">${label}</span> ${items.map((r) => esc(r.text)).join(' · ')}</div>` : '');
    box.innerHTML = part('Raises the score:', why.for || []) + part('Lowers it:', why.against || []);
  } catch (error) {
    box.textContent = '';
  }
}

function renderRankNote() {
  const r = state.ranking || {};
  const note = el('rank-note');
  if (!note) return;
  if (r.tuned) {
    note.textContent = `Model tuned to your ${r.decisions} decisions`;
    note.title = 'Re-ranked from your accepts, rejects and field results on this property. Updates each time you open it.';
  } else if (r.decisions) {
    note.textContent = r.decisions < (r.needed || 40)
      ? `Model learns from your reviews: ${r.decisions}/${r.needed || 40}`
      : `Model checked against your ${r.decisions} decisions`;
    note.title = r.decisions < (r.needed || 40)
      ? 'After enough accepts and rejects, opening this property re-ranks it to match your calls.'
      : 'Your decisions did not yet improve on the shared model, so it is used as is.';
  } else {
    note.textContent = '';
    note.title = '';
  }
}

function renderCounters() {
  const summary = state.summary || {};
  el('counters').innerHTML =
    `<b>${summary.total || 0}</b> candidates · <b>${summary.accepted || 0}</b> accepted · ` +
    `<b>${summary.rejected || 0}</b> rejected · <b>${summary.unreviewed || 0}</b> to review · ` +
    `${summary.with_notes || 0} notes · ${summary.with_images || 0} photos`;
}

function renderReview() {
  const hasCandidates = state.candidates.length > 0;
  el('review-empty').classList.toggle('hidden', hasCandidates);
  el('review-card').classList.toggle('hidden', !hasCandidates);
  if (!hasCandidates) return;
  const candidate = state.candidates[state.index];
  el('cand-title').textContent = candidate.origin === 'import'
    ? (candidate.source_name || `Imported pin ${candidate.local_id}`)
    : candidate.origin === 'manual' ? `Your lead ${candidate.local_id}` : `Lead ${candidate.local_id}`;
  el('cand-flags').innerHTML = flagChips(candidate);
  const aerial = el('cand-aerial');
  aerial.parentElement.classList.remove('failed');
  aerial.onerror = () => aerial.parentElement.classList.add('failed');
  const span = chipSpan(candidate);
  aerial.src = `/api/candidates/${candidate.id}/aerial.jpg?span=${span}`;
  renderAerialMark(candidate, span);
  prefetchAerials();
  for (const button of el('field-buttons').children) {
    button.classList.toggle('on', button.dataset.result === candidate.field_result);
  }
  el('btn-promote').textContent = candidate.site_id ? 'Open cave record →' : 'Save as cave record →';
  renderFieldNav();
  drawOutline(candidate);
  el('cand-position').textContent = `${candidate.lat.toFixed(6)}, ${candidate.lon.toFixed(6)}`
    + (candidate.floor_elev_m ? ` · floor ${fmt(candidate.floor_elev_m, 0, ' m')}` : '');
  const chip = el('cand-status');
  chip.textContent = candidate.status + (candidate.priority ? ` · priority ${candidate.priority}` : '');
  chip.className = `statuschip ${candidate.status}`;

  el('m-depth').textContent = fmt(candidate.depth_m, 2, ' m');
  el('m-area').textContent = fmt(candidate.area_m2, 0, ' m²');
  el('m-width').textContent = fmt(candidate.width_m, 1, ' m');
  el('m-score').textContent = fmt(candidate.score, 1);
  el('m-sinkhole').textContent = fmt(candidate.sinkhole_score, 0);
  renderWhy(candidate);
  const parts = candidate.score_parts || {};
  el('m-parts').textContent = Object.keys(parts).length
    ? `score parts — ${Object.entries(parts).map(([k, v]) => `${k} ${v}`).join(', ')}`
    : '';

  for (const button of el('prio-buttons').children) {
    button.classList.toggle('on', Number(button.dataset.prio) === candidate.priority);
  }
  const terrainChip = el('cand-chip');
  if (state.project && state.project.has_dem) {
    terrainChip.src = `/api/candidates/${candidate.id}/terrain.png?span=${span}`;
    terrainChip.parentElement.classList.remove('hidden');
  } else {
    terrainChip.removeAttribute('src');
    terrainChip.parentElement.classList.add('hidden');
  }
  el('cand-notes').value = candidate.notes || '';
  const preview = el('cand-image-preview');
  if (candidate.image_path) {
    preview.innerHTML = `<img src="/uploads/${encodeURIComponent(candidate.image_path)}" alt="attached photo">`;
    preview.classList.remove('hidden');
  } else {
    preview.innerHTML = '';
    preview.classList.add('hidden');
  }
  el('review-progress').textContent = `${state.index + 1} of ${state.candidates.length}`;
  el('pane-review').scrollTop = 0;  // a new candidate always starts at the top
  state.candidates.forEach((other, index) => refreshMarker(other, index === state.index));
  highlightRow(candidate.id);
}

function flagChips(candidate) {
  const chips = [];
  if (candidate.known_kind === 'confirmed_cave') chips.push('<span class="flag good">Your pin: confirmed cave</span>');
  if (candidate.known_kind === 'possible_cave') {
    chips.push(`<span class="flag lead">Your pin: possible cave${candidate.source_rating ? ` · ${esc(candidate.source_rating)}` : ''}</span>`);
  }
  if (candidate.road_m !== null && candidate.road_m !== undefined && candidate.road_m <= ROAD_HINT_M) {
    chips.push(`<span class="flag warn">${Math.round(candidate.road_m)} m from ${esc(candidate.road_kind || '')} road · embankment?</span>`);
  }
  if (candidate.water_mapped) chips.push('<span class="flag water">Mapped water</span>');
  else if (candidate.likely_water) chips.push('<span class="flag water">Flat floor · water?</span>');
  if (candidate.field_result) chips.push(`<span class="flag field">Field: ${esc(FIELD_LABELS[candidate.field_result] || candidate.field_result)}</span>`);
  if (!chips.length && candidate.origin === 'detector') chips.push('<span class="flag quiet">No road or mapped water nearby</span>');
  return chips.join('');
}

function prefetchAerials() {
  for (let offset = 1; offset <= 3; offset += 1) {
    const next = state.candidates[(state.index + offset) % state.candidates.length];
    if (next && !next._prefetched) {
      next._prefetched = true;
      const img = new Image();
      img.src = `/api/candidates/${next.id}/aerial.jpg?span=${chipSpan(next)}`;
    }
  }
}

async function recordField(result) {
  const candidate = state.candidates[state.index];
  if (!candidate) return;
  const value = candidate.field_result === result ? null : result;
  try {
    const payload = await api(`/api/candidates/${candidate.id}/field`, {
      method: 'POST', body: JSON.stringify({ result: value }),
    });
    Object.assign(candidate, payload.candidate);
    state.summary = payload.summary;
    renderReview();
    renderList();
    renderKnownCheck();
  } catch (error) { banner(error.message, true); }
}

async function promote() {
  const candidate = state.candidates[state.index];
  if (!candidate) return;
  try {
    const payload = await api(`/api/candidates/${candidate.id}/promote`, { method: 'POST', body: '{}' });
    candidate.site_id = payload.site.id;
    location.hash = `#/caves/${payload.site.id}`;
  } catch (error) { banner(error.message, true); }
}

async function prepareField() {
  // Cache what a field day needs: every accepted lead's terrain and aerial chip,
  // the project data, and map tiles over the property, so it works with no signal.
  if (!state.projectId) return;
  const accepted = state.candidates.filter((c) => c.status === 'accepted');
  const urls = [`/api/projects/${state.projectId}`, `/api/projects/${state.projectId}/context`,
    `/api/projects/${state.projectId}/hillshade.png`];
  accepted.forEach((c) => {
    const span = chipSpan(c, false);
    urls.push(`/api/candidates/${c.id}/aerial.jpg?span=${span}`, `/api/candidates/${c.id}/terrain.png?span=${span}`);
  });
  const bbox = state.project && state.project.bbox;
  const tiles = bbox ? tileUrls(bbox, 12, 17) : [];
  let done = 0;
  const total = urls.length + tiles.length;
  busy(`Saving for offline… 0/${total}`);
  const bump = () => { done += 1; if (done % 10 === 0) busy(`Saving for offline… ${done}/${total}`); };
  const run = async (list, opts) => {
    for (let i = 0; i < list.length; i += 6) {
      await Promise.all(list.slice(i, i + 6).map((u) => fetch(u, opts).catch(() => null).then(bump)));
    }
  };
  try {
    await run(urls, {});
    await run(tiles, { mode: 'no-cors' });
    banner(`Saved for offline: ${accepted.length} accepted leads with photos, the property hillshade and ${tiles.length} map tiles. `
      + 'Open this page in the field with no signal and it will still work (installed app or same browser).');
  } finally { busy(null); }
}

function tileUrls(bbox, zMin, zMax) {
  const out = [];
  const lon2x = (lon, z) => Math.floor(((lon + 180) / 360) * 2 ** z);
  const lat2y = (lat, z) => Math.floor(((1 - Math.log(Math.tan((lat * Math.PI) / 180)
    + 1 / Math.cos((lat * Math.PI) / 180)) / Math.PI) / 2) * 2 ** z);
  for (let z = zMin; z <= zMax; z += 1) {
    const x0 = lon2x(bbox.west, z); const x1 = lon2x(bbox.east, z);
    const y0 = lat2y(bbox.north, z); const y1 = lat2y(bbox.south, z);
    if ((x1 - x0 + 1) * (y1 - y0 + 1) > 900) continue;  // keep a field pack bounded
    for (let x = x0; x <= x1; x += 1) {
      for (let y = y0; y <= y1; y += 1) {
        out.push(`https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/${z}/${y}/${x}`);
        if (z <= 16) out.push(`https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/${z}/${y}/${x}`);
      }
    }
  }
  return out;
}

async function bulkReject(filter) {
  if (!state.projectId) return;
  busy('Rejecting…');
  try {
    const payload = await api(`/api/projects/${state.projectId}/bulk-reject`, {
      method: 'POST', body: JSON.stringify({ filter }),
    });
    applyProject(payload);
    banner(`Rejected ${payload.bulk.rejected} unreviewed leads. You can still reopen any of them.`);
  } catch (error) { banner(error.message, true); } finally { busy(null); }
}

function renderBulkBar() {
  const open = state.candidates.filter((c) => c.status === 'unreviewed' && c.origin === 'detector');
  const roads = open.filter((c) => c.road_m !== null && c.road_m !== undefined && c.road_m <= ROAD_HINT_M).length;
  const water = open.filter((c) => c.water_mapped || c.likely_water).length;
  const low = open.filter((c) => (c.score || 0) < 40).length;
  el('bulk-bar').innerHTML = open.length ? `<span class="muted small">Clear obvious noise:</span>
    <button class="ghost small" data-bulk="road" ${roads ? '' : 'disabled'}>Near roads (${roads})</button>
    <button class="ghost small" data-bulk="water" ${water ? '' : 'disabled'}>Water (${water})</button>
    <button class="ghost small" data-bulk="below_score" ${low ? '' : 'disabled'}>Score &lt; 40 (${low})</button>` : '';
  el('bulk-bar').querySelectorAll('[data-bulk]').forEach((button) => {
    button.addEventListener('click', () => bulkReject(button.dataset.bulk));
  });
}

function step(delta) {
  if (!state.candidates.length) return;
  const count = state.candidates.length;
  let index = state.index;
  for (let attempt = 0; attempt < count; attempt += 1) {
    index = (index + delta + count) % count;
    if (!state.onlyUnreviewed || state.candidates[index].status === 'unreviewed') break;
  }
  state.index = index;
  renderReview();
  focusCurrent(true);
}

async function review(patch) {
  const candidate = state.candidates[state.index];
  if (!candidate) return;
  try {
    const payload = await api(`/api/candidates/${candidate.id}/review`, {
      method: 'POST',
      body: JSON.stringify(patch),
    });
    Object.assign(candidate, payload.candidate);
    state.summary = payload.summary;
    renderCounters();
    renderReview();
    renderList();
    renderAccepted();
    updateExportLinks();
  } catch (error) {
    banner(error.message, true);
  }
}

async function setPriority(priority) {
  await review({ priority, status: 'accepted' });
  if (el('only-unreviewed').checked) step(1);
}

async function uploadImage(file) {
  const candidate = state.candidates[state.index];
  if (!candidate || !file) return;
  const dataUrl = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
  busy('Saving image…');
  try {
    const payload = await api(`/api/candidates/${candidate.id}/image`, {
      method: 'POST',
      body: JSON.stringify({ filename: file.name, data_base64: String(dataUrl) }),
    });
    Object.assign(candidate, payload.candidate);
    state.summary = payload.summary;
    renderCounters();
    renderReview();
  } catch (error) {
    banner(error.message, true);
  } finally {
    busy(null);
  }
}

/* ----------------------------------------------------------------- list --- */

function sortedCandidates() {
  const rows = [...state.candidates];
  const sort = el('list-sort').value;
  const comparators = {
    score: (a, b) => (b.score || 0) - (a.score || 0),
    // Server order: model ranking with an occasional lower-ranked lead mixed in, so the model
    // also hears about leads it ranks low (cavemap.leads.tuning.explore_order).
    sinkhole: (a, b) => (a.model_rank ?? 1e9) - (b.model_rank ?? 1e9)
      || (b.sinkhole_score ?? -1) - (a.sinkhole_score ?? -1) || (b.score || 0) - (a.score || 0),
    priority: (a, b) => (a.priority || 9) - (b.priority || 9) || (b.score || 0) - (a.score || 0),
    depth: (a, b) => (b.depth_m || 0) - (a.depth_m || 0),
    unreviewed: (a, b) => {
      const rank = { unreviewed: 0, accepted: 1, rejected: 2 };
      return rank[a.status] - rank[b.status] || (b.score || 0) - (a.score || 0);
    },
    id: (a, b) => a.local_id - b.local_id,
  };
  rows.sort(comparators[sort] || comparators.score);
  const filter = el('list-filter').value;
  return filter === 'all' ? rows : rows.filter((row) => row.status === filter);
}

function hintIcons(candidate) {
  const bits = [];
  if (candidate.known_kind === 'confirmed_cave') bits.push('<i class="h-cave" title="your confirmed cave"></i>');
  if (candidate.known_kind === 'possible_cave') bits.push('<i class="h-lead" title="your possible cave"></i>');
  if (candidate.road_m !== null && candidate.road_m !== undefined && candidate.road_m <= ROAD_HINT_M) bits.push(`<i class="h-road" title="${Math.round(candidate.road_m)} m from road"></i>`);
  if (candidate.water_mapped || candidate.likely_water) bits.push('<i class="h-water" title="water"></i>');
  return bits.join('');
}

function renderList() {
  renderBulkBar();
  const body = document.querySelector('#cand-table tbody');
  body.innerHTML = '';
  for (const candidate of sortedCandidates()) {
    const row = document.createElement('tr');
    row.dataset.id = candidate.id;
    row.innerHTML = `
      <td>${candidate.local_id}</td>
      <td>${candidate.priority || '–'}</td>
      <td>${fmt(candidate.score, 1)}</td>
      <td>${fmt(candidate.sinkhole_score, 0)}</td>
      <td>${fmt(candidate.depth_m, 2)}</td>
      <td>${fmt(candidate.area_m2, 0)}</td>
      <td class="hints">${hintIcons(candidate)}</td>
      <td class="st-${candidate.status}">${candidate.status}</td>
      <td>${candidate.field_result ? esc(FIELD_LABELS[candidate.field_result]) : ''}</td>`;
    row.addEventListener('click', () => {
      const index = state.candidates.findIndex((item) => item.id === candidate.id);
      if (index >= 0) { state.index = index; renderReview(); focusCurrent(true); }
    });
    body.appendChild(row);
  }
  highlightRow(state.candidates[state.index] && state.candidates[state.index].id);
}

function highlightRow(candidateId) {
  document.querySelectorAll('#cand-table tbody tr').forEach((row) => {
    row.classList.toggle('current', Number(row.dataset.id) === Number(candidateId));
  });
}

function renderAccepted() {
  const accepted = state.candidates
    .filter((candidate) => candidate.status === 'accepted')
    .sort((a, b) => ((a.manual_rank ?? 1e9) - (b.manual_rank ?? 1e9))
      || (a.priority || 9) - (b.priority || 9) || (b.score || 0) - (a.score || 0));
  const list = el('accepted-list');
  list.innerHTML = accepted.length ? '' : '<li class="muted">Nothing accepted yet.</li>';
  for (const candidate of accepted) {
    const item = document.createElement('li');
    item.innerHTML = `<span class="rankbtns"><button class="ghost icon small" data-up title="Earlier">▲</button><button class="ghost icon small" data-down title="Later">▼</button></span>
      <strong>P${candidate.priority || '-'} · ${candidate.origin === 'import' ? esc(candidate.source_name || 'Imported pin') : `Lead ${candidate.local_id}`}</strong>
      <div class="meta">${candidate.lat.toFixed(5)}, ${candidate.lon.toFixed(5)} ·
      depth ${fmt(candidate.depth_m, 2, ' m')} · score ${fmt(candidate.score, 1)}
      ${candidate.image_path ? '· photo' : ''}</div>
      ${candidate.notes ? `<div class="meta">${esc(candidate.notes)}</div>` : ''}`;
    item.style.cursor = 'pointer';
    const move = async (delta, event) => {
      event.stopPropagation();
      const ids = accepted.map((c) => c.id);
      const i = ids.indexOf(candidate.id);
      const j = i + delta;
      if (j < 0 || j >= ids.length) return;
      [ids[i], ids[j]] = [ids[j], ids[i]];
      try {
        const payload = await api(`/api/projects/${state.projectId}/order`, { method: 'POST', body: JSON.stringify({ ids }) });
        applyProject(payload);
      } catch (error) { banner(error.message, true); }
    };
    item.querySelector('[data-up]').addEventListener('click', (e) => move(-1, e));
    item.querySelector('[data-down]').addEventListener('click', (e) => move(1, e));
    item.addEventListener('click', () => {
      const index = state.candidates.findIndex((item2) => item2.id === candidate.id);
      if (index >= 0) { state.index = index; renderReview(); focusCurrent(true); }
    });
    list.appendChild(item);
  }
}

function updateExportLinks() {
  if (!state.projectId) return;
  el('dl-gpx').href = `/api/projects/${state.projectId}/export.gpx?status=accepted`;
  el('dl-gpx-all').href = `/api/projects/${state.projectId}/export.gpx?status=all`;
  el('dl-geojson').href = `/api/projects/${state.projectId}/export.geojson?status=accepted`;
}

/* ------------------------------------------------------------ detection --- */

async function detect() {
  if (!state.projectId) return;
  busy('Requesting USGS 3DEP elevation and detecting depressions…');
  banner('');
  try {
    const payload = await api(`/api/projects/${state.projectId}/detect`, {
      method: 'POST',
      body: JSON.stringify({
        cell_m: Number(el('p-cell').value) || 3,
        min_depth_m: Number(el('p-depth').value) || 0.5,
        min_area_m2: Number(el('p-minarea').value) || 25,
        max_area_m2: Number(el('p-maxarea').value) || 40000,
        use_cached_dem: el('p-cached').checked,
      }),
    });
    state.index = 0;
    applyProject(payload);
    const detection = payload.detection || {};
    const notices = (detection.notices || []).join(' ');
    banner(`${detection.candidates} candidate depressions inside the boundary · DEM `
      + `${detection.dem_shape.join('×')} at ${detection.cell_m} m · relief `
      + `${fmt(detection.elevation.relief_m, 1, ' m')}. Leads for review, not confirmed caves. ${notices}`);
    await loadProjects();
    el('project-select').value = String(state.projectId);
  } catch (error) {
    banner(`Detection failed: ${error.message}`, true);
  } finally {
    busy(null);
  }
}

/* --------------------------------------------------------------- import --- */

async function importFile(file) {
  if (!file) return;
  const binary = /\.kmz$/i.test(file.name);
  const text = binary ? null : await file.text();
  const body = binary
    ? { filename: file.name, data_base64: await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      reader.readAsDataURL(file);
    }) }
    : { filename: file.name, text };
  busy('Importing…');
  try {
    if (!state.projectId) {
      // No project open: treat the file as a boundary and create one.
      const probe = await api('/api/projects/0/import', {
        method: 'POST', body: JSON.stringify(body),
      }).catch(async (error) => { throw error; });
      if (probe.kind === 'polygon') await createFromBoundary(probe.boundary, file.name);
      return;
    }
    const payload = await api(`/api/projects/${state.projectId}/import`, {
      method: 'POST', body: JSON.stringify(body),
    });
    if (payload.kind === 'polygon') {
      await createFromBoundary(payload.boundary, file.name);
    } else {
      applyProject(payload);
      banner(`Imported ${payload.imported.count} of your pins. Confirmed caves and possible caves keep their colour and rating; unrelated waypoints were left out.`);
      await loadProjects();
    }
  } catch (error) {
    banner(`Import failed: ${error.message}`, true);
  } finally {
    busy(null);
  }
}

async function createFromBoundary(boundary, filename) {
  const name = prompt('Name this property', `Imported – ${filename}`) || 'Imported property';
  const payload = await api('/api/projects', {
    method: 'POST', body: JSON.stringify({ name, boundary }),
  });
  await loadProjects();
  await openProject(payload.project.id);
  banner('Boundary imported. Press Find depressions to detect candidates.');
}

/* ----------------------------------------------------------------- wire --- */

function wire() {
  el('btn-draw').addEventListener('click', startDrawing);
  el('btn-finish').addEventListener('click', finishDrawing);
  el('btn-cancel-draw').addEventListener('click', () => { cancelDrawing(); banner(''); });
  el('btn-detect').addEventListener('click', detect);
  el('btn-new').addEventListener('click', startDrawing);
  el('btn-demo').addEventListener('click', async () => {
    busy('Loading demo property…');
    try {
      const payload = await api('/api/demo');
      state.index = 0;
      state.projectId = payload.project.id;
      applyProject(payload);
      await loadProjects();
      el('project-select').value = String(state.projectId);
      if (state.project.bbox) {
        map.fitBounds([[state.project.bbox.south, state.project.bbox.west],
          [state.project.bbox.north, state.project.bbox.east]], { padding: [30, 30] });
      }
      banner('DEMO DATA: sample Texas Hill Country property built from one public USGS 3DEP tile. '
        + 'Not a customer property and not a known cave location.');
    } catch (error) {
      banner(error.message, true);
    } finally {
      busy(null);
    }
  });
  el('project-select').addEventListener('change', (event) => {
    state.index = 0;
    openProject(Number(event.target.value)).catch((error) => banner(error.message, true));
  });
  el('file-import').addEventListener('change', (event) => {
    importFile(event.target.files[0]);
    event.target.value = '';
  });

  el('btn-reject').addEventListener('click', () => review({ status: 'rejected' })
    .then(() => { if (el('only-unreviewed').checked) step(1); }));
  el('btn-unset').addEventListener('click', () => review({ status: 'unreviewed', clear_priority: true }));
  el('btn-prev').addEventListener('click', () => step(-1));
  el('btn-next').addEventListener('click', () => step(1));
  el('btn-save-notes').addEventListener('click', () => review({ notes: el('cand-notes').value }));
  el('cand-notes').addEventListener('blur', () => {
    const candidate = state.candidates[state.index];
    if (candidate && (candidate.notes || '') !== el('cand-notes').value) {
      review({ notes: el('cand-notes').value });
    }
  });
  el('cand-image').addEventListener('change', (event) => {
    uploadImage(event.target.files[0]);
    event.target.value = '';
  });
  for (const button of el('prio-buttons').children) {
    button.addEventListener('click', () => setPriority(Number(button.dataset.prio)));
  }
  el('only-unreviewed').addEventListener('change', (event) => {
    state.onlyUnreviewed = event.target.checked;
  });
  el('toggle-context').addEventListener('change', toggleContextLayer);
  el('btn-locate').addEventListener('click', () => {
    if (!startLocating(onMyPosition)) banner('Location is not available in this browser.', true);
    el('btn-locate').classList.add('on');
    el('btn-nearest').classList.remove('hidden');
  });
  el('btn-nearest').addEventListener('click', nearestUnchecked);
  el('btn-field-pack').addEventListener('click', prepareField);
  el('btn-add-lead').addEventListener('click', () => {
    if (!state.projectId) { banner('Open a property first.', true); return; }
    banner('Click the map where you see a lead the detector missed.');
    map.getContainer().style.cursor = 'crosshair';
    map.once('click', async (event) => {
      map.getContainer().style.cursor = '';
      try {
        const payload = await api(`/api/projects/${state.projectId}/manual`, {
          method: 'POST', body: JSON.stringify({ lon: event.latlng.lng, lat: event.latlng.lat }),
        });
        applyProject(payload);
        const i = state.candidates.findIndex((c) => c.origin === 'manual'
          && Math.abs(c.lat - event.latlng.lat) < 1e-7 && Math.abs(c.lon - event.latlng.lng) < 1e-7);
        if (i >= 0) { state.index = i; renderReview(); }
        banner('Added as your own lead (priority 3). It counts as a detector miss in the results.');
      } catch (error) { banner(error.message, true); }
    });
  });
  el('btn-promote').addEventListener('click', () => {
    const candidate = state.candidates[state.index];
    if (candidate && candidate.site_id) location.hash = `#/caves/${candidate.site_id}`;
    else promote();
  });
  el('field-buttons').innerHTML = Object.entries(FIELD_LABELS)
    .map(([key, label]) => `<button class="ghost small" data-result="${key}">${label}</button>`).join('');
  for (const button of el('field-buttons').children) {
    button.addEventListener('click', () => recordField(button.dataset.result));
  }
  el('list-sort').addEventListener('change', renderList);
  el('list-filter').addEventListener('change', renderList);
  el('toggle-local-hillshade').addEventListener('change', drawLocalHillshade);
  el('chip-wide').addEventListener('change', renderReview);
  document.querySelectorAll('input[name=base]').forEach((radio) => {
    radio.addEventListener('change', () => setBase(radio.value));
  });
  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach((other) => other.classList.remove('active'));
      tab.classList.add('active');
      for (const name of ['review', 'list', 'export']) {
        el(`pane-${name}`).classList.toggle('hidden', name !== tab.dataset.tab);
      }
      if (tab.dataset.tab === 'export') { renderStats(); renderKnownCheck(); }
    });
  });

  document.addEventListener('keydown', (event) => {
    // Only a text field should swallow the review shortcuts. A checkbox or
    // button keeps focus after a click, and the keys must still work.
    const active = document.activeElement || document.body;
    const textTypes = ['text', 'number', 'search', 'email', 'url', 'tel', 'password'];
    const typing = active.tagName === 'TEXTAREA'
      || (active.tagName === 'INPUT' && textTypes.includes((active.type || 'text').toLowerCase()))
      || active.tagName === 'SELECT'
      || active.isContentEditable;
    if (typing) return;
    if (!document.getElementById('view-discover').classList.contains('on')) return;
    if (document.getElementById('modal') && !document.getElementById('modal').classList.contains('hidden')) return;
    if (event.key >= '1' && event.key <= '5') { setPriority(Number(event.key)); return; }
    const keys = {
      r: () => review({ status: 'rejected' }).then(() => { if (el('only-unreviewed').checked) step(1); }),
      u: () => review({ status: 'unreviewed', clear_priority: true }),
      ArrowLeft: () => step(-1),
      ArrowRight: () => step(1),
      Enter: () => step(1),
    };
    const action = keys[event.key] || keys[event.key.toLowerCase()];
    if (action) { event.preventDefault(); action(); }
  });
}

async function boot() {
  wire();
  try {
    state.config = await api('/api/config');
    buildBaseLayers();
    await loadProjects();
    if (state.projects.length) {
      await openProject(state.projects[0].id);
    } else {
      banner('Draw a property boundary, import one, or press Open demo data.');
    }
  } catch (error) {
    banner(`Startup failed: ${error.message}`, true);
  }
}

window.TerraDiscover = {
  map,
  state,
  shown() {
    setTimeout(() => {
      map.invalidateSize();
      if (state.project && state.project.bbox && !state.fittedOnce) {
        state.fittedOnce = true;
        map.fitBounds([[state.project.bbox.south, state.project.bbox.west],
          [state.project.bbox.north, state.project.bbox.east]], { padding: [30, 30] });
      }
    }, 40);
  },
  open: (id) => openProject(id),
};

boot();
