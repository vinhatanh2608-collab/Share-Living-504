const CACHE = "shared-living-static-v1";
const staticFiles = /^\/(?:assets\/[a-z0-9_.-]+\.(?:js|css|woff2)|app-icon\.svg|manifest\.webmanifest)$/i;

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(["/app-icon.svg", "/manifest.webmanifest", "/offline.html"])));
});
self.addEventListener("activate", event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(
    key => key.startsWith("shared-living-static-") && key !== CACHE).map(key => caches.delete(key)))));
});
self.addEventListener("fetch", event => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.mode === "navigate" && url.origin === self.location.origin &&
      (url.pathname === "/" || /^\/join\/SL-[a-f0-9]{16}\/?$/i.test(url.pathname))) {
    event.respondWith(fetch(request).catch(async () => (await caches.match("/offline.html")) ?? Response.error()));
    return;
  }
  if (request.method !== "GET" || url.origin !== self.location.origin || url.search ||
      request.headers.has("Authorization") || !staticFiles.test(url.pathname)) return;
  event.respondWith((async () => {
    const cache = await caches.open(CACHE).catch(() => null);
    const saved = await cache?.match(request).catch(() => null);
    if (saved) return saved;
    const response = await fetch(request);
    if (response.ok && !response.redirected && !response.headers.get("content-type")?.includes("text/html")) {
      await cache?.put(request, response.clone()).catch(() => {});
    }
    return response;
  })());
});
