// Service Worker for Process House HRMS Mobile PWA (Offline-First)
const CACHE_NAME = 'peopleos-mobile-v2.5';
const ASSETS = [
  '../mobile.html',
  'index.html',
  'manifest.webmanifest',
  'icons/icon-192.png',
  'icons/icon-512.png',
  '../assets/vendor/attendance-core.js',
  '../assets/vendor/stock-core.js',
  '../assets/vendor/payroll-core.js'
];

self.addEventListener('install', (e) => {
  e.waitUntil(
    caches.open(CACHE_NAME).then((cache) =>
      Promise.allSettled(ASSETS.map((url) => cache.add(url)))
    )
  );
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (e) => {
  e.respondWith(
    caches.match(e.request).then((res) => res || fetch(e.request).catch(() => caches.match('../mobile.html')))
  );
});
