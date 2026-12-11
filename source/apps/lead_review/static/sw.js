/* Terra offline support. The app shell is cached on install; everything you
   open (caves, trips, photos, map tiles you have viewed) is cached as you go,
   so the last-seen copy is available underground with no signal. */
const SHELL = 'terra-shell-v6';
const DATA = 'terra-data-v1';
const TILES = 'terra-tiles-v1';
const SHELL_FILES = [
  '/', '/static/app.css', '/static/app.js', '/static/terra.js', '/static/icon.svg',
  '/static/vendor/leaflet/leaflet.js', '/static/vendor/leaflet/leaflet.css', '/manifest.webmanifest',
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(
    keys.filter((key) => ![SHELL, DATA, TILES].includes(key)).map((key) => caches.delete(key)),
  )).then(() => self.clients.claim()));
});

async function networkFirst(request, cacheName) {
  const cache = await caches.open(cacheName);
  try {
    const response = await fetch(request);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch (error) {
    const cached = await cache.match(request);
    if (cached) return cached;
    if (request.mode === 'navigate') return (await caches.open(SHELL)).match('/');
    return new Response(JSON.stringify({ error: 'offline and not cached yet' }), {
      status: 503, headers: { 'Content-Type': 'application/json' },
    });
  }
}

async function cacheFirst(request, cacheName, limit = 0) {
  const cache = await caches.open(cacheName);
  const cached = await cache.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response.ok || response.type === 'opaque') {
    cache.put(request, response.clone());
    if (limit) {
      cache.keys().then((keys) => { if (keys.length > limit) keys.slice(0, keys.length - limit).forEach((k) => cache.delete(k)); });
    }
  }
  return response;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== location.origin) {
    // Map tiles and imagery from USGS/OSM: keep the ones you have looked at.
    if (/tile|MapServer|ImageServer/.test(url.href)) event.respondWith(cacheFirst(request, TILES, 4000));
    return;
  }
  if (url.pathname.startsWith('/media/') || url.pathname.includes('/aerial.jpg') || url.pathname.includes('/terrain.png')) {
    event.respondWith(cacheFirst(request, DATA));
    return;
  }
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(networkFirst(request, DATA));
    return;
  }
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') {
    event.respondWith(networkFirst(request, SHELL));
    return;
  }
  if (request.mode === 'navigate') event.respondWith(networkFirst(request, SHELL));
});
