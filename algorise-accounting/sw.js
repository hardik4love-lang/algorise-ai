/* ============================================================================
   Algorise BooksOS — Offline-First PWA Service Worker
   Precaches full BooksOS shell & samples; never caches authenticated API PII
   into shared HTTP Cache Storage (tenant bootstrap lives in IndexedDB).
   ============================================================================ */

const LEGACY_CACHE_NAMES = [
  "booksos-shell-v20261210",
  "booksos-shell-v20261213",
  "booksos-shell-v20261215",
  "booksos-shell-v20261216",
  "booksos-shell-v20261216b",
];
const CACHE_NAME = "booksos-shell-v20261225";
const CRITICAL_SHELL_ASSETS = [
  "/algorise-accounting/",
  "/algorise-accounting/index.html",
  "/algorise-accounting/booksos.css?v=20261225",
  "/algorise-accounting/app.js?v=20261225",
  "/algorise-accounting/offline-sync.js?v=20261225",
  "/algorise-accounting/tally-pro.js?v=20261225",
  "/algorise-accounting/tally-pro-print.js?v=20261225",
  "/algorise-accounting/invoice-print.js?v=20261225",
  "/algorise-accounting/barcode.js?v=20261225",
  "/algorise-accounting/qr.js?v=20261225",
  "/algorise-accounting/manifest.webmanifest",
  "/config.js",
  "/assets/booksos.ico",
  "/assets/booksos-icon-64.png",
  "/assets/booksos-icon-192.png",
];
const SECONDARY_SHELL_ASSETS = [
  "/algorise-accounting/download.html",
  "/algorise-accounting/guides.html",
  "/algorise-accounting/ca-console.html",
  "/algorise-accounting/ca-console.js",
  "/algorise-accounting/billing-admin.html",
  "/algorise-accounting/billing-admin.js",
  "/algorise-accounting/samples/tally_sample_masters.xml",
  "/algorise-accounting/samples/tally_sample_daybook.xml",
  "/algorise-accounting/samples/bank_statement_sample.csv",
  "/assets/booksos-icon-512.png",
  "/assets/icon-192.png",
  "/assets/icon-512.png",
];

self.addEventListener("install", (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then(async (cache) => {
      await Promise.allSettled(CRITICAL_SHELL_ASSETS.map((u) => cache.add(u)));
      Promise.allSettled(SECONDARY_SHELL_ASSETS.map((u) => cache.add(u))).catch(() => {});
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

  // 1. HTML Navigation: NetworkFirst (no "no-store" so bfcache stays fast) with offline shell fallback
  if (req.mode === "navigate" && url.pathname.startsWith("/algorise-accounting")) {
    event.respondWith(
      fetch(req)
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

  // 2. Versioned Immutable Shell Assets (?v= or ?b=): CacheFirst for instant startup
  if (isStaticShellPath(url.pathname) && (url.searchParams.has("v") || url.searchParams.has("b"))) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((resp) => {
          if (resp && resp.status === 200 && resp.type === "basic") {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, copy));
          }
          return resp;
        });
      })
    );
    return;
  }

  // 3. Unversioned config/icons/samples/pages: StaleWhileRevalidate
  if (isStaticShellPath(url.pathname)) {
    event.respondWith(
      caches.match(req, { ignoreSearch: true }).then((cached) => {
        const netFetch = fetch(req)
          .then((resp) => {
            if (resp && resp.status === 200 && resp.type === "basic") {
              const copy = resp.clone();
              caches.open(CACHE_NAME).then((c) => c.put(req, copy));
            }
            return resp;
          })
          .catch(() => cached);
        return cached || netFetch;
      })
    );
  }
});
