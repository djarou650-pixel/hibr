/* حِبْر service worker — app-shell cache, updates never stuck.
 *
 * Strategy:
 * - Navigations & info pages: network-first (fresh HTML wins),
 *   cache fallback when offline, "/" as last resort.
 * - /api/*: network-first; only public list endpoints are kept as an
 *   offline fallback. Account/library responses are never cached.
 * - Static assets (css/js/icons/fonts): stale-while-revalidate.
 * - Chapter page images: cache-first in a bounded dedicated cache
 *   (hibr-pages-v1, ~120 entries) so recently read pages work offline.
 *   A cache-busting ?r= (retry / re-render) bypasses it network-first.
 * - Web Push: 'push' shows an Arabic RTL notification; clicking it
 *   focuses an open tab and routes it to the payload hash, or opens one.
 *
 * Bump CACHE_VERSION on shell changes; old hibr-* caches are deleted
 * on activate. The server serves /sw.js with Cache-Control: no-cache
 * so new workers are discovered immediately.
 */
'use strict';

const CACHE_VERSION = 'v13';
const PAGES_CACHE = 'hibr-pages-v1';
const COVERS_CACHE = 'hibr-covers-v1'; // preserved across versions: covers never refetch on update
const PAGES_CACHE_MAX = 120;
const SHELL_CACHE = `hibr-shell-${CACHE_VERSION}`;
const RUNTIME_CACHE = `hibr-runtime-${CACHE_VERSION}`;

const SHELL_URLS = [
  '/',
  '/index.html',
  '/app.js?v=23',
  '/styles.css?v=23',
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
            && key !== SHELL_CACHE && key !== RUNTIME_CACHE
            && key !== PAGES_CACHE && key !== COVERS_CACHE)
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

/* ---- chapter page images: bounded cache-first offline store ---- */

const PAGE_IMAGE_RE = /^\/api\/chapters\/[^/]+\/pages\/\d+$/;

function pageCacheKey(url) {
  // Key without the PIN or cache-buster so retries/re-renders update the
  // same entry and the PIN never sits in cache storage. ?v=/ ?src= stay:
  // original and Arabic pages are different images.
  const key = new URL(url.href);
  key.searchParams.delete('pin');
  key.searchParams.delete('r');
  return key.href;
}

async function trimPagesCache(cache) {
  const keys = await cache.keys();
  const excess = keys.length - PAGES_CACHE_MAX;
  if (excess <= 0) return;
  // Cache keys come back in insertion order: oldest first.
  await Promise.all(keys.slice(0, excess).map((key) => cache.delete(key)));
}

async function pageImage(request, url) {
  const cache = await caches.open(PAGES_CACHE);
  const key = pageCacheKey(url);
  const bust = url.searchParams.has('r');
  if (!bust) {
    const cached = await cache.match(key);
    if (cached) return cached;
  }
  let response;
  try {
    response = await fetch(request);
  } catch (err) {
    const cached = await cache.match(key);
    if (cached) return cached;
    throw err;
  }
  const type = response.headers.get('Content-Type') || '';
  if (response.ok && type.startsWith('image/')) {
    try {
      await cache.put(key, response.clone());
      await trimPagesCache(cache);
    } catch {
      /* quota etc.: serving the page matters more than caching it */
    }
  }
  return response;
}

/* ---- Web Push: new-chapter notifications on the phone ---- */

function pushTarget(rawUrl) {
  const value = typeof rawUrl === 'string' && rawUrl.trim() ? rawUrl.trim() : '#/';
  if (/^https?:\/\//i.test(value)) {
    try {
      const parsed = new URL(value);
      if (parsed.origin === self.location.origin) {
        return { target: parsed.pathname + parsed.search + parsed.hash,
          hash: parsed.hash || '#/' };
      }
    } catch { /* fall through to home */ }
    return { target: '/', hash: '#/' };
  }
  if (value.startsWith('#')) return { target: '/' + value, hash: value };
  if (value.startsWith('/')) {
    const hashAt = value.indexOf('#');
    return { target: value, hash: hashAt >= 0 ? value.slice(hashAt) : '#/' };
  }
  return { target: '/#/' + value.replace(/^\/+/, ''), hash: '#/' + value.replace(/^\/+/, '') };
}

self.addEventListener('push', (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    try {
      const text = event.data ? event.data.text() : '';
      payload = text ? { body: text } : {};
    } catch {
      payload = {};
    }
  }
  if (!payload || typeof payload !== 'object') payload = {};
  const title = payload.title || 'حِبْر';
  const { target, hash } = pushTarget(payload.url);
  event.waitUntil(self.registration.showNotification(title, {
    body: payload.body || 'نزل فصل جديد لمانغا تتابعها.',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    lang: 'ar',
    dir: 'rtl',
    tag: payload.tag || 'hibr-new-chapter',
    data: { url: target, hash },
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const { target, hash } = pushTarget(data.hash || data.url);
  event.waitUntil((async () => {
    const clients = await self.clients.matchAll({
      type: 'window', includeUncontrolled: true,
    });
    const own = clients.filter((client) => {
      try { return new URL(client.url).origin === self.location.origin; }
      catch { return false; }
    });
    // Prefer a tab already running the SPA: focus it and hand it the
    // hash route (app.js listens for this message); no reload needed.
    const appClient = own.find((client) => {
      const path = new URL(client.url).pathname;
      return path === '/' || path === '/index.html';
    });
    if (appClient) {
      await appClient.focus();
      appClient.postMessage({ type: 'hibr:navigate', url: hash });
      return;
    }
    if (own.length && typeof own[0].navigate === 'function') {
      const navigated = await own[0].navigate(target).catch(() => null);
      if (navigated) { await navigated.focus(); return; }
    }
    await self.clients.openWindow(target);
  })());
});

self.addEventListener('pushsubscriptionchange', (event) => {
  // The browser rotated the subscription: re-subscribe with the same
  // options. app.js re-syncs the new endpoint to the server on load
  // (the worker has no access to the account token).
  const options = event.oldSubscription && event.oldSubscription.options;
  if (!options || !options.applicationServerKey) return;
  event.waitUntil(
    self.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: options.applicationServerKey,
    }).catch(() => { /* app.js will surface the opt-in state again */ }),
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith('/api/covers/')) {
    // Covers are immutable: cache-first, no revalidation round-trip.
    event.respondWith((async () => {
      const cache = await caches.open(COVERS_CACHE);
      const cached = await cache.match(request);
      if (cached) return cached;
      const response = await fetch(request);
      if (response.ok) {
        await cache.put(request, response.clone());
        const keys = await cache.keys();
        if (keys.length > 400) await Promise.all(keys.slice(0, keys.length - 400).map((k) => cache.delete(k)));
      }
      return response;
    })());
    return;
  }

  if (PAGE_IMAGE_RE.test(url.pathname)) {
    event.respondWith(pageImage(request, url).catch(
      () => new Response('الصفحة غير متاحة دون اتصال', {
        status: 503,
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
      }),
    ));
    return;
  }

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
