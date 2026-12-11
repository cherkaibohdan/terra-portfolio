/* Terra app shell: home, caves, trips, logbook, share. Discover lives in app.js.
   Plain JS, no build step. Uses api(), el(), esc(), fmt(), busy() from app.js. */

(() => {
  const T = {
    config: null,
    sites: [],
    cavesMap: null,
    cavesLayer: null,
    caveMap: null,
    tick: null,
    alertsTimer: null,
    lastAlertIds: '',
  };

  const KIND_LABEL = {
    cave: 'Cave', pit: 'Pit', sink: 'Sinkhole', spring: 'Spring', mine: 'Mine',
    tunnel: 'Tunnel', lead: 'Lead', other: 'Other',
  };
  const ACCESS_LABEL = {
    public: 'Public', permission: 'Landowner permission', permit: 'Permit required',
    restricted: 'Restricted', sensitive: 'Sensitive', closed: 'Closed',
  };
  const HAZARD_LABEL = {
    vertical: 'Vertical / rope', squeeze: 'Squeeze', water: 'Water', flooding: 'Flood risk',
    bad_air: 'Bad air', loose_rock: 'Loose rock', exposure: 'Exposure', wildlife: 'Wildlife',
    bats: 'Bats (seasonal)', cold: 'Cold', mud: 'Mud', dive: 'Sump / dive',
  };
  const STATE_LABEL = { planned: 'Planned', underground: 'Underground', out: 'Out', cancelled: 'Cancelled' };
  const GEAR_PRESETS = [
    'Helmet', 'Primary light', 'Backup light ×2', 'Spare batteries', 'SRT kit', 'Rope', 'Rigging kit',
    'Survey kit', 'Disto / phone LiDAR', 'First aid', 'Space blanket', 'Food & water', 'Wetsuit',
    'Knee pads', 'Gloves', 'Trash bag', 'Decon kit (WNS)',
  ];

  /* ------------------------------------------------------------ helpers -- */

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const len = (m) => (m === null || m === undefined || m === '' ? '–'
    : Number(m) >= 1000 ? `${(Number(m) / 1000).toFixed(2)} km` : `${Math.round(Number(m))} m`);
  const when = (iso, opts = {}) => {
    if (!iso) return '–';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '–';
    return date.toLocaleString(undefined, {
      month: 'short', day: 'numeric', hour: opts.time === false ? undefined : 'numeric',
      minute: opts.time === false ? undefined : '2-digit', year: opts.year ? 'numeric' : undefined,
    });
  };
  const hours = (h) => (h === null || h === undefined ? '–' : h < 1 ? `${Math.round(h * 60)} min` : `${h.toFixed(1)} h`);
  const toLocalInput = (iso) => {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };
  const fromLocalInput = (value) => (value ? new Date(value).toISOString() : null);
  const countdown = (minutes) => {
    if (minutes === null || minutes === undefined) return '';
    const abs = Math.abs(minutes);
    const text = abs >= 60 ? `${Math.floor(abs / 60)} h ${abs % 60} min` : `${abs} min`;
    return minutes < 0 ? `${text} overdue` : `${text} left`;
  };

  function toast(message, isError = false) {
    const node = el('toast');
    node.textContent = message;
    node.classList.toggle('error', isError);
    node.classList.remove('hidden');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => node.classList.add('hidden'), isError ? 6000 : 3200);
  }

  function readFile(file, asText = false) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      if (asText) reader.readAsText(file); else reader.readAsDataURL(file);
    });
  }

  // Phone photos are huge; shrink before upload so a cave page stays fast offline.
  async function shrinkImage(file, maxSide = 2000) {
    if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) return readFile(file);
    const url = URL.createObjectURL(file);
    try {
      const img = await new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = reject;
        image.src = url;
      });
      const scale = Math.min(1, maxSide / Math.max(img.width, img.height));
      if (scale === 1 && file.size < 1.5e6) return readFile(file);
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL('image/jpeg', 0.86);
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  function openModal(html, onReady) {
    el('modal-box').innerHTML = html;
    el('modal').classList.remove('hidden');
    $$('[data-close]', el('modal-box')).forEach((b) => b.addEventListener('click', closeModal));
    if (onReady) onReady(el('modal-box'));
    const first = $('input:not([type=hidden]), textarea, select', el('modal-box'));
    if (first) setTimeout(() => first.focus(), 30);
  }
  function closeModal() { el('modal').classList.add('hidden'); el('modal-box').innerHTML = ''; el('modal-box').classList.remove('wide'); }
  el('modal').addEventListener('click', (event) => { if (event.target === el('modal')) closeModal(); });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !el('modal').classList.contains('hidden')) closeModal();
  });

  function formData(form) {
    const data = {};
    for (const field of form.elements) {
      if (!field.name) continue;
      if (field.type === 'checkbox' && field.dataset.list) {
        data[field.dataset.list] = data[field.dataset.list] || [];
        if (field.checked) data[field.dataset.list].push(field.value);
      } else if (field.type === 'checkbox') {
        data[field.name] = field.checked;
      } else {
        data[field.name] = field.value;
      }
    }
    return data;
  }

  const badge = (access) => `<span class="badge acc-${access}">${esc(ACCESS_LABEL[access] || access)}</span>`;
  const kindTag = (kind) => `<span class="badge kind">${esc(KIND_LABEL[kind] || kind)}</span>`;
  const hazardChips = (list) => (list || []).map((h) => `<span class="hz">${esc(HAZARD_LABEL[h] || h)}</span>`).join('');

  function baseTiles(kind = 'topo') {
    if (kind === 'imagery') {
      return L.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}',
        { attribution: 'USGS imagery', maxNativeZoom: 16, maxZoom: 19 });
    }
    return L.tileLayer('https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}',
      { attribution: 'USGS The National Map', maxNativeZoom: 16, maxZoom: 19 });
  }

  function caveIcon(site) {
    return L.divIcon({
      className: '',
      html: `<div class="cavepin acc-${site.access} k-${site.kind}">${site.favorite ? '★' : ''}</div>`,
      iconSize: [22, 22], iconAnchor: [11, 11],
    });
  }

  /* ------------------------------------------------------------- router -- */

  const routes = {
    home: renderHome,
    caves: renderCaves,
    cave: renderCave,
    trips: renderTrips,
    trip: renderTrip,
    discover: () => window.TerraDiscover && window.TerraDiscover.shown(),
    logbook: renderLogbook,
    share: renderShare,
  };

  function parseHash() {
    const parts = (location.hash || '#/home').replace(/^#\/?/, '').split('/');
    let view = parts[0] || 'home';
    let id = parts[1] ? Number(parts[1]) : null;
    if (view === 'caves' && id) view = 'cave';
    if (view === 'trips' && id) view = 'trip';
    return { view, id, extra: parts[2] };
  }

  async function navigate() {
    const { view, id, extra } = parseHash();
    if (!routes[view]) { location.hash = '#/home'; return; }
    clearInterval(T.tick);
    $$('.view').forEach((section) => section.classList.toggle('on', section.dataset.view === view));
    const nav = view === 'cave' ? 'caves' : view === 'trip' ? 'trips' : view;
    $$('[data-nav]').forEach((link) => link.classList.toggle('active', link.dataset.nav === nav));
    document.body.dataset.view = view;
    try {
      await routes[view](id, extra);
    } catch (error) {
      toast(error.message, true);
    }
    if (view !== 'discover') window.scrollTo(0, 0);
  }

  /* --------------------------------------------------------------- home -- */

  async function renderHome() {
    const data = await api('/api/dashboard');
    const book = data.logbook;
    const hour = new Date().getHours();
    const greeting = hour < 5 ? 'Late night' : hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening';
    const view = el('view-home');
    view.innerHTML = `
      <header class="hero">
        <div>
          <p class="eyebrow">${new Date().toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })}</p>
          <h1>${greeting}.</h1>
          <p class="muted">${data.underground.length
            ? `<b class="pink">${data.underground.length} team${data.underground.length > 1 ? 's' : ''} underground.</b> Call-out times are being watched.`
            : 'Nobody underground. Plan the next one, or go hunting for new passage.'}</p>
        </div>
        <div class="heroactions">
          <button class="primary" data-act="trip"><svg><use href="#i-trip"/></svg>Plan a trip</button>
          <button class="ghost" data-act="find">◎ Mark a find here</button>
          <button class="ghost" data-act="cave"><svg><use href="#i-plus"/></svg>Add a cave</button>
          <a class="ghost button" href="#/discover"><svg><use href="#i-discover"/></svg>Find leads</a>
        </div>
      </header>

      ${data.underground.map(tripLiveCard).join('')}

      <div class="tiles">
        <div class="tile"><b>${data.sites}</b><span>caves in your book</span></div>
        <div class="tile"><b>${book.trips}</b><span>trips logged</span></div>
        <div class="tile"><b>${hours(book.hours_underground)}</b><span>underground</span></div>
        <div class="tile"><b>${len(book.surveyed_m)}</b><span>surveyed</span></div>
      </div>

      <div class="grid2">
        <section class="card">
          <div class="cardtitle"><h2>Recent caves</h2><a href="#/caves" class="muted small">All caves →</a></div>
          ${data.recent_sites.length ? `<div class="cavecards">${data.recent_sites.map(caveCard).join('')}</div>`
            : emptyState('Your cave book is empty', 'Add caves you know, import a cave pack from a friend, or promote a LiDAR lead after a field check.', '<button class="primary small" data-act="cave">Add your first cave</button> <button class="ghost small" data-act="sample">Load sample caves</button>')}
        </section>
        <section class="card">
          <div class="cardtitle"><h2>Upcoming trips</h2><a href="#/trips" class="muted small">All trips →</a></div>
          ${data.upcoming.length ? `<ul class="triplist">${data.upcoming.map(tripRow).join('')}</ul>`
            : emptyState('No trips planned', 'Plan a trip with a call-out time. If you are not out by then, Terra raises the alarm for your surface contact.', '<button class="primary small" data-act="trip">Plan a trip</button>')}
          ${data.recent_trips.length ? `<h3>Recently</h3><ul class="triplist">${data.recent_trips.map(tripRow).join('')}</ul>` : ''}
        </section>
      </div>

      <section class="card">
        <div class="cardtitle"><h2>Discover · LiDAR lead review</h2><a href="#/discover" class="muted small">Open →</a></div>
        ${data.projects.length ? `<div class="projects">${data.projects.map((p) => {
          const done = p.accepted + p.rejected;
          const pct = p.total ? Math.round((done / p.total) * 100) : 0;
          return `<a class="project" href="#/discover" data-project="${p.id}">
            <div><b>${esc(p.name)}</b>${p.is_demo ? ' <span class="badge kind">demo</span>' : ''}</div>
            <div class="bar"><i style="width:${pct}%"></i></div>
            <div class="muted small">${done}/${p.total} reviewed · ${p.accepted} worth a look</div></a>`;
        }).join('')}</div>`
          : emptyState('Find new cave entrances from the air', 'Draw a property, and Terra scans public USGS bare-earth LiDAR for closed depressions, flags roads and ponds, and gives you a review queue you can take to the field in Gaia.', '<a class="primary small button" href="#/discover" data-demo>Try it on demo data</a>')}
      </section>`;
    bindCommon(view);
    floodBadges(view);
    $$('[data-demo]', view).forEach((link) => link.addEventListener('click', () => {
      setTimeout(() => el('btn-demo').click(), 80);
    }));
    $$('[data-project]', view).forEach((link) => link.addEventListener('click', () => {
      setTimeout(() => window.TerraDiscover.open(Number(link.dataset.project)), 50);
    }));
    startTick(view);
  }

  // Upcoming trips within 3 days to flood-prone caves get the forecast's flood-watch level.
  async function floodBadges(root) {
    const soon = $$('[data-trip-site]', root).filter((li) => {
      if (!li.dataset.tripSite) return false;
      const start = new Date(li.dataset.tripStart);
      return start - new Date() < 3 * 86400e3;
    });
    const bySite = new Map();
    for (const li of soon) {
      const id = li.dataset.tripSite;
      if (!bySite.has(id)) bySite.set(id, api(`/api/sites/${id}/weather`).catch(() => null));
      const w = await bySite.get(id);
      if (!w || !w.available || !w.flood_prone || w.flood_level === 'low') continue;
      const a = li.querySelector('a');
      a.insertAdjacentHTML('beforeend', `<span class="floodchip ${w.flood_level}" title="${esc(w.advice)}">Flood watch ${w.flood_level}</span>`);
    }
  }

  function emptyState(title, text, action = '') {
    return `<div class="emptystate"><h3>${title}</h3><p class="muted">${text}</p>${action}</div>`;
  }

  function coverStyle(site) {
    if (site.cover) return `style="background-image:url('/media/${encodeURIComponent(site.cover)}')"`;
    if (site.survey_count) return `style="background:#0f1418 url('/api/sites/${site.id}/thumb.svg') center/contain no-repeat"`;
    return '';
  }

  function caveCard(site) {
    return `<a class="cavecard" href="#/caves/${site.id}">
      <div class="cover" ${coverStyle(site)}>
        ${site.cover || site.survey_count ? '' : `<svg><use href="#i-cave"/></svg>`}
        ${site.favorite ? '<span class="fav">★</span>' : ''}
      </div>
      <div class="cavecardbody">
        <b>${esc(site.name)}</b>
        <div class="muted small">${esc(KIND_LABEL[site.kind] || site.kind)}${site.region ? ` · ${esc(site.region)}` : ''}</div>
        <div class="small">${site.length_m ? len(site.length_m) : ''}${site.length_m && site.depth_m ? ' · ' : ''}${site.depth_m ? `${Math.round(site.depth_m)} m deep` : ''}</div>
      </div></a>`;
  }

  function tripRow(trip) {
    return `<li data-trip-site="${trip.state === 'planned' && trip.site_id ? trip.site_id : ''}" data-trip-start="${trip.planned_start || ''}"><a href="#/trips/${trip.id}">
      <span class="dot st-${trip.state}"></span>
      <span class="grow"><b>${esc(trip.title)}</b><span class="muted small"> ${trip.site_name ? `· ${esc(trip.site_name)}` : ''}</span></span>
      <span class="muted small">${trip.state === 'out' ? `${when(trip.exited_at, { time: false })} · ${hours(trip.duration_h)}`
        : when(trip.planned_start)}</span></a></li>`;
  }

  function tripLiveCard(trip) {
    const late = trip.overdue;
    return `<section class="live ${late ? 'late' : trip.callout_soon ? 'soon' : ''}" data-trip-live="${trip.id}">
      <div class="liveleft">
        <p class="eyebrow">${late ? 'Call-out passed' : 'Underground now'}</p>
        <h2>${esc(trip.title)}${trip.site_name ? ` <span class="muted">· ${esc(trip.site_name)}</span>` : ''}</h2>
        <p class="muted small">In since ${when(trip.entered_at)} · ${esc(trip.team.join(', ') || 'team not listed')}${trip.surface_contact ? ` · surface: ${esc(trip.surface_contact)}` : ''}</p>
      </div>
      <div class="liveclock"><b data-countdown="${trip.callout_at || ''}">${countdown(trip.minutes_to_callout)}</b>
        <span class="muted small">call-out ${when(trip.callout_at)}</span></div>
      <div class="liveactions">
        <button class="primary" data-out="${trip.id}">Everyone is out</button>
        <a class="ghost button" href="#/trips/${trip.id}">Open</a>
      </div></section>`;
  }

  function startTick(root) {
    clearInterval(T.tick);
    const update = () => {
      $$('[data-countdown]', root).forEach((node) => {
        if (!node.dataset.countdown) return;
        const minutes = Math.floor((new Date(node.dataset.countdown) - new Date()) / 60000);
        node.textContent = countdown(minutes);
        const card = node.closest('.live');
        if (card) {
          card.classList.toggle('late', minutes < 0);
          card.classList.toggle('soon', minutes >= 0 && minutes <= 60);
        }
      });
    };
    update();
    T.tick = setInterval(update, 15000);
  }

  function bindCommon(root) {
    $$('[data-act=trip]', root).forEach((b) => b.addEventListener('click', () => tripForm()));
    $$('[data-act=cave]', root).forEach((b) => b.addEventListener('click', () => caveForm()));
    $$('[data-act=find]', root).forEach((b) => b.addEventListener('click', markFind));
    $$('[data-out]', root).forEach((b) => b.addEventListener('click', () => setTripState(Number(b.dataset.out), 'out')));
    $$('[data-act=sample]', root).forEach((b) => b.addEventListener('click', async () => {
      busy('Adding fictional sample caves…');
      try {
        await api('/api/sample-book', { method: 'POST', body: '{}' });
        toast('Sample caves added — all fictional, safe to delete');
        navigate();
      } catch (error) { toast(error.message, true); } finally { busy(null); }
    }));
  }

  /* -------------------------------------------------------------- caves -- */

  async function loadSites() {
    const q = el('cave-search').value.trim();
    const params = new URLSearchParams({ q, kind: el('cave-kind').value, access: el('cave-access').value });
    const data = await api(`/api/sites?${params}`);
    T.sites = data.sites;
    return T.sites;
  }

  async function renderCaves() {
    const sites = await loadSites();
    el('caves-count').textContent = `${sites.length} cave${sites.length === 1 ? '' : 's'}${el('cave-search').value ? ' matching' : ''}`;
    el('cave-list').innerHTML = sites.length ? sites.map((site) => `
      <a class="caverow" href="#/caves/${site.id}" data-site="${site.id}">
        <div class="thumb" ${coverStyle(site)}>${site.cover || site.survey_count ? '' : '<svg><use href="#i-cave"/></svg>'}</div>
        <div class="grow">
          <div class="rowtitle"><b>${esc(site.name)}</b>${site.favorite ? ' <span class="pink">★</span>' : ''}</div>
          <div class="muted small">${esc(KIND_LABEL[site.kind])}${site.region ? ` · ${esc(site.region)}` : ''}
            ${site.length_m ? ` · ${len(site.length_m)}` : ''}${site.depth_m ? ` · ${Math.round(site.depth_m)} m deep` : ''}</div>
          <div class="rowbadges">${badge(site.access)}${hazardChips(site.hazards.slice(0, 3))}</div>
        </div>
        <div class="muted small right">${site.trip_count ? `${site.trip_count} trip${site.trip_count > 1 ? 's' : ''}` : ''}
          ${site.last_visit ? `<br>${when(site.last_visit, { time: false })}` : ''}</div>
      </a>`).join('')
      : emptyState(el('cave-search').value ? 'No caves match' : 'No caves yet',
        'Add a cave by hand, import a cave pack (Share → Import), or save a LiDAR lead as a cave after you check it.',
        '<button class="primary small" data-act="cave">Add a cave</button> <button class="ghost small" data-act="sample">Load sample caves</button>');
    bindCommon(el('cave-list'));

    if (!T.cavesMap) {
      T.cavesMap = L.map('caves-map', { zoomControl: true }).setView([37.5, -92], 4);
      baseTiles('topo').addTo(T.cavesMap);
      T.cavesLayer = L.layerGroup().addTo(T.cavesMap);
    }
    setTimeout(() => T.cavesMap.invalidateSize(), 30);
    T.cavesLayer.clearLayers();
    const points = [];
    sites.filter((s) => s.lat !== null && s.lon !== null).forEach((site) => {
      const marker = L.marker([site.lat, site.lon], { icon: caveIcon(site), title: site.name });
      marker.bindTooltip(`<b>${esc(site.name)}</b><br>${esc(KIND_LABEL[site.kind])} · ${esc(ACCESS_LABEL[site.access])}`);
      marker.on('click', () => { location.hash = `#/caves/${site.id}`; });
      marker.addTo(T.cavesLayer);
      points.push([site.lat, site.lon]);
    });
    if (points.length === 1) T.cavesMap.setView(points[0], 13);
    else if (points.length > 1) T.cavesMap.fitBounds(points, { padding: [40, 40], maxZoom: 14 });
  }

  /* Ridgewalking: found a hole? One tap saves it where you stand, with a photo. */
  function markFind() {
    openModal(`<form class="form" id="find-form">
      <div class="modalhead"><h2>Mark a find</h2><button type="button" class="ghost icon" data-close>✕</button></div>
      <div class="wide findloc" id="find-loc"><span class="spinner sm"></span> Getting your position… stand at the entrance.</div>
      <label>Name<input name="name" value="Find ${new Date().toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} ${new Date().toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}"></label>
      <label>What is it<select name="kind"><option value="lead">Lead / hole</option><option value="sink">Sinkhole</option><option value="pit">Pit</option><option value="cave">Cave entrance</option><option value="spring">Spring / resurgence</option></select></label>
      <label class="wide">Notes<textarea name="description" rows="2" placeholder="Airflow? Size? Diggable?"></textarea></label>
      <label class="wide check"><input type="checkbox" name="airflow" value="1"> Felt airflow</label>
      <label class="filebtn ghost wide">📷 Add photo<input type="file" id="find-photo" accept="image/*" capture="environment" hidden></label>
      <div class="wide muted small" id="find-photo-name"></div>
      <input type="hidden" name="lat"><input type="hidden" name="lon"><input type="hidden" name="elevation_m">
      <div class="wide modalfoot"><button type="button" class="ghost" data-close>Cancel</button><button class="primary" type="submit" id="find-save" disabled>Save find</button></div>
    </form>`, (box) => {
      let photo = null;
      const f = $('#find-form', box);
      $('#find-photo', box).addEventListener('change', (e) => { photo = e.target.files[0] || null; $('#find-photo-name', box).textContent = photo ? photo.name : ''; });
      const best = { acc: Infinity };
      const done = (coords) => {
        if (coords.accuracy >= best.acc) return;
        best.acc = coords.accuracy;
        f.lat.value = coords.latitude.toFixed(6);
        f.lon.value = coords.longitude.toFixed(6);
        if (coords.altitude) f.elevation_m.value = Math.round(coords.altitude);
        $('#find-loc', box).innerHTML = `<b>${coords.latitude.toFixed(5)}, ${coords.longitude.toFixed(5)}</b> · ±${Math.round(coords.accuracy)} m ${coords.accuracy > 25 ? '<span class="muted">(waiting for a better fix…)</span>' : '✓'}`;
        $('#find-save', box).disabled = false;
      };
      if (!navigator.geolocation) $('#find-loc', box).textContent = 'Location is not available on this device. Use Add a cave and type coordinates.';
      else {
        const watch = navigator.geolocation.watchPosition((pos) => done(pos.coords),
          (err) => { $('#find-loc', box).textContent = `Location failed: ${err.message}`; },
          { enableHighAccuracy: true, timeout: 30000, maximumAge: 0 });
        const stop = () => navigator.geolocation.clearWatch(watch);
        $$('[data-close]', box).forEach((b) => b.addEventListener('click', stop));
        f.addEventListener('submit', stop);
      }
      f.addEventListener('submit', async (event) => {
        event.preventDefault();
        const data = formData(f);
        const airflow = data.airflow; delete data.airflow;
        data.tags = ['find'].concat(airflow ? ['airflow'] : []);
        data.access = 'permission';
        try {
          const site = await api('/api/sites', { method: 'POST', body: JSON.stringify(data) });
          if (photo) {
            await api(`/api/sites/${site.id}/media`, { method: 'POST', body: JSON.stringify({ filename: photo.name, data_base64: await shrinkImage(photo), caption: 'At discovery' }) });
          }
          closeModal();
          toast('Find saved. Nice.');
          location.hash = `#/caves/${site.id}`;
        } catch (error) { toast(error.message, true); }
      });
    });
  }

  function caveForm(site = null, preset = {}) {
    const s = site || { kind: 'cave', access: 'permission', hazards: [], tags: [], survey_state: 'unsurveyed', ...preset };
    const options = (values, labels, current) => values.map((v) => `<option value="${v}" ${v === current ? 'selected' : ''}>${esc(labels[v] || v)}</option>`).join('');
    openModal(`
      <form id="cave-form" class="form">
        <div class="modalhead"><h2>${site ? 'Edit cave' : 'New cave'}</h2><button type="button" class="ghost icon" data-close>✕</button></div>
        <label class="wide">Name<input name="name" required value="${esc(s.name || '')}" placeholder="e.g. Honey Creek Cave"></label>
        <label>Kind<select name="kind">${options(T.config.site_kinds, KIND_LABEL, s.kind)}</select></label>
        <label>Access<select name="access">${options(T.config.access_levels, ACCESS_LABEL, s.access)}</select></label>
        <label>Latitude<input name="lat" inputmode="decimal" value="${s.lat ?? ''}" placeholder="30.2072"></label>
        <label>Longitude<input name="lon" inputmode="decimal" value="${s.lon ?? ''}" placeholder="-98.3000"></label>
        <div class="wide row tight"><button type="button" class="ghost small" id="use-location">Use my location</button>
          <span class="muted small">Or paste “lat, lon” into Latitude.</span></div>
        <label>Region<input name="region" value="${esc(s.region || '')}" placeholder="County, karst area…"></label>
        <label>Entrance elevation (m)<input name="elevation_m" inputmode="decimal" value="${s.elevation_m ?? ''}"></label>
        <label>Surveyed length (m)<input name="length_m" inputmode="decimal" value="${s.length_m ?? ''}"></label>
        <label>Depth (m)<input name="depth_m" inputmode="decimal" value="${s.depth_m ?? ''}"></label>
        <label>Survey<select name="survey_state">${options(['unsurveyed', 'partial', 'surveyed'], { unsurveyed: 'Not surveyed', partial: 'Partly surveyed', surveyed: 'Surveyed' }, s.survey_state)}</select></label>
        <label>Tags<input name="tags" value="${esc((s.tags || []).join(', '))}" placeholder="vertical, project cave"></label>
        <fieldset class="wide"><legend>Hazards</legend><div class="checkgrid">
          ${T.config.hazards.map((h) => `<label class="check"><input type="checkbox" name="hz" data-list="hazards" value="${h}" ${s.hazards.includes(h) ? 'checked' : ''}>${esc(HAZARD_LABEL[h] || h)}</label>`).join('')}
        </div></fieldset>
        <label class="wide">Description<textarea name="description" rows="3" placeholder="What the cave is like, highlights, history">${esc(s.description || '')}</textarea></label>
        <label class="wide">Getting there &amp; entrance<textarea name="entrance_notes" rows="2" placeholder="Parking, approach, how to find the entrance">${esc(s.entrance_notes || '')}</textarea></label>
        <label>Access notes<textarea name="access_notes" rows="2" placeholder="Who to ask, gate, seasonal closures">${esc(s.access_notes || '')}</textarea></label>
        <label>Owner / manager contact<textarea name="owner_contact" rows="2">${esc(s.owner_contact || '')}</textarea></label>
        <label>Gear<textarea name="gear" rows="2" placeholder="What to bring">${esc(s.gear || '')}</textarea></label>
        <label>Rigging<textarea name="rigging" rows="2" placeholder="Pitch lengths, anchors, rope needed">${esc(s.rigging || '')}</textarea></label>
        <div class="wide modalfoot"><button type="button" class="ghost" data-close>Cancel</button><button class="primary" type="submit">${site ? 'Save' : 'Add cave'}</button></div>
      </form>`, (box) => {
      $('#use-location', box).addEventListener('click', () => {
        if (!navigator.geolocation) { toast('Location is not available on this device', true); return; }
        navigator.geolocation.getCurrentPosition((pos) => {
          box.querySelector('[name=lat]').value = pos.coords.latitude.toFixed(6);
          box.querySelector('[name=lon]').value = pos.coords.longitude.toFixed(6);
          if (pos.coords.altitude) box.querySelector('[name=elevation_m]').value = Math.round(pos.coords.altitude);
        }, (err) => toast(`Location failed: ${err.message}`, true), { enableHighAccuracy: true, timeout: 15000 });
      });
      box.querySelector('[name=lat]').addEventListener('change', (event) => {
        const match = event.target.value.match(/(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)/);
        if (match) { event.target.value = match[1]; box.querySelector('[name=lon]').value = match[2]; }
      });
      $('#cave-form', box).addEventListener('submit', async (event) => {
        event.preventDefault();
        const data = formData(event.target);
        delete data.hz;
        data.hazards = data.hazards || [];
        try {
          const saved = site
            ? await api(`/api/sites/${site.id}`, { method: 'POST', body: JSON.stringify(data) })
            : await api('/api/sites', { method: 'POST', body: JSON.stringify(data) });
          closeModal();
          toast(site ? 'Saved' : 'Cave added');
          if (location.hash === `#/caves/${saved.id}`) navigate(); else location.hash = `#/caves/${saved.id}`;
        } catch (error) { toast(error.message, true); }
      });
    });
  }

  /* --------------------------------------------------------- cave detail -- */

  async function renderCave(id) {
    const site = await api(`/api/sites/${id}`);
    const view = el('view-cave');
    const hasLoc = site.lat !== null && site.lon !== null;
    const lastTrip = site.trips.find((t) => t.state === 'out');
    view.innerHTML = `
      <a class="back" href="#/caves">← Caves</a>
      <header class="cavehead">
        <div>
          <div class="rowbadges">${kindTag(site.kind)}${badge(site.access)}${site.tags.map((t) => `<span class="badge tag">${esc(t)}</span>`).join('')}</div>
          <h1>${esc(site.name)} <button class="star ${site.favorite ? 'on' : ''}" id="fav" title="Favourite"><svg><use href="#i-star"/></svg></button></h1>
          <p class="muted">${esc(site.region || '')}</p>
        </div>
        <div class="headactions">
          <button class="primary" id="plan-here"><svg><use href="#i-trip"/></svg>Plan trip</button>
          <button class="ghost" id="edit-cave">Edit</button>
          <button class="ghost" id="print-cave">Print sheet</button>
          <a class="ghost button" href="/api/share/caves.geojson?ids=${site.id}&precision=0" download>Export</a>
          <button class="ghost danger" id="delete-cave">Delete</button>
        </div>
      </header>

      <div class="tiles">
        <div class="tile"><b>${len(site.length_m)}</b><span>surveyed length</span></div>
        <div class="tile"><b>${site.depth_m ? `${Math.round(site.depth_m)} m` : '–'}</b><span>depth</span></div>
        <div class="tile"><b>${site.trips.filter((t) => t.state === 'out').length}</b><span>trips logged</span></div>
        <div class="tile"><b>${lastTrip ? when(lastTrip.exited_at, { time: false, year: true }) : '–'}</b><span>last visit</span></div>
      </div>

      ${site.hazards.length ? `<div class="hazardbar"><svg><use href="#i-alert"/></svg><span>Hazards:</span>${hazardChips(site.hazards)}</div>` : ''}

      <div class="grid2">
        <div>
          <section class="card prose">
            <h2>About</h2>
            ${site.description ? `<p>${esc(site.description).replace(/\n/g, '<br>')}</p>` : '<p class="muted">No description yet.</p>'}
            ${site.entrance_notes ? `<h3>Getting there</h3><p>${esc(site.entrance_notes).replace(/\n/g, '<br>')}</p>` : ''}
            <h3>Access</h3><p>${badge(site.access)} ${esc(site.access_notes || '')}</p>
            ${site.owner_contact ? `<p class="muted small">Contact: ${esc(site.owner_contact)}</p>` : ''}
            ${site.gear ? `<h3>Gear</h3><p>${esc(site.gear).replace(/\n/g, '<br>')}</p>` : ''}
            ${site.rigging ? `<h3>Rigging</h3><p>${esc(site.rigging).replace(/\n/g, '<br>')}</p>` : ''}
          </section>
          <section class="card">
            <div class="cardtitle"><h2>Trips here</h2><button class="ghost small" id="plan-here-2">Plan trip</button></div>
            ${site.trips.length ? `<ul class="triplist">${site.trips.map(tripRow).join('')}</ul>` : '<p class="muted">No trips yet.</p>'}
          </section>
        </div>
        <div>
          <section class="card mapcard">
            ${hasLoc ? `<div id="cave-map" class="leafmap small"></div>
              <div class="coords"><code>${site.lat.toFixed(6)}, ${site.lon.toFixed(6)}</code>${site.elevation_m ? ` · ${Math.round(site.elevation_m)} m` : ''}
                <button class="ghost small" id="copy-coords">Copy</button>
                <a class="ghost small button" target="_blank" rel="noopener" href="https://www.google.com/maps/dir/?api=1&destination=${site.lat},${site.lon}">Directions</a>
                <label class="checkline small"><input type="checkbox" id="cave-imagery"> aerial</label></div>
              <div class="coords"><button class="ghost small" id="cave-locate">◎ How far am I?</button>
                <span id="cave-nav" class="muted small"></span><span class="grow"></span>
                <button class="ghost small" id="cave-offline">Save for offline</button></div>`
              : `<div class="emptystate"><h3>No location</h3><p class="muted">Add coordinates to see the cave on the map and overlay its survey.</p></div>`}
          </section>
          ${hasLoc ? '<section class="card" id="weather-card"><div class="cardtitle"><h2>Weather &amp; flood watch</h2></div><p class="muted small">Loading forecast…</p></section>' : ''}
          ${site.lead ? `<section class="card"><h2>From a LiDAR lead</h2><p class="muted small">Depression ${fmt(site.lead.depth_m, 1, ' m')} deep,
            ${fmt(site.lead.area_m2, 0, ' m²')} · score ${fmt(site.lead.score, 0)}${site.lead.field_result ? ` · field check: ${esc(site.lead.field_result.replace(/_/g, ' '))}` : ''}.</p>
            <a class="ghost small button" href="#/discover">Open in Discover</a></section>` : ''}
        </div>
      </div>

      <section class="card" id="survey-card">
        <div class="cardtitle"><h2>Survey</h2>
          <div class="row tight"><button class="primary small" id="survey-entry">Enter survey book</button>
          <label class="filebtn ghost small">Import .svx / .dat / .csv<input type="file" id="survey-file" accept=".svx,.dat,.csv,.txt" hidden></label></div></div>
        ${site.surveys.length ? surveyBlock(site) : `<p class="muted">Import a Survex (.svx), Compass (.dat) or TopoDroid/CSV shot file.
          Terra closes loops, draws the plan and profile with passage walls from your LRUDs, and overlays the line on the map.</p>`}
      </section>

      <section class="card" id="leads-card">
        <div class="cardtitle"><h2>Leads in the cave</h2><span class="muted small">${site.cave_leads.filter((l) => l.status === 'open').length} open</span></div>
        ${site.cave_leads.length ? `<ul class="caveleads">${site.cave_leads.map((l) => `<li class="cl ${l.status}">
          <span class="clprio p${l.priority}">P${l.priority}</span>
          <span class="grow"><b>${l.station ? `Station ${esc(l.station)} · ` : ''}${esc(l.description)}</b>
            ${l.needs ? `<span class="muted small"> · needs ${esc(l.needs)}</span>` : ''}
            ${l.outcome ? `<br><span class="small">${l.status === 'dead' ? 'Dead: ' : 'Pushed: '}${esc(l.outcome)}</span>` : ''}</span>
          ${l.status === 'open' ? `<button class="ghost small" data-lead-push="${l.id}">Pushed</button><button class="ghost small" data-lead-dead="${l.id}">Dead</button>`
            : `<button class="ghost small" data-lead-open="${l.id}">Reopen</button>`}
          <button class="ghost icon small" data-lead-del="${l.id}" title="Delete">✕</button></li>`).join('')}</ul>` : '<p class="muted">Going passage, avens, digs, sumps to dive: keep the project\'s lead list with the cave. Leads with a station show as ? on the survey.</p>'}
        <form class="leadform" id="lead-form">
          <input name="station" placeholder="Station" list="station-list" style="width:110px">
          <datalist id="station-list">${(site.surveys[0] ? site.surveys[0].result.stations : []).map((st) => `<option value="${esc(st.name.split('.').pop())}">`).join('')}</datalist>
          <input name="description" placeholder="What did you see? e.g. tight crawl with strong draught" required class="grow">
          <input name="needs" placeholder="Needs (ladder, dig, dive…)" style="width:190px">
          <select name="priority"><option value="1">P1</option><option value="2">P2</option><option value="3" selected>P3</option><option value="4">P4</option><option value="5">P5</option></select>
          <button class="primary small" type="submit">Add lead</button>
        </form>
      </section>

      <section class="card" id="scan-card">
        <div class="cardtitle"><h2>Scans → draft map</h2>
          <label class="filebtn ghost small">Upload phone LiDAR scan<input type="file" id="scan-file" accept=".glb,.gltf,.obj,.stl,.ply" hidden></label></div>
        <div id="scan-progress" class="hidden"><div class="bar"><i style="width:0%"></i></div><p class="muted small"></p></div>
        ${site.scans.length ? site.scans.map(scanBlock).join('') : `<p class="muted">Scan a passage with Polycam, Scaniverse or 3d Scanner App, export a mesh
          (.glb, .obj, .ply) and upload it. Terra drafts an editable plan with outline, centerline, cross-sections and candidate features
          in about a minute. You finish the symbols and judgment calls.</p>`}
      </section>

      <section class="card">
        <div class="cardtitle"><h2>Photos &amp; maps</h2>
          <label class="filebtn ghost small">Add photos or map PDF<input type="file" id="media-file" accept="image/*,.pdf,.svg" multiple hidden></label></div>
        ${site.media.length ? `<div class="gallery">${site.media.map((m) => m.kind === 'photo'
          ? `<figure data-media="${m.id}"><img loading="lazy" src="/media/${encodeURIComponent(m.path)}" alt="${esc(m.caption || m.original_name)}"><figcaption>${esc(m.caption || '')}</figcaption><button class="del" data-del-media="${m.id}" title="Delete">✕</button></figure>`
          : `<figure class="doc"><a href="/media/${encodeURIComponent(m.path)}" target="_blank">${esc(m.original_name)}</a><button class="del" data-del-media="${m.id}" title="Delete">✕</button></figure>`).join('')}</div>`
          : '<p class="muted">Entrance photos, formations, the old hand-drawn map — keep them with the cave.</p>'}
      </section>

      ${site.nearby.length ? `<section class="card"><h2>Nearby in your book</h2><ul class="nearby">${site.nearby.map((n) => `<li><a href="#/caves/${n.id}">${esc(n.name)}</a> <span class="muted small">${esc(KIND_LABEL[n.kind])} · ${len(n.distance_m)}</span></li>`).join('')}</ul></section>` : ''}`;

    $('#edit-cave', view).addEventListener('click', () => caveForm(site));
    $('#print-cave', view).addEventListener('click', () => window.print());
    $('#plan-here', view).addEventListener('click', () => tripForm(null, { site_id: site.id }));
    $('#plan-here-2', view).addEventListener('click', () => tripForm(null, { site_id: site.id }));
    $('#fav', view).addEventListener('click', async () => {
      await api(`/api/sites/${site.id}`, { method: 'POST', body: JSON.stringify({ favorite: !site.favorite }) });
      navigate();
    });
    $('#delete-cave', view).addEventListener('click', () => confirmBox(`Delete ${site.name}?`,
      'This removes the cave, its photos and surveys from this device. Trips stay in your logbook.', 'Delete cave', async () => {
        await api(`/api/sites/${site.id}/delete`, { method: 'POST', body: '{}' });
        toast('Cave deleted');
        location.hash = '#/caves';
      }));
    $('#survey-entry', view).addEventListener('click', () => surveyEntry(site));
    $('#survey-file', view).addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (!file) return;
      busy('Reading survey…');
      try {
        const text = await readFile(file, true);
        await api(`/api/sites/${site.id}/surveys`, { method: 'POST', body: JSON.stringify({ filename: file.name, text }) });
        toast('Survey imported');
        navigate();
      } catch (error) { toast(error.message, true); } finally { busy(null); }
    });
    $('#media-file', view).addEventListener('change', async (event) => {
      const files = [...event.target.files];
      if (!files.length) return;
      busy(`Saving ${files.length} file${files.length > 1 ? 's' : ''}…`);
      try {
        for (const file of files) {
          const data = file.type.startsWith('image/') ? await shrinkImage(file) : await readFile(file);
          await api(`/api/sites/${site.id}/media`, { method: 'POST', body: JSON.stringify({ filename: file.name, data_base64: data }) });
        }
        navigate();
      } catch (error) { toast(error.message, true); } finally { busy(null); }
    });
    $('#lead-form', view).addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api(`/api/sites/${site.id}/leads`, { method: 'POST', body: JSON.stringify(formData(event.target)) });
        toast('Lead added');
        navigate();
      } catch (error) { toast(error.message, true); }
    });
    const leadAction = async (id, body) => {
      try { await api(`/api/cave-leads/${id}/${body ? 'update' : 'delete'}`, { method: 'POST', body: JSON.stringify(body || {}) }); navigate(); }
      catch (error) { toast(error.message, true); }
    };
    const outcomeBox = (id, status) => openModal(`<form class="form" id="outcome-form"><div class="modalhead"><h2>${status === 'pushed' ? 'Lead pushed' : 'Lead is dead'}</h2><button type="button" class="ghost icon" data-close>✕</button></div>
      <label class="wide">${status === 'pushed' ? 'What did it go to?' : 'Why is it dead?'}<input name="outcome" placeholder="${status === 'pushed' ? '40 m of walking passage to a sump' : 'Choked with breakdown'}"></label>
      <div class="wide modalfoot"><button class="primary" type="submit">Save</button></div></form>`, (box) => {
      $('#outcome-form', box).addEventListener('submit', (e) => { e.preventDefault(); closeModal(); leadAction(id, { status, outcome: e.target.outcome.value }); });
    });
    $$('[data-lead-push]', view).forEach((b) => b.addEventListener('click', () => outcomeBox(b.dataset.leadPush, 'pushed')));
    $$('[data-lead-dead]', view).forEach((b) => b.addEventListener('click', () => outcomeBox(b.dataset.leadDead, 'dead')));
    $$('[data-lead-open]', view).forEach((b) => b.addEventListener('click', () => leadAction(b.dataset.leadOpen, { status: 'open', outcome: '' })));
    $$('[data-lead-del]', view).forEach((b) => b.addEventListener('click', () => leadAction(b.dataset.leadDel, null)));
    $('#scan-file', view).addEventListener('change', (event) => {
      if (event.target.files[0]) uploadScan(site, event.target.files[0]);
    });
    $$('[data-del-scan]', view).forEach((button) => button.addEventListener('click', () => confirmBox('Remove this scan draft?',
      'The draft map and review page are deleted from this device.', 'Remove', async () => {
        await api(`/api/scans/${button.dataset.delScan}/delete`, { method: 'POST', body: '{}' });
        navigate();
      })));
    if (site.scans.some((job) => job.status === 'queued' || job.status === 'running')) {
      clearInterval(T.tick);
      T.tick = setInterval(async () => {
        if (parseHash().view !== 'cave' || parseHash().id !== site.id) { clearInterval(T.tick); return; }
        const fresh = await api(`/api/sites/${site.id}`).catch(() => null);
        if (fresh && !fresh.scans.some((job) => job.status === 'queued' || job.status === 'running')) {
          clearInterval(T.tick);
          navigate();
        }
      }, 3000);
    }
    $$('[data-del-media]', view).forEach((button) => button.addEventListener('click', async (event) => {
      event.stopPropagation();
      await api(`/api/media/${button.dataset.delMedia}/delete`, { method: 'POST', body: '{}' });
      navigate();
    }));
    $$('.gallery figure img', view).forEach((img) => img.addEventListener('click', () => {
      openModal(`<div class="lightbox"><img src="${img.src}" alt=""><button class="ghost icon" data-close>✕</button></div>`);
    }));
    if (hasLoc) {
      $('#copy-coords', view).addEventListener('click', () => {
        navigator.clipboard.writeText(`${site.lat.toFixed(6)}, ${site.lon.toFixed(6)}`).then(() => toast('Coordinates copied'));
      });
      drawCaveMap(site);
      loadWeather(site.id, $('#weather-card', view));
      $('#cave-locate', view).addEventListener('click', () => {
        const update = (c) => {
          const node = $('#cave-nav');
          if (!node) return;
          const d = distanceM(c.latitude, c.longitude, site.lat, site.lon);
          const b = bearingDeg(c.latitude, c.longitude, site.lat, site.lon);
          node.innerHTML = `<b class="navbig"><span class="arrow" style="display:inline-block;transform:rotate(${b}deg)">↑</span> ${fieldDistance(d)} ${compassPoint(b)}</b> · GPS ±${Math.round(c.accuracy)} m`;
          if (T.caveMap) {
            if (!T.meMarker || !T.caveMap.hasLayer(T.meMarker)) {
              T.meMarker = L.circleMarker([c.latitude, c.longitude], { radius: 7, color: '#fff', weight: 2, fillColor: '#3b9ce8', fillOpacity: 1 }).addTo(T.caveMap);
            } else T.meMarker.setLatLng([c.latitude, c.longitude]);
          }
        };
        if (!startLocating(update)) toast('Location is not available', true);
        else if (geo.pos) update(geo.pos);
        $('#cave-nav', view).textContent = 'Finding you…';
      });
      $('#cave-offline', view).addEventListener('click', () => saveCaveOffline(site));
    }
    bindSurvey(view, site);
  }

  async function loadWeather(siteId, card, opts = {}) {
    if (!card) return;
    try {
      const w = await api(`/api/sites/${siteId}/weather${opts.refresh ? '?refresh=1' : ''}`);
      if (!w.available) { card.innerHTML = `<div class="cardtitle"><h2>Weather &amp; flood watch</h2></div><p class="muted small">${esc(w.reason)}</p>`; return; }
      const level = w.flood_prone ? w.flood_level : null;
      const mmToIn = (mm) => (mm / 25.4).toFixed(2);
      card.innerHTML = `
        <div class="cardtitle"><h2>${opts.title || 'Weather &amp; flood watch'}</h2>
          <button class="ghost small" data-refresh-weather>Refresh</button></div>
        ${level ? `<div class="flood ${level}"><b>${level === 'high' ? 'Flood watch: HIGH' : level === 'moderate' ? 'Flood watch: moderate' : 'Flood watch: low'}</b><span>${esc(w.advice)}</span></div>`
          : '<p class="muted small">This cave is not marked flood-prone. Add a water, flood or sump hazard to get flood-watch levels.</p>'}
        <div class="rainrow"><span><b>${w.rain.mm_24h} mm</b> next 24 h</span><span><b>${w.rain.mm_48h} mm</b> 48 h</span><span><b>${w.rain.mm_72h} mm</b> 72 h</span>
          <span class="muted small">(${mmToIn(w.rain.mm_72h)} in)</span></div>
        <div class="periods">${w.periods.slice(0, 6).map((p) => `<div class="period ${p.pop >= 60 ? 'wet' : p.pop >= 30 ? 'damp' : ''}">
          <b>${esc(p.name)}</b><span class="pop">${p.pop}%</span><span class="muted small">${esc(p.short)}</span><span>${p.temp}°${esc(p.unit || '')}</span></div>`).join('')}</div>
        <p class="muted small">${esc(w.place)} · ${esc(w.source)} · ${w.stale ? `offline copy from ${when(w.fetched_at)}` : `updated ${when(w.fetched_at)}`}</p>`;
      const btn = card.querySelector('[data-refresh-weather]');
      if (btn) btn.addEventListener('click', () => loadWeather(siteId, card, { ...opts, refresh: true }));
    } catch (error) {
      card.innerHTML = `<div class="cardtitle"><h2>Weather &amp; flood watch</h2></div><p class="muted small">Forecast unavailable: ${esc(error.message)}</p>`;
    }
  }

  async function saveCaveOffline(site) {
    const urls = [`/api/sites/${site.id}`, `/api/sites/${site.id}/weather`, '/api/sites', '/api/dashboard', '/api/trips'];
    site.media.forEach((m) => urls.push(`/media/${encodeURIComponent(m.path)}`));
    site.scans.filter((j) => j.status === 'done').forEach((j) => urls.push(`/api/scans/${j.id}/draft.svg`, `/api/scans/${j.id}/review.html`));
    site.trips.forEach((t) => urls.push(`/api/trips/${t.id}`));
    const d = 0.015;  // ~1.5 km around the entrance
    const tiles = tileUrls({ west: site.lon - d, east: site.lon + d, south: site.lat - d, north: site.lat + d }, 11, 17);
    let done = 0;
    const total = urls.length + tiles.length;
    busy(`Saving ${site.name} for offline… 0/${total}`);
    const run = async (list, opts) => {
      for (let i = 0; i < list.length; i += 6) {
        await Promise.all(list.slice(i, i + 6).map((u) => fetch(u, opts).catch(() => null).then(() => {
          done += 1;
          if (done % 10 === 0) busy(`Saving ${site.name} for offline… ${done}/${total}`);
        })));
      }
    };
    try {
      await run(urls, {});
      await run(tiles, { mode: 'no-cors' });
      toast(`Saved: cave page, ${site.media.length} photos, survey, forecast and ${tiles.length} map tiles`);
    } finally { busy(null); }
  }

  function scanFeatures(candidates) {
    if (!candidates || typeof candidates !== 'object') return '';
    const kinds = ['breakdown', 'rubble', 'floor-change', 'ceiling-change']
      .filter((k) => Number.isInteger(candidates[k]) && candidates[k] > 0)
      .map((k) => `${candidates[k]} ${k.replace('-', ' ')}`);
    return kinds.length ? ` · candidates: ${kinds.join(', ')}` : '';
  }

  function scanBlock(job) {
    const size = job.bytes ? `${(job.bytes / 2 ** 20).toFixed(1)} MB` : '';
    if (job.status === 'done') {
      const sum = job.summary || {};
      return `<div class="scanjob done">
        <div class="scanhead"><b>${esc(job.filename)}</b><span class="muted small">${size} · drafted in ${sum.seconds ? `${Math.round(sum.seconds)} s` : '–'}
          ${scanFeatures(sum.candidates)}</span>
          <span class="grow"></span>
          <a class="primary small button" target="_blank" href="/api/scans/${job.id}/review.html">Open review &amp; edit</a>
          <a class="ghost small button" download="terra-draft-${job.id}.svg" href="/api/scans/${job.id}/draft.svg">SVG</a>
          <button class="ghost small danger" data-del-scan="${job.id}">Remove</button></div>
        <a class="draftview" target="_blank" href="/api/scans/${job.id}/review.html"><img loading="lazy" src="/api/scans/${job.id}/draft.svg" alt="draft map"></a>
        <p class="muted small">Automatic draft. Walls are inferred from scan coverage; features are candidates; scale and north are unverified until tied to survey stations.</p>
      </div>`;
    }
    return `<div class="scanjob ${job.status}"><div class="scanhead"><b>${esc(job.filename)}</b>
      <span class="muted small">${size} · ${job.status === 'failed' ? `failed: ${esc(job.message)}` : esc(job.message || 'Queued…')}</span>
      <span class="grow"></span>${job.status === 'running' || job.status === 'queued' ? '<div class="spinner sm"></div>' : ''}
      <button class="ghost small danger" data-del-scan="${job.id}">Remove</button></div></div>`;
  }

  function uploadScan(site, file) {
    const box = el('scan-progress');
    const bar = box.querySelector('i');
    const label = box.querySelector('p');
    box.classList.remove('hidden');
    const xhr = new XMLHttpRequest();
    xhr.open('POST', `/api/sites/${site.id}/scan?filename=${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable) return;
      const pct = Math.round((event.loaded / event.total) * 100);
      bar.style.width = `${pct}%`;
      label.textContent = `Uploading ${file.name} · ${pct}%`;
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) { toast('Scan uploaded. Drafting the map…'); navigate(); }
      else {
        let message = `upload failed (${xhr.status})`;
        try { message = JSON.parse(xhr.responseText).error || message; } catch (err) { /* keep */ }
        toast(message, true);
        box.classList.add('hidden');
      }
    };
    xhr.onerror = () => { toast('Upload failed', true); box.classList.add('hidden'); };
    xhr.send(file);
  }

  function drawCaveMap(site) {
    if (T.caveMap) { T.caveMap.remove(); T.caveMap = null; }
    const m = L.map('cave-map', { zoomControl: true, attributionControl: true }).setView([site.lat, site.lon], 16);
    let base = baseTiles('topo').addTo(m);
    $('#cave-imagery').addEventListener('change', (event) => {
      m.removeLayer(base);
      base = baseTiles(event.target.checked ? 'imagery' : 'topo').addTo(m);
    });
    L.marker([site.lat, site.lon], { icon: caveIcon(site) }).addTo(m);
    const bounds = [[site.lat, site.lon]];
    site.surveys.forEach((survey) => {
      const geo = survey.result.geo;
      if (!geo) return;
      geo.walls.forEach(([a, b]) => L.polyline([[a[1], a[0]], [b[1], b[0]]], { color: '#e8477f', weight: 1, opacity: 0.4 }).addTo(m));
      geo.lines.forEach(([a, b]) => {
        L.polyline([[a[1], a[0]], [b[1], b[0]]], { color: '#e8477f', weight: 3 }).addTo(m);
        bounds.push([a[1], a[0]], [b[1], b[0]]);
      });
    });
    T.caveMap = m;
    // Fit only once the container has its real size, or Leaflet zooms to max.
    setTimeout(() => {
      m.invalidateSize();
      if (bounds.length > 1) m.fitBounds(bounds, { padding: [24, 24], maxZoom: 18 });
    }, 80);
  }

  /* ------------------------------------------------------ survey viewer -- */

  function surveyBlock(site) {
    const survey = site.surveys[0];
    const st = survey.result.stats;
    return `
      <div class="surveytabs">
        ${site.surveys.length > 1 ? `<select id="survey-pick">${site.surveys.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select>` : `<b>${esc(survey.name)}</b>`}
        <div class="seg"><button class="on" data-mode="plan">Plan</button><button data-mode="profile">Profile</button></div>
        <label class="checkline small"><input type="checkbox" id="survey-labels"> station names</label>
        <label class="checkline small"><input type="checkbox" id="survey-splays" checked> splays</label>
        <span class="grow"></span>
        ${site.lat !== null ? `<a class="ghost small button" id="survey-kml" href="/api/surveys/${survey.id}/centerline.kml" download>Google Earth (KML)</a>
        <a class="ghost small button" id="survey-gpx" href="/api/surveys/${survey.id}/centerline.gpx" download>Gaia (GPX)</a>` : ''}
        <button class="ghost small danger" id="survey-delete">Remove</button>
      </div>
      <div class="surveystats" id="survey-stats"></div>
      <div class="surveyview" id="survey-svg"></div>
      <div class="muted small" id="survey-warn"></div>
      <div class="routebox" id="survey-route"></div>`;
  }

  function bindSurvey(view, site) {
    if (!site.surveys.length) return;
    let current = site.surveys[0];
    let mode = 'plan';
    let here = null;
    const draw = () => {
      const r = current.result;
      const st = r.stats;
      $('#survey-stats', view).innerHTML = `
        <span><b>${len(st.length_m)}</b> length</span><span><b>${st.depth_m} m</b> vertical range</span>
        <span><b>${st.stations}</b> stations</span><span><b>${st.loops}</b> loop${st.loops === 1 ? '' : 's'}</span>
        <span><b>${st.max_leg_misclosure_m} m</b> max leg adjustment</span>
        <span class="muted">${esc(r.format)}${r.anchor ? ` · tied at station ${esc(r.anchor)}` : ''}</span>`;
      $('#survey-warn', view).textContent = (r.warnings || []).slice(0, 4).join(' · ');
      const route = here ? routeOut(r, here) : null;
      $('#survey-svg', view).innerHTML = surveySvg(r, mode, $('#survey-labels', view).checked, $('#survey-splays', view).checked,
        route ? route.path : (here ? [here] : null), site.cave_leads);
      $('#survey-route', view).innerHTML = here
        ? `<div class="cardtitle"><h3>You are at station ${esc(here.split('.').pop())}</h3><button class="ghost small" id="clear-here">Clear</button></div>${routeText(route)}`
        : '<p class="muted small"><b>Underground?</b> Tap the survey station you are at to see the way out: distance, depth and turn-by-turn bearings back to the entrance.</p>';
      const clear = $('#clear-here', view);
      if (clear) clear.addEventListener('click', () => { here = null; draw(); });
      $$('#survey-svg [data-st]', view).forEach((node) => node.addEventListener('click', () => { here = node.dataset.st; draw(); }));
    };
    $$('.seg button', view).forEach((b) => b.addEventListener('click', () => {
      $$('.seg button', view).forEach((x) => x.classList.toggle('on', x === b));
      mode = b.dataset.mode;
      draw();
    }));
    $('#survey-labels', view).addEventListener('change', draw);
    $('#survey-splays', view).addEventListener('change', draw);
    const pick = $('#survey-pick', view);
    if (pick) pick.addEventListener('change', () => {
      current = site.surveys.find((s) => s.id === Number(pick.value));
      here = null;
      const kml = $('#survey-kml', view); const gpx = $('#survey-gpx', view);
      if (kml) kml.href = `/api/surveys/${current.id}/centerline.kml`;
      if (gpx) gpx.href = `/api/surveys/${current.id}/centerline.gpx`;
      draw();
    });
    $('#survey-delete', view).addEventListener('click', () => confirmBox('Remove this survey?', 'The cave keeps its length and depth figures.', 'Remove', async () => {
      await api(`/api/surveys/${current.id}/delete`, { method: 'POST', body: '{}' });
      navigate();
    }));
    draw();
  }

  /* Underground navigation v1: pick the station you are at; route out along the survey. */
  function surveyGraph(result) {
    const adj = new Map();
    const byName = new Map(result.stations.map((s) => [s.name, s]));
    result.legs.forEach((leg) => {
      const a = byName.get(leg.from); const b = byName.get(leg.to);
      if (!a || !b) return;
      const d = Math.hypot(b.e - a.e, b.n - a.n, b.z - a.z);
      if (!adj.has(a.name)) adj.set(a.name, []);
      if (!adj.has(b.name)) adj.set(b.name, []);
      adj.get(a.name).push([b.name, d]);
      adj.get(b.name).push([a.name, d]);
    });
    return { adj, byName };
  }

  function routeOut(result, from) {
    const { adj, byName } = surveyGraph(result);
    const target = (result.stations.find((s) => s.entrance) || byName.get(result.anchor) || result.stations[0]).name;
    const dist = new Map([[from, 0]]);
    const prev = new Map();
    const todo = new Set([from]);
    while (todo.size) {
      let u = null;
      todo.forEach((n) => { if (u === null || dist.get(n) < dist.get(u)) u = n; });
      todo.delete(u);
      if (u === target) break;
      (adj.get(u) || []).forEach(([v, w]) => {
        const nd = dist.get(u) + w;
        if (!dist.has(v) || nd < dist.get(v)) { dist.set(v, nd); prev.set(v, u); todo.add(v); }
      });
    }
    if (!dist.has(target)) return null;
    const path = [target];
    while (path[0] !== from) path.unshift(prev.get(path[0]));
    // Directions: merge consecutive legs heading the same way (within 35 degrees).
    const steps = [];
    for (let i = 1; i < path.length; i += 1) {
      const a = byName.get(path[i - 1]); const b = byName.get(path[i]);
      const h = Math.hypot(b.e - a.e, b.n - a.n);
      const bearing = (Math.atan2(b.e - a.e, b.n - a.n) * 180 / Math.PI + 360) % 360;
      const dz = b.z - a.z;
      const last = steps[steps.length - 1];
      const vertical = h < 0.5 * Math.abs(dz);
      if (last && !vertical && !last.vertical && Math.abs(((bearing - last.bearing + 540) % 360) - 180) < 35) {
        last.h += h; last.dz += dz; last.to = b.name;
      } else steps.push({ bearing, h, dz, to: b.name, vertical });
    }
    const start = byName.get(from);
    const end = byName.get(target);
    return {
      path, steps, target,
      along: dist.get(target),
      straight: Math.hypot(end.e - start.e, end.n - start.n, end.z - start.z),
      depth: start.z - end.z,
    };
  }

  function routeText(route) {
    if (!route) return '<p class="muted small">This station is not connected to the entrance in this survey.</p>';
    const items = route.steps.map((st) => {
      const short = (n) => n.split('.').pop();
      if (st.vertical) return `<li><b>${st.dz > 0 ? 'Climb' : 'Descend'} ${Math.abs(st.dz).toFixed(0)} m</b> <span class="muted">to station ${esc(short(st.to))}</span></li>`;
      const slope = Math.abs(st.dz) >= 2 ? ` · ${st.dz > 0 ? 'up' : 'down'} ${Math.abs(st.dz).toFixed(0)} m` : '';
      return `<li><b>${compassPoint(st.bearing)} ${st.h.toFixed(0)} m</b>${slope} <span class="muted">to station ${esc(short(st.to))}</span></li>`;
    });
    return `<div class="routehead"><span><b>${route.along.toFixed(0)} m</b> to the entrance along the survey</span>
      <span><b>${Math.abs(route.depth).toFixed(0)} m</b> ${route.depth >= 0 ? 'above' : 'below'} the entrance</span>
      <span class="muted small">${route.straight.toFixed(0)} m straight line</span></div>
      <ol class="route">${items.join('')}<li class="out"><b>Entrance</b></li></ol>
      <p class="muted small">Directions follow surveyed legs (bearings are magnetic unless your survey applied declination). Always confirm against the passage and your own route notes.</p>`;
  }

  function surveySvg(result, mode, labels, showSplays, routePath = null, leads = []) {
    const W = 1000;
    const H = 520;
    const pad = 36;
    const byName = new Map(result.stations.map((s) => [s.name, s]));
    const az = (result.stats.profile_azimuth || 0) * Math.PI / 180;
    const ux = Math.sin(az);
    const uy = Math.cos(az);
    const project = (e, n, z) => (mode === 'plan' ? [e, n] : [e * ux + n * uy, z]);
    const pts = [];
    result.stations.forEach((s) => pts.push(project(s.e, s.n, s.z)));
    if (mode === 'plan') result.walls.forEach((w) => { pts.push(w.left, w.right); });
    else result.walls.forEach((w) => { const s = byName.get(w.station); if (s) { const x = s.e * ux + s.n * uy; pts.push([x, w.up], [x, w.down]); } });
    if (!pts.length) return '';
    const xs = pts.map((p) => p[0]);
    const ys = pts.map((p) => p[1]);
    const minX = Math.min(...xs); const maxX = Math.max(...xs);
    const minY = Math.min(...ys); const maxY = Math.max(...ys);
    const spanX = Math.max(maxX - minX, 1);
    const spanY = Math.max(maxY - minY, 1);
    const scale = Math.min((W - 2 * pad) / spanX, (H - 2 * pad) / spanY);
    const ox = pad + ((W - 2 * pad) - spanX * scale) / 2;
    const oy = pad + ((H - 2 * pad) - spanY * scale) / 2;
    const tx = (x) => (ox + (x - minX) * scale).toFixed(1);
    const ty = (y) => (oy + (maxY - y) * scale).toFixed(1);
    const P = (e, n, z) => { const [x, y] = project(e, n, z); return `${tx(x)},${ty(y)}`; };

    const wallAt = new Map(result.walls.map((w) => [w.station, w]));
    let passage = '';
    result.legs.forEach((leg) => {
      const a = wallAt.get(leg.from);
      const b = wallAt.get(leg.to) || a;
      const sa = byName.get(leg.from);
      const sb = byName.get(leg.to);
      if (!a || !b || !sa || !sb) return;
      if (mode === 'plan') {
        passage += `<polygon points="${tx(a.left[0])},${ty(a.left[1])} ${tx(b.left[0])},${ty(b.left[1])} ${tx(b.right[0])},${ty(b.right[1])} ${tx(a.right[0])},${ty(a.right[1])}"/>`;
      } else {
        const xa = sa.e * ux + sa.n * uy;
        const xb = sb.e * ux + sb.n * uy;
        passage += `<polygon points="${tx(xa)},${ty(a.up)} ${tx(xb)},${ty(b.up)} ${tx(xb)},${ty(b.down)} ${tx(xa)},${ty(a.down)}"/>`;
      }
    });
    const splays = showSplays ? result.splays.map((s) => `<line x1="${P(s[0], s[1], s[2]).split(',')[0]}" y1="${P(s[0], s[1], s[2]).split(',')[1]}" x2="${P(s[3], s[4], s[5]).split(',')[0]}" y2="${P(s[3], s[4], s[5]).split(',')[1]}"/>`).join('') : '';
    const legs = result.legs.map((leg) => {
      const a = byName.get(leg.from); const b = byName.get(leg.to);
      if (!a || !b) return '';
      const [x1, y1] = P(a.e, a.n, a.z).split(','); const [x2, y2] = P(b.e, b.n, b.z).split(',');
      return `<line class="${leg.surface ? 'surf' : leg.duplicate ? 'dup' : ''}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
    }).join('');
    let route = '';
    if (routePath && routePath.length > 1) {
      route = `<polyline class="route" points="${routePath.map((n) => { const st = byName.get(n); return P(st.e, st.n, st.z).replace(',', ' ').split(' ').join(','); }).join(' ')}"/>`;
    }
    const here = routePath ? routePath[0] : null;
    const stations = result.stations.map((s) => {
      const [x, y] = P(s.e, s.n, s.z).split(',');
      const special = s.entrance || s.name === result.anchor;
      return `<circle class="${special ? 'ent' : ''}${s.name === here ? ' here' : ''}" data-st="${esc(s.name)}" cx="${x}" cy="${y}" r="${s.name === here ? 7 : special ? 5 : 3}"/><circle class="hit" data-st="${esc(s.name)}" cx="${x}" cy="${y}" r="9"/>${labels || special
        ? `<text x="${Number(x) > W - 90 ? Number(x) - 6 : Number(x) + 6}" y="${Number(y) - 6}" text-anchor="${Number(x) > W - 90 ? 'end' : 'start'}">${esc(special && !labels ? 'entrance' : s.name.split('.').pop())}</text>` : ''}`;
    }).join('');
    // Scale bar: a round length near 1/5 of the drawing width.
    const target = (W / 5) / scale;
    const nice = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000].find((v) => v >= target) || 5000;
    const barPx = nice * scale;
    const north = mode === 'plan' ? `<g class="north" transform="translate(${W - 40},44)"><path d="M0,-18 L7,8 L0,3 L-7,8 Z"/><text y="24" text-anchor="middle">N</text></g>` : `<text class="axislabel" x="${W - 20}" y="24" text-anchor="end">projected on ${Math.round(result.stats.profile_azimuth)}°</text>`;
    return `<svg viewBox="0 0 ${W} ${H}" class="survey ${mode}" role="img" aria-label="Survey ${mode}">
      <g class="passage">${passage}</g><g class="splays">${splays}</g><g class="legs">${legs}</g>${route}<g class="stations">${stations}</g>
      <g class="scalebar" transform="translate(${pad},${H - 18})"><rect width="${barPx.toFixed(1)}" height="5"/><text x="${(barPx + 8).toFixed(1)}" y="6">${nice} m</text></g>
      ${leadMarks(leads, result, P)}${north}</svg>`;
  }

  /* -------------------------------------------------------- survey book -- */

  function nextStation(name) {
    const m = String(name || '').match(/^(.*?)(\d+)$/);
    if (!m) return name ? `${name}1` : '1';
    return `${m[1]}${String(Number(m[2]) + 1).padStart(m[2].length, '0')}`;
  }

  function surveyEntry(site, opts = {}) {
    const COLS = ['from', 'to', 'tape', 'compass', 'clino', 'left', 'right', 'up', 'down'];
    const HEAD = ['From', 'To', 'Length', 'Compass', 'Clino', 'L', 'R', 'U', 'D'];
    const draftKey = `terra-survey-draft-${site.id}`;
    let rows = JSON.parse(localStorage.getItem(draftKey) || 'null') || [{ from: '1', to: '2' }];
    let units = localStorage.getItem('terra-survey-units') || 'metres';
    openModal(`
      <div class="form surveyentry">
        <div class="modalhead"><h2>Survey book · ${esc(site.name)}</h2><button type="button" class="ghost icon" data-close>✕</button></div>
        <div class="wide row tight">
          <label class="inline">Units <select id="se-units"><option value="metres">metres</option><option value="feet">feet</option></select></label>
          <label class="inline">Declination ° <input id="se-decl" inputmode="decimal" placeholder="0" style="width:70px"></label>
          <label class="inline">Prefix <input id="se-prefix" placeholder="e.g. north" style="width:110px"></label>
          <span class="muted small">Enter moves on · a new row continues from the last station · use <code>-</code> as To for a splay · <code>up</code>/<code>down</code> for vertical shots</span>
        </div>
        <div class="wide sebody">
          <div class="segrid"><table><thead><tr>${HEAD.map((h) => `<th>${h}</th>`).join('')}<th></th></tr></thead><tbody id="se-rows"></tbody></table>
            <button class="ghost small" id="se-add">+ Add shot</button></div>
          <div class="sepreview"><div id="se-stats" class="muted small">Plot appears as you type.</div><div id="se-plot" class="surveyview"></div><div id="se-err" class="small"></div></div>
        </div>
        <div class="wide modalfoot"><button class="ghost" id="se-clear">Clear</button><span class="grow"></span>
          <button class="ghost" data-close>Close (draft kept)</button><button class="primary" id="se-save">Save survey to cave</button></div>
      </div>`, (box) => {
      $('#se-units', box).value = units;
      const tbody = $('#se-rows', box);
      const save = () => localStorage.setItem(draftKey, JSON.stringify(rows));
      const toSvx = () => {
        const decl = $('#se-decl', box).value.trim();
        const prefix = $('#se-prefix', box).value.trim().replace(/[^A-Za-z0-9_-]/g, '');
        const lines = [];
        if (prefix) lines.push(`*begin ${prefix}`);
        lines.push(`*title "${site.name.replace(/"/g, "'")} — entered in Terra ${new Date().toISOString().slice(0, 10)}"`);
        if (units === 'feet') lines.push('*units tape feet', '*units left right up down feet');
        if (decl && !Number.isNaN(Number(decl))) lines.push(`*declination ${Number(decl)} degrees`);
        lines.push('*entrance ' + (rows[0] && rows[0].from ? rows[0].from : '1'));
        lines.push('*data normal from to tape compass clino left right up down');
        rows.forEach((r) => {
          if (!r.from || !r.to || !r.tape) return;
          const v = (k, d = '-') => (r[k] === undefined || r[k] === '' ? d : r[k]);
          lines.push(`${r.from} ${r.to} ${r.tape} ${v('compass')} ${v('clino', '0')} ${v('left')} ${v('right')} ${v('up')} ${v('down')}`);
        });
        if (prefix) lines.push(`*end ${prefix}`);
        return lines.join('\n') + '\n';
      };
      let timer = null;
      let lastLength = 0;
      const preview = () => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          const usable = rows.filter((r) => r.from && r.to && r.tape && r.to !== '-');
          if (!usable.length) { $('#se-plot', box).innerHTML = ''; $('#se-stats', box).textContent = 'Plot appears as you type.'; return; }
          try {
            const r = await api('/api/survey-preview', { method: 'POST', body: JSON.stringify({ text: toSvx(), filename: 'entry.svx' }) });
            lastLength = r.stats.length_m;
            $('#se-err', box).textContent = (r.warnings || []).join(' · ');
            $('#se-err', box).className = 'small muted';
            $('#se-stats', box).innerHTML = `<b>${len(r.stats.length_m)}</b> · ${r.stats.depth_m} m vertical · ${r.stats.stations} stations · ${r.stats.loops} loop${r.stats.loops === 1 ? '' : 's'}${r.stats.loops ? ` · max adjustment ${r.stats.max_leg_misclosure_m} m` : ''}`;
            $('#se-plot', box).innerHTML = surveySvg(r, 'plan', true, true);
          } catch (error) {
            $('#se-err', box).textContent = error.message;
            $('#se-err', box).className = 'small errtext';
          }
        }, 350);
      };
      const render = (focus) => {
        tbody.innerHTML = rows.map((r, i) => `<tr>${COLS.map((c) => `<td><input data-r="${i}" data-c="${c}" value="${esc(r[c] ?? '')}"
          ${['from', 'to'].includes(c) ? '' : 'inputmode="decimal"'} autocomplete="off"></td>`).join('')}<td><button class="ghost icon small" data-del="${i}" title="Delete shot">✕</button></td></tr>`).join('');
        $$('input', tbody).forEach((input) => {
          input.addEventListener('input', () => { rows[Number(input.dataset.r)][input.dataset.c] = input.value.trim(); save(); preview(); });
          input.addEventListener('keydown', (event) => {
            if (event.key !== 'Enter') return;
            event.preventDefault();
            const r = Number(input.dataset.r);
            const c = COLS.indexOf(input.dataset.c);
            const lastUseful = c >= 4 && (event.shiftKey || c === COLS.length - 1);
            if (lastUseful || c === COLS.length - 1) {
              if (r === rows.length - 1) addRow();
              else render({ r: r + 1, c: 2 });
            } else {
              const next = $(`input[data-r="${r}"][data-c="${COLS[c + 1]}"]`, tbody);
              if (next) { next.focus(); next.select(); }
            }
          });
        });
        $$('[data-del]', tbody).forEach((b) => b.addEventListener('click', () => {
          rows.splice(Number(b.dataset.del), 1);
          if (!rows.length) rows.push({ from: '1', to: '2' });
          save(); render(); preview();
        }));
        if (focus) {
          const input = $(`input[data-r="${focus.r}"][data-c="${COLS[focus.c]}"]`, tbody);
          if (input) { input.focus(); input.select(); }
        }
      };
      const addRow = () => {
        const last = rows[rows.length - 1] || {};
        const from = last.to && last.to !== '-' ? last.to : last.from || '1';
        rows.push({ from, to: nextStation(from) });
        save();
        render({ r: rows.length - 1, c: 2 });
      };
      $('#se-add', box).addEventListener('click', addRow);
      $('#se-units', box).addEventListener('change', (e) => { units = e.target.value; localStorage.setItem('terra-survey-units', units); preview(); });
      $('#se-decl', box).addEventListener('input', preview);
      $('#se-prefix', box).addEventListener('input', preview);
      $('#se-clear', box).addEventListener('click', () => { rows = [{ from: '1', to: '2' }]; save(); render({ r: 0, c: 2 }); preview(); });
      $('#se-save', box).addEventListener('click', async () => {
        const usable = rows.filter((r) => r.from && r.to && r.tape);
        if (!usable.length) { toast('Enter at least one shot', true); return; }
        try {
          await api(`/api/sites/${site.id}/surveys`, { method: 'POST', body: JSON.stringify({ filename: `survey-${new Date().toISOString().slice(0, 10)}.svx`, text: toSvx(), update_stats: true }) });
          localStorage.removeItem(draftKey);
          if (opts.trip) {
            await api(`/api/trips/${opts.trip.id}`, { method: 'POST', body: JSON.stringify({ surveyed_m: Math.round(((opts.trip.surveyed_m || 0) + lastLength) * 10) / 10 }) });
          }
          closeModal();
          toast(`Saved ${usable.length} shots${opts.trip ? ` · ${Math.round(lastLength)} m added to the trip` : ''}`);
          navigate();
        } catch (error) { toast(error.message, true); }
      });
      render({ r: rows.length - 1, c: rows[rows.length - 1].tape ? 0 : 2 });
      preview();
    });
    el('modal-box').classList.add('wide');
  }

  function leadMarks(leads, result, P) {
    if (!leads || !leads.length) return '';
    const byShort = new Map(result.stations.map((st) => [st.name.split('.').pop(), st]));
    return `<g class="leadmarks">${leads.filter((l) => l.status === 'open' && l.station).map((l) => {
      const st = byShort.get(l.station) || result.stations.find((x) => x.name === l.station);
      if (!st) return '';
      const [x, y] = P(st.e, st.n, st.z).split(',');
      return `<g transform="translate(${x},${y})"><circle r="9"/><text text-anchor="middle" y="4">?</text><title>${esc(l.description)}</title></g>`;
    }).join('')}</g>`;
  }

  function confirmBox(title, text, action, onYes) {
    openModal(`<div class="form"><div class="modalhead"><h2>${esc(title)}</h2></div><p class="wide muted">${esc(text)}</p>
      <div class="wide modalfoot"><button class="ghost" data-close>Cancel</button><button class="primary danger" id="yes">${esc(action)}</button></div></div>`, (box) => {
      $('#yes', box).addEventListener('click', async () => {
        try { await onYes(); closeModal(); } catch (error) { toast(error.message, true); }
      });
    });
  }

  /* -------------------------------------------------------------- trips -- */

  async function renderTrips() {
    const data = await api('/api/trips');
    const trips = data.trips;
    const underground = trips.filter((t) => t.state === 'underground');
    const planned = trips.filter((t) => t.state === 'planned');
    const past = trips.filter((t) => t.state === 'out' || t.state === 'cancelled');
    const view = el('view-trips');
    view.innerHTML = `
      <header class="viewhead"><div><h1>Trips</h1><p class="muted">Every trip gets a call-out time. Terra watches it.</p></div>
        <div class="headactions"><button class="primary" data-act="trip"><svg><use href="#i-plus"/></svg>Plan trip</button></div></header>
      ${underground.map(tripLiveCard).join('')}
      <section class="card"><div class="cardtitle"><h2>Planned</h2></div>
        ${planned.length ? `<ul class="triplist big">${planned.map((t) => `<li><a href="#/trips/${t.id}">
          <span class="dot st-planned"></span><span class="grow"><b>${esc(t.title)}</b> <span class="muted small">${t.site_name ? `· ${esc(t.site_name)}` : ''}</span>
          <br><span class="muted small">${esc(t.team.join(', '))}</span></span>
          <span class="right"><b>${when(t.planned_start)}</b><br><span class="muted small">call-out ${when(t.callout_at)}</span></span></a></li>`).join('')}</ul>`
          : emptyState('Nothing planned', 'Plan the next trip: who is going, when you will be out, and who on the surface raises the alarm.', '<button class="primary small" data-act="trip">Plan a trip</button>')}
      </section>
      <section class="card"><div class="cardtitle"><h2>History</h2><a href="#/logbook" class="muted small">Logbook →</a></div>
        ${past.length ? `<div class="tablewrap"><table class="nice"><thead><tr><th>Date</th><th>Trip</th><th>Cave</th><th>Team</th><th>Time</th><th>Surveyed</th></tr></thead><tbody>
          ${past.map((t) => `<tr data-href="#/trips/${t.id}"><td>${when(t.exited_at || t.planned_start, { time: false, year: true })}</td><td><b>${esc(t.title)}</b>${t.state === 'cancelled' ? ' <span class="badge kind">cancelled</span>' : ''}</td>
          <td>${esc(t.site_name || '–')}</td><td class="muted">${esc(t.team.join(', '))}</td><td>${hours(t.duration_h)}</td><td>${t.surveyed_m ? len(t.surveyed_m) : '–'}</td></tr>`).join('')}
        </tbody></table></div>` : '<p class="muted">Finished trips show up here and in your logbook.</p>'}
      </section>`;
    bindCommon(view);
    $$('tr[data-href]', view).forEach((row) => row.addEventListener('click', () => { location.hash = row.dataset.href; }));
    startTick(view);
  }

  async function tripForm(trip = null, preset = {}) {
    if (!T.sites.length) await api('/api/sites').then((d) => { T.sites = d.sites; });
    const t = trip || { team: [], gear: [], ...preset };
    const start = t.planned_start ? new Date(t.planned_start) : (() => { const d = new Date(); d.setMinutes(0, 0, 0); d.setHours(d.getHours() + 1); return d; })();
    const callout = t.callout_at ? new Date(t.callout_at) : new Date(start.getTime() + 8 * 3600e3);
    const gear = new Set(t.gear.length ? t.gear : ['Helmet', 'Primary light', 'Backup light ×2', 'First aid', 'Food & water']);
    openModal(`
      <form id="trip-form" class="form">
        <div class="modalhead"><h2>${trip ? 'Edit trip' : 'Plan a trip'}</h2><button type="button" class="ghost icon" data-close>✕</button></div>
        <label class="wide">Cave<select name="site_id"><option value="">— not in my book —</option>
          ${T.sites.map((s) => `<option value="${s.id}" ${Number(t.site_id) === s.id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
        <label class="wide">Trip name<input name="title" required value="${esc(t.title || '')}" placeholder="Survey the north lead"></label>
        <label class="wide">Objective<textarea name="objective" rows="2" placeholder="Push, survey, photo, rescue practice…">${esc(t.objective || '')}</textarea></label>
        <label class="wide">Team<input name="team" value="${esc(t.team.join(', '))}" placeholder="Names, comma separated"></label>
        <label>Going in<input type="datetime-local" name="planned_start" value="${toLocalInput(start.toISOString())}" required></label>
        <label>Call-out time<input type="datetime-local" name="callout_at" value="${toLocalInput(callout.toISOString())}" required></label>
        <div class="wide row tight"><span class="muted small">Call-out = when your surface contact calls for help if you are not out.</span>
          ${[4, 6, 8, 12].map((h) => `<button type="button" class="ghost small" data-hrs="${h}">+${h} h</button>`).join('')}</div>
        <label class="wide">Surface contact<input name="surface_contact" value="${esc(t.surface_contact || '')}" placeholder="Name and phone of whoever raises the alarm"></label>
        <fieldset class="wide"><legend>Gear checklist</legend><div class="checkgrid">
          ${[...new Set([...GEAR_PRESETS, ...gear])].map((g) => `<label class="check"><input type="checkbox" data-list="gear" name="g" value="${esc(g)}" ${gear.has(g) ? 'checked' : ''}>${esc(g)}</label>`).join('')}
        </div></fieldset>
        <div class="wide modalfoot"><button type="button" class="ghost" data-close>Cancel</button><button class="primary" type="submit">${trip ? 'Save' : 'Plan trip'}</button></div>
      </form>`, (box) => {
      $$('[data-hrs]', box).forEach((b) => b.addEventListener('click', () => {
        const s = box.querySelector('[name=planned_start]').value;
        if (!s) return;
        box.querySelector('[name=callout_at]').value = toLocalInput(new Date(new Date(s).getTime() + Number(b.dataset.hrs) * 3600e3).toISOString());
      }));
      $('#trip-form', box).addEventListener('submit', async (event) => {
        event.preventDefault();
        const data = formData(event.target);
        delete data.g;
        data.planned_start = fromLocalInput(data.planned_start);
        data.callout_at = fromLocalInput(data.callout_at);
        data.gear = data.gear || [];
        try {
          const saved = trip
            ? await api(`/api/trips/${trip.id}`, { method: 'POST', body: JSON.stringify(data) })
            : await api('/api/trips', { method: 'POST', body: JSON.stringify(data) });
          closeModal();
          toast(trip ? 'Trip saved' : 'Trip planned');
          if (location.hash === `#/trips/${saved.id}`) navigate(); else location.hash = `#/trips/${saved.id}`;
        } catch (error) { toast(error.message, true); }
      });
    });
  }

  async function setTripState(id, state) {
    try {
      const trip = await api(`/api/trips/${id}/state`, { method: 'POST', body: JSON.stringify({ state }) });
      if (state === 'underground' && 'Notification' in window && Notification.permission === 'default') {
        Notification.requestPermission();
      }
      toast(state === 'out' ? `Out safe after ${hours(trip.duration_h)}. Write it up while it's fresh.` : state === 'underground' ? 'Have a good trip. Call-out is being watched.' : 'Updated');
      checkAlerts();
      if (state === 'out') location.hash = `#/trips/${id}`;
      navigate();
    } catch (error) { toast(error.message, true); }
  }

  function watchMessage(trip) {
    const lines = [
      `CAVE TRIP — surface watch`,
      `${trip.title}${trip.site_name ? ` at ${trip.site_name}` : ''}`,
      trip.site_lat !== null && trip.site_lat !== undefined ? `Entrance: ${trip.site_lat.toFixed(5)}, ${trip.site_lon.toFixed(5)}` : null,
      `Team: ${trip.team.join(', ') || '(not listed)'}`,
      `Going in: ${when(trip.entered_at || trip.planned_start, { year: true })}`,
      `If we are not out by ${when(trip.callout_at, { year: true })}, call for cave rescue (911 / local cave rescue) and give them this message.`,
      trip.objective ? `Plan: ${trip.objective}` : null,
    ];
    return lines.filter(Boolean).join('\n');
  }

  async function renderTrip(id) {
    const trip = await api(`/api/trips/${id}`);
    const view = el('view-trip');
    const checked = new Set(JSON.parse(localStorage.getItem(`terra-gear-${id}`) || '[]'));
    view.innerHTML = `
      <a class="back" href="#/trips">← Trips</a>
      <header class="cavehead">
        <div><div class="rowbadges"><span class="badge st-${trip.state}">${STATE_LABEL[trip.state]}</span>
          ${trip.site_id ? `<a class="badge kind" href="#/caves/${trip.site_id}">${esc(trip.site_name)}</a>` : ''}</div>
          <h1>${esc(trip.title)}</h1><p class="muted">${esc(trip.objective || '')}</p></div>
        <div class="headactions">
          ${trip.state === 'planned' ? '<button class="primary" data-go="underground">Going underground</button>' : ''}
          ${trip.state === 'underground' ? '<button class="primary" data-go="out">Everyone is out</button>' : ''}
          <button class="ghost" id="copy-watch">Copy surface-watch message</button>
          <button class="ghost" onclick="window.print()">Print</button>
          ${trip.site_id && trip.state !== 'cancelled' ? '<button class="ghost" id="trip-survey">Enter survey from this trip</button>' : ''}
          <button class="ghost" id="edit-trip">Edit</button>
          ${trip.state === 'planned' ? '<button class="ghost" data-go="cancelled">Cancel trip</button>' : ''}
          <button class="ghost danger" id="delete-trip">Delete</button>
        </div>
      </header>
      ${trip.state === 'underground' ? tripLiveCard(trip) : ''}
      <div class="tiles">
        <div class="tile"><b>${when(trip.entered_at || trip.planned_start)}</b><span>${trip.entered_at ? 'went in' : 'planned start'}</span></div>
        <div class="tile"><b>${trip.exited_at ? when(trip.exited_at) : when(trip.callout_at)}</b><span>${trip.exited_at ? 'came out' : 'call-out'}</span></div>
        <div class="tile"><b>${hours(trip.duration_h)}</b><span>underground</span></div>
        <div class="tile"><b>${trip.surveyed_m ? len(trip.surveyed_m) : '–'}</b><span>surveyed</span></div>
      </div>
      <div class="grid2">
        <section class="card">
          <h2>Trip report</h2>
          <form id="report-form" class="form flat">
            <label class="wide">What happened<textarea name="report" rows="6" placeholder="Route, conditions, what you found, what's left">${esc(trip.report)}</textarea></label>
            <label class="wide">Discoveries &amp; leads left<textarea name="discoveries" rows="3" placeholder="Unpushed leads, airflow, digs">${esc(trip.discoveries)}</textarea></label>
            <label>Surveyed (m)<input name="surveyed_m" inputmode="decimal" value="${trip.surveyed_m ?? ''}"></label>
            <div class="modalfoot wide"><button class="primary" type="submit">Save report</button></div>
          </form>
        </section>
        <section class="card">
          <h2>Team &amp; surface</h2>
          <p>${trip.team.length ? trip.team.map((p) => `<span class="person">${esc(p)}</span>`).join('') : '<span class="muted">No team listed</span>'}</p>
          <p class="muted small">Surface contact: ${esc(trip.surface_contact || 'none set — add one before you go')}</p>
          ${trip.site_id && trip.state !== 'out' && trip.state !== 'cancelled' && trip.site_lat !== null ? '<div id="trip-weather" class="inset"></div>' : ''}
          <h3>Gear checklist</h3>
          ${trip.gear.length ? `<div class="checkgrid">${trip.gear.map((g) => `<label class="check"><input type="checkbox" data-gear="${esc(g)}" ${checked.has(g) ? 'checked' : ''}>${esc(g)}</label>`).join('')}</div>` : '<p class="muted">No gear list.</p>'}
        </section>
      </div>`;
    $$('[data-go]', view).forEach((b) => b.addEventListener('click', () => setTripState(trip.id, b.dataset.go)));
    $$('[data-out]', view).forEach((b) => b.addEventListener('click', () => setTripState(trip.id, 'out')));
    $('#edit-trip', view).addEventListener('click', () => tripForm(trip));
    const ts = $('#trip-survey', view);
    if (ts) ts.addEventListener('click', async () => surveyEntry(await api(`/api/sites/${trip.site_id}`), { trip }));
    $('#copy-watch', view).addEventListener('click', () => {
      const text = watchMessage(trip);
      (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject()).then(
        () => toast('Copied. Text it to your surface contact.'),
        () => openModal(`<div class="form"><div class="modalhead"><h2>Surface-watch message</h2><button class="ghost icon" data-close>✕</button></div><textarea class="wide" rows="8">${esc(text)}</textarea></div>`),
      );
    });
    $('#delete-trip', view).addEventListener('click', () => confirmBox('Delete this trip?', 'It will be removed from your logbook.', 'Delete', async () => {
      await api(`/api/trips/${trip.id}/delete`, { method: 'POST', body: '{}' });
      location.hash = '#/trips';
    }));
    $('#report-form', view).addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        await api(`/api/trips/${trip.id}`, { method: 'POST', body: JSON.stringify(formData(event.target)) });
        toast('Report saved');
      } catch (error) { toast(error.message, true); }
    });
    $$('[data-gear]', view).forEach((box) => box.addEventListener('change', () => {
      const set = new Set(JSON.parse(localStorage.getItem(`terra-gear-${id}`) || '[]'));
      if (box.checked) set.add(box.dataset.gear); else set.delete(box.dataset.gear);
      localStorage.setItem(`terra-gear-${id}`, JSON.stringify([...set]));
    }));
    const tw = $('#trip-weather', view);
    if (tw) loadWeather(trip.site_id, tw, { title: 'Forecast at the cave' });
    startTick(view);
  }

  /* ------------------------------------------------------------ logbook -- */

  async function renderLogbook() {
    const book = await api('/api/logbook');
    const years = Object.entries(book.by_year);
    const maxHours = Math.max(1, ...years.map(([, v]) => v.hours));
    el('view-logbook').innerHTML = `
      <header class="viewhead"><div><h1>Logbook</h1><p class="muted">Every finished trip, totalled.</p></div></header>
      <div class="tiles">
        <div class="tile"><b>${book.trips}</b><span>trips</span></div>
        <div class="tile"><b>${hours(book.hours_underground)}</b><span>underground</span></div>
        <div class="tile"><b>${len(book.surveyed_m)}</b><span>surveyed</span></div>
        <div class="tile"><b>${book.caves_visited}</b><span>caves visited</span></div>
      </div>
      <div class="grid2">
        <section class="card"><h2>By year</h2>
          ${years.length ? `<div class="years">${years.map(([year, v]) => `<div class="yearrow"><b>${year}</b>
            <div class="bar"><i style="width:${Math.round((v.hours / maxHours) * 100)}%"></i></div>
            <span class="muted small">${v.trips} trips · ${hours(v.hours)} · ${len(v.surveyed_m)}</span></div>`).join('')}</div>` : '<p class="muted">Log a trip to start your record.</p>'}
        </section>
        <section class="card"><h2>Records</h2>
          <ul class="records">
            <li><span class="muted">Longest trip</span> ${book.longest_trip ? `<a href="#/trips/${book.longest_trip.id}">${esc(book.longest_trip.title)}</a> · ${hours(book.longest_trip.hours)}` : '–'}</li>
            <li><span class="muted">Deepest cave visited</span> ${book.deepest_cave ? `<a href="#/caves/${book.deepest_cave.id}">${esc(book.deepest_cave.name)}</a> · ${Math.round(book.deepest_cave.depth_m)} m` : '–'}</li>
            <li><span class="muted">Caves in your book</span> ${book.caves_recorded}</li>
          </ul>
        </section>
      </div>
      <section class="card"><h2>Recent trips</h2>${book.recent.length ? `<ul class="triplist">${book.recent.map(tripRow).join('')}</ul>` : '<p class="muted">Nothing yet.</p>'}</section>`;
  }

  /* -------------------------------------------------------------- share -- */

  async function renderShare() {
    const { sites } = await api('/api/sites');
    const view = el('view-share');
    view.innerHTML = `
      <header class="viewhead"><div><h1>Share</h1><p class="muted">Swap cave packs with your grotto or a trusted partner. You decide how exact the locations are.</p></div></header>
      <div class="grid2">
        <section class="card"><h2>Export a cave pack</h2>
          <div class="row"><label>Location precision
            <select id="share-precision"><option value="0">Exact</option><option value="100">~100 m</option><option value="1000" selected>~1 km</option><option value="10000">~10 km</option></select></label>
            <button class="ghost small" id="share-all">Select all</button></div>
          <p class="muted small">Caves marked <b>sensitive</b> or <b>closed</b> are never exported more precisely than 1 km. Approximate points snap to a fixed grid, so several exports can't be averaged back to the entrance.</p>
          <div class="sharelist">${sites.length ? sites.map((s) => `<label class="check row"><input type="checkbox" class="share-pick" value="${s.id}">
            <span class="grow">${esc(s.name)}</span>${badge(s.access)}</label>`).join('') : '<p class="muted">No caves yet.</p>'}</div>
          <div class="row"><a class="primary button" id="dl-pack" href="#">Download pack (Terra / GeoJSON)</a><a class="ghost button" id="dl-pack-gpx" href="#">GPX for Gaia</a></div>
        </section>
        <section class="card"><h2>Import a pack</h2>
          <p class="muted">Open a <code>.geojson</code> cave pack someone exported from Terra. Caves you already have are skipped.</p>
          <label class="filebtn primary">Choose pack file<input type="file" id="pack-file" accept=".geojson,.json" hidden></label>
          <div id="pack-result" class="muted small"></div>
        </section>
      </div>`;
    const update = () => {
      const ids = $$('.share-pick', view).filter((b) => b.checked).map((b) => b.value).join(',');
      const precision = $('#share-precision', view).value;
      $('#dl-pack', view).href = `/api/share/caves.geojson?ids=${ids}&precision=${precision}`;
      $('#dl-pack-gpx', view).href = `/api/share/caves.gpx?ids=${ids}&precision=${precision}`;
      $('#dl-pack', view).classList.toggle('disabled', !ids);
      $('#dl-pack-gpx', view).classList.toggle('disabled', !ids);
    };
    $$('.share-pick', view).forEach((b) => b.addEventListener('change', update));
    $('#share-precision', view).addEventListener('change', update);
    $('#share-all', view).addEventListener('click', () => { $$('.share-pick', view).forEach((b) => { b.checked = true; }); update(); });
    $('#pack-file', view).addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (!file) return;
      try {
        const result = await api('/api/share/import', { method: 'POST', body: JSON.stringify({ text: await readFile(file, true) }) });
        $('#pack-result', view).textContent = `Added ${result.added} cave${result.added === 1 ? '' : 's'}, skipped ${result.skipped}.`;
        toast(`Imported ${result.added} caves`);
      } catch (error) { toast(error.message, true); }
    });
    update();
  }

  /* ------------------------------------------------------------- alerts -- */

  async function checkAlerts() {
    try {
      const [{ alerts }, trips] = await Promise.all([api('/api/alerts'), api('/api/trips?state=underground')]);
      const count = trips.trips.length;
      const badgeNode = el('nav-underground');
      badgeNode.textContent = count;
      badgeNode.classList.toggle('hidden', !count);
      const bar = el('alert-bar');
      const overdue = alerts.filter((a) => a.overdue);
      if (!alerts.length) { bar.classList.add('hidden'); bar.innerHTML = ''; return; }
      bar.classList.remove('hidden');
      bar.classList.toggle('late', overdue.length > 0);
      bar.innerHTML = alerts.map((a) => `<div class="alertrow"><svg><use href="#i-alert"/></svg>
        <span class="grow"><b>${a.overdue ? 'OVERDUE' : 'Call-out soon'}:</b> ${esc(a.title)}${a.site_name ? ` at ${esc(a.site_name)}` : ''} —
        ${esc(countdown(a.minutes_to_callout))}${a.surface_contact ? ` · surface contact ${esc(a.surface_contact)}` : ''}</span>
        <button class="small" data-out="${a.id}">They're out</button><a class="small button ghost" href="#/trips/${a.id}">Open</a></div>`).join('');
      bindCommon(bar);
      const ids = overdue.map((a) => a.id).join(',');
      if (ids && ids !== T.lastAlertIds && 'Notification' in window && Notification.permission === 'granted') {
        overdue.forEach((a) => new Notification('Terra: cave trip overdue', { body: `${a.title} — call-out passed. Check on the team.` }));
      }
      T.lastAlertIds = ids;
    } catch (error) { /* offline: keep last state */ }
  }

  /* --------------------------------------------------------------- boot -- */

  function netState() {
    const node = el('netstate');
    node.classList.toggle('off', !navigator.onLine);
    node.querySelector('span').textContent = navigator.onLine ? 'Online' : 'Offline — saved data only';
  }

  async function boot() {
    T.config = await api('/api/terra/config');
    el('cave-kind').innerHTML += T.config.site_kinds.map((k) => `<option value="${k}">${KIND_LABEL[k]}</option>`).join('');
    el('cave-access').innerHTML += T.config.access_levels.map((k) => `<option value="${k}">${ACCESS_LABEL[k]}</option>`).join('');
    let searchTimer = null;
    el('cave-search').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(renderCaves, 180); });
    el('cave-kind').addEventListener('change', renderCaves);
    el('cave-access').addEventListener('change', renderCaves);
    el('btn-new-cave').addEventListener('click', () => caveForm());
    el('btn-mark-find').addEventListener('click', markFind);
    window.addEventListener('hashchange', navigate);
    window.addEventListener('online', netState);
    window.addEventListener('offline', netState);
    netState();
    await navigate();
    checkAlerts();
    T.alertsTimer = setInterval(checkAlerts, 60000);
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  }

  window.Terra = { navigate, caveForm, tripForm };
  boot().catch((error) => toast(`Startup failed: ${error.message}`, true));
})();
