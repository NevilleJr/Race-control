/* Under Investigation – Service Worker: immer zuerst das Netz (neueste Version), ohne Internet die zuletzt geladene */
const C = 'ui-app-v1';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || u.origin !== location.origin || /admin\.html$/i.test(u.pathname)) return;
  const key = u.origin + u.pathname;
  e.respondWith((async () => {
    try {
      const res = await fetch(r);
      if (res.ok) { const cl = res.clone(); caches.open(C).then(c => c.put(key, cl)).catch(() => {}); }
      return res;
    } catch (err) {
      const hit = await caches.match(key);
      if (hit) return hit;
      if (r.mode === 'navigate') {
        const base = u.origin + u.pathname.replace(/[^/]*$/, '');
        const alt = (await caches.match(base)) || (await caches.match(base + 'index.html')) || (await caches.match(base + 'beta.html'));
        if (alt) return alt;
      }
      return Response.error();
    }
  })());
});
