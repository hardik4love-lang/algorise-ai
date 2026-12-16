/* ============================================================================
   Algorise BooksOS — Offline-First PWA Service Worker
   Precaches full BooksOS shell & samples; never caches authenticated API PII
   into shared HTTP Cache Storage (tenant bootstrap lives in IndexedDB).
   ============================================================================ */

const LEGACY_CACHE_NAMES = ["booksos-shell-v20261210", "booksos-shell-v20261213", "booksos-shell-v20261215", "booksos-shell-v20261216"];
const CACHE_NAME = "booksos-shell-v20261216b";
const APP_SHELL_ASSETS = [
  "/algorise-accounting/",
  "/algorise-accounting/index.html",
  "/algorise-accounting/download.html",
  "/algorise-accounting/guides.html",
  "/algorise-accounting/booksos.css?v=20261216",
  "/algorise-accounting/app.js?v=20261210&b=20261216",
  "/algorise-accounting/offline-sync.js?v=20261210&b=20261216",
  "/algorise-accounting/tally-pro.js?v=20261216",
  "/algorise-accounting/tally-pro-print.js?v=20261205",
  "/algorise-accounting/invoice-print.js?v=20261216",
  "/algorise-accounting/barcode.js?v=20261216",
  "/algorise-accounting/qr.js?v=20261205",
  "/algorise-accounting/manifest.webmanifest",
  "/algorise-accounting/samples/tally_sample_masters.xml",
  "/algorise-accounting/samples/tally_sample_daybook.xml",
  "/algorise-accounting/samples/bank_statement_sample.csv",
  "/config.js",
  "/assets/booksos.ico",
  "/assets/booksos-icon-64.png",
  "/assets/booksos-icon-192.png",
  "/assets/booksos-icon-512.png",
  "/assets/logo.jpg",
  "/assets/icon-192.png",
  "/assets/icon-512.png"
];

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then(async (cache) => {
      for (const url of APP_SHELL_ASSETS) {
        try {
          await cache.add(url);
        } catch (_err) {
          // Best-effort single-asset cache so partial dev trees never abort install
        }
      }
    })
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k.startsWith("booksos-") && k !== CACHE_NAME)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

function isStaticShellPath(pathname) {
  return (
    pathname.startsWith("/algorise-accounting/") ||
    pathname.startsWith("/assets/") ||
    pathname === "/config.js"
  );
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never store authenticated /api/v1/ responses inside shared CacheStorage
  if (url.pathname.startsWith("/api/")) return;

  if (req.mode === "navigate" && url.pathname.startsWith("/algorise-accounting")) {
    event.respondWith(
      fetch(req, { cache: "no-store" })
        .then((resp) => {
          if (resp && resp.status === 200) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy));
          }
          return resp;
        })
        .catch(() => caches.match("/algorise-accounting/index.html", { ignoreSearch: true }))
    );
    return;
  }

  if (isStaticShellPath(url.pathname)) {
    event.respondWith(
      fetch(req, { cache: "no-store" })
        .then((resp) => {
          if (resp && resp.status === 200 && resp.type === "basic") {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy));
          }
          return resp;
        })
        .catch(() => caches.match(req, { ignoreSearch: true }))
    );
  }
});
