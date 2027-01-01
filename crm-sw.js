/* Algorise FieldCRM Offline App-Shell Service Worker (Network-First, Zero API Interference) */
const CRM_CACHE = "algorise-fieldcrm-shell-v4";
const CRM_ASSETS = [
  "/crm.html",
  "/crm/",
  "/crm/index.html",
  "/crm-manifest.webmanifest",
  "/app.css?v=3.5.0",
  "/assets/algorise-shell.js",
  "/algorise-accounting/qr.js",
  "/assets/icon-192.png",
  "/assets/icon-512.png",
  "/assets/logo.jpg",
  "/config.js"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CRM_CACHE).then((cache) =>
      Promise.allSettled(CRM_ASSETS.map((asset) => cache.add(asset)))
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k.startsWith("algorise-fieldcrm-") && k !== CRM_CACHE).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || (req.headers.get("accept") || "").includes("text/event-stream")) return;

  const isCrmResource =
    url.pathname === "/crm.html" ||
    url.pathname.startsWith("/crm") ||
    url.pathname === "/crm-manifest.webmanifest" ||
    url.pathname === "/algorise-accounting/qr.js" ||
    url.pathname.startsWith("/assets/") ||
    url.pathname === "/app.css" ||
    url.pathname === "/config.js";

  if (!isCrmResource) return;

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CRM_CACHE).then((cache) => cache.put(req, copy)).catch(() => {});
        }
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || caches.match("/crm.html")))
  );
});
