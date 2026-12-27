// Tiene sul telefono la pagina; la mappa la salva la pagina stessa, solo quando si preme il pulsante.
// Risponde subito con la copia salvata e la aggiorna in sottofondo: con poco segnale aspettare la rete bloccherebbe la pagina.
const PAGINA = 'prova-mappa-1';
const FILE = ['./', 'manifest.webmanifest', '../leaflet/leaflet.js', '../leaflet/leaflet.css', '../font/ibm-plex-sans-latin-400-normal.woff2', '../font/ibm-plex-sans-latin-600-normal.woff2'];
const URLS = FILE.map(f => new URL(f, self.location).href);
self.addEventListener('install', e => e.waitUntil(caches.open(PAGINA).then(c => c.addAll(FILE)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const url = e.request.url.split(/[?#]/)[0];
  if (e.request.method !== 'GET' || !URLS.includes(url)) return;
  const rete = fetch(url).then(async r => { if (r.ok) await (await caches.open(PAGINA)).put(url, r.clone()); return r; });
  e.waitUntil(rete.catch(() => {}));
  e.respondWith(caches.match(url).then(r => r || rete));
});
