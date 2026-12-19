// Service worker : rend l'app disponible hors ligne.
// Les modèles d'IA sont mis en cache par WebLLM et Transformers.js (leurs propres caches).
const V = 'betanova-v16';
const TILES = 'betanova-tiles';   // cartes gardées hors ligne : jamais effacées par une mise à jour
const SHELL = ['./', './index.html', './manifest.webmanifest', './icon-192.png', './icon-512.png', './apple-touch-icon.png'];
const LIBS = ['cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'tessdata.projectnaptha.com', 'protomaps.github.io'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(V).then(c => c.addAll(SHELL)));
  self.skipWaiting();
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => /^betanova-v\d+$/.test(k) && k !== V).map(k => caches.delete(k)))));
  self.clients.claim();
});
const store = (cache, req, r) => { if (r.ok) { const cp = r.clone(); caches.open(cache).then(c => c.put(req, cp)); } return r; };
self.addEventListener('fetch', e => {
  if (e.request.method !== 'GET') return;
  const u = new URL(e.request.url);
  // tuiles de carte servies par le pont du NAS : d'abord le téléphone, sinon le NAS (et on garde)
  if (/^\/api\/tiles\/\d+\/\d+\/\d+/.test(u.pathname)) {
    const key = 'https://tuiles.betanova' + u.pathname; // même tuile, que le pont soit joint par la maison ou par Tailscale
    e.respondWith(caches.open(TILES).then(c => c.match(key).then(hit => hit || fetch(e.request).then(async r => {
      if (r.status === 204) { c.put(key, new Response(null, {status: 204})); return r; }
      if (r.ok) { const b = await r.arrayBuffer(); c.put(key, new Response(b, {headers: {'Content-Type': 'application/x-protobuf'}})); return new Response(b, {headers: {'Content-Type': 'application/x-protobuf'}}); }
      return r;
    }).catch(() => new Response(null, {status: 204})))));
    return;
  }
  const same = u.origin === location.origin;
  if (!same && !LIBS.includes(u.hostname)) return; // modèles (Hugging Face, GitHub) : gérés par les bibliothèques
  if (same) {
    // réseau d'abord pour recevoir les mises à jour, cache si hors ligne
    e.respondWith(fetch(e.request).then(r => store(V, e.request, r)).catch(() => caches.match(e.request).then(r => r || caches.match('./index.html'))));
    return;
  }
  // bibliothèques (versions figées) et polices de la carte : cache d'abord
  e.respondWith(caches.match(e.request).then(r => r || fetch(e.request).then(r => store(V, e.request, r))));
});
