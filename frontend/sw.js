/* حِبْر service worker — app-shell cache, updates never stuck.
 *
 * Strategy:
 * - Navigations & info pages: network-first (fresh HTML wins),
 *   cache fallback when offline, "/" as last resort.
 * - /api/*: network-first; only public list endpoints are kept as an
 *   offline fallback. Account/library responses are never cached.
 * - Static assets (css/js/icons/fonts): stale-while-revalidate.
 *
 * Bump CACHE_VERSION on shell changes; old hibr-* caches are deleted
 * on activate. The server serves /sw.js with Cache-Control: no-cache
 * so new workers are discovered immediately.
 */
'use strict';

const CACHE_VERSION = 'v1';
const SHELL_CACHE = `hibr-shell-${CACHE_VERSION}`;
const RUNTIME_CACHE = `hibr-runtime-${CACHE_VERSION}`;

const SHELL_URLS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/favicon.svg',
  '/icon-192.png',
  '/icon-512.png',
  '/about',
  '/privacy',
  '/dmca',
  '/contact',
];

// Public, non-personal API lists that are safe/useful offline.
// (/api/home is excluded on purpose: it carries the account's library.)
const CACHEABLE_API = [
  '/api/discover',
  '/api/rankings',
  '/api/latest-chapters',
  '/api/search',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then((cache) => Promise.allSettled(
        SHELL_URLS.map((url) => cache.add(url)),
      ))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys
          .filter((key) => key.startsWith('hibr-')
            && key !== SHELL_CACHE && key !== RUNTIME_CACHE)
          .map((key) => caches.delete(key)),
      ))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

async function networkFirst(request, { cacheResponse = true } = {}) {
  const cache = await caches.open(RUNTIME_CACHE);
  try {
    const response = await fetch(request);
    if (cacheResponse && response.ok) {
      cache.put(request, response.clone());
    }
    return response;
  } catch (err) {
    const cached = await cache.match(request)
      || await caches.match(request);
    if (cached) return cached;
    throw err;
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(RUNTIME_CACHE);
  const cached = await cache.match(request) || await caches.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response.ok) cache.put(request, response.clone());
      return response;
    })
    .catch(() => cached);
  return cached || network;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/')) {
    const cacheable = CACHEABLE_API.some(
      (prefix) => url.pathname === prefix,
    );
    event.respondWith(
      networkFirst(request, { cacheResponse: cacheable }).catch(
        () => new Response(
          JSON.stringify({ detail: 'لا اتصال بالإنترنت حاليًا' }),
          { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } },
        ),
      ),
    );
    return;
  }

  if (request.mode === 'navigate'
      || ['/about', '/privacy', '/dmca', '/contact'].includes(url.pathname)) {
    event.respondWith(
      networkFirst(request).catch(async () => {
        const shell = await caches.match('/');
        return shell || new Response('غير متاح دون اتصال', {
          status: 503,
          headers: { 'Content-Type': 'text/plain; charset=utf-8' },
        });
      }),
    );
    return;
  }

  event.respondWith(staleWhileRevalidate(request));
});
