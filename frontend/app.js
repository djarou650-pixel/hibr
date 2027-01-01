'use strict';

/* ==========================================================================
   حِبْر — Hibr frontend (vanilla SPA, RTL)
   ========================================================================== */

const API_BASE = window.HIBR_API_BASE || '';
const API = API_BASE + '/api';
const ANIME_X_URL = 'https://www.facebook.com/AnimeX111';

function animeXBanner() {
  return el('section', { class: 'account-cta animex-banner' },
    el('div', { class: 'animex-banner-text' },
      el('h3', {}, 'تابعنا على ANIME X'),
      el('p', {}, 'أخبار الأنمي والمانغا ونظريات الفصول الجديدة على صفحتنا في فيسبوك.')),
    el('a', { class: 'btn btn-primary btn-lg btn-animex', href: ANIME_X_URL, target: '_blank',
      rel: 'noopener', 'aria-label': 'تابع ANIME X على فيسبوك' },
      icon('facebook'), 'تابع ANIME X'));
}

/* --------------------------------------------------------------------------
   Tiny DOM helpers
   -------------------------------------------------------------------------- */

function appendChildren(node, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false || c === true) continue;
    node.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return node;
}

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === 'class') node.className = v;
      else if (k === 'html') node.innerHTML = v;
      else if (k === 'dataset') Object.assign(node.dataset, v);
      else if (k === 'style' && typeof v === 'object') Object.assign(node.style, v);
      else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
      else if (k in node && !k.includes('-')) {
        try {
          node[k] = v;
        } catch {
          node.setAttribute(k, String(v));
        }
      } else {
        node.setAttribute(k, v === true ? '' : String(v));
      }
    }
  }
  appendChildren(node, children);
  return node;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function icon(name, cls = '') {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', `icon ${cls}`.trim());
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

function toast(message, type = 'info') {
  const root = document.getElementById('toast-root');
  if (!root) return;
  while (root.children.length >= 4) root.firstElementChild.remove();
  const ico = type === 'success' ? 'check' : type === 'error' ? 'alert' : 'info';
  const close = el('button', { class: 'toast-close', type: 'button', 'aria-label': 'إغلاق التنبيه',
    style: { background: 'none', border: '0', color: 'inherit', cursor: 'pointer',
      marginInlineStart: 'auto', padding: '2px', display: 'inline-flex' } }, icon('x'));
  const node = el('div', { class: `toast ${type}`, role: type === 'error' ? 'alert' : 'status' },
    icon(ico), el('span', {}, message), close);
  let timer = null;
  const dismiss = () => {
    clearTimeout(timer);
    node.classList.add('out');
    setTimeout(() => node.remove(), 280);
  };
  close.addEventListener('click', dismiss);
  root.append(node);
  timer = setTimeout(dismiss, type === 'error' ? 5600 : 3800);
}

/* --------------------------------------------------------------------------
   Shared helpers for the newer surfaces (discover / rankings / latest /
   history / rating / similar / admin stats). Everything here parses API
   payloads tolerantly: a bare array, {items:[...]}, {results:[...]} and
   friends are all accepted, and a missing endpoint (404) degrades to a
   graceful Arabic empty state instead of breaking the page.
   -------------------------------------------------------------------------- */

function storageGet(key, fallback = '') {
  try {
    const v = localStorage.getItem(key);
    return v == null ? fallback : v;
  } catch {
    return fallback;
  }
}

function storageSet(key, value) {
  try {
    if (value == null || value === '') localStorage.removeItem(key);
    else localStorage.setItem(key, String(value));
  } catch { /* storage may be unavailable */ }
}

/* ---- theme (light cream default like the original design; dark opt-in) ---- */

function getTheme() {
  return storageGet('hibr.theme2', 'light') === 'dark' ? 'dark' : 'light';
}

function applyTheme(theme, save = false) {
  const next = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  if (save) storageSet('hibr.theme2', next);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', next === 'light' ? '#f7f1e6' : '#1b1916');
  const btn = document.getElementById('nav-theme');
  if (btn) {
    const isLight = next === 'light';
    btn.setAttribute('aria-label', isLight ? 'التبديل إلى الوضع الداكن' : 'التبديل إلى الوضع الفاتح');
    btn.setAttribute('aria-pressed', String(isLight));
    btn.title = isLight ? 'المظهر: فاتح — اضغط للداكن' : 'المظهر: داكن — اضغط للفاتح';
  }
  return next;
}

function toggleTheme() {
  const next = applyTheme(getTheme() === 'light' ? 'dark' : 'light', true);
  toast(next === 'light' ? 'الوضع الفاتح مفعّل.' : 'الوضع الداكن مفعّل.', 'info');
}

/* ---- tolerant payload parsing ---- */

function asItems(data) {
  if (Array.isArray(data)) return data;
  if (!data || typeof data !== 'object') return [];
  for (const key of ['items', 'results', 'rankings', 'chapters', 'similar', 'latest', 'manga', 'data']) {
    if (Array.isArray(data[key])) return data[key];
    if (data[key] && typeof data[key] === 'object') {
      const nested = asItems(data[key]);
      if (nested.length) return nested;
    }
  }
  return [];
}

function asTotalPages(data, items, page) {
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    const direct = Number(data.total_pages ?? data.pages ?? data.page_count ?? data.last_page);
    if (Number.isFinite(direct) && direct > 0) return Math.floor(direct);
    const total = Number(data.total ?? data.count ?? data.total_count);
    const per = Number(data.per_page ?? data.page_size ?? data.limit) || (items.length || 24);
    if (Number.isFinite(total) && total > 0 && per > 0) return Math.max(1, Math.ceil(total / per));
    if (data.has_next || data.next) return page + 1;
  }
  return page;
}

function asTotalCount(data, items) {
  if (data && typeof data === 'object' && !Array.isArray(data)) {
    const total = Number(data.total ?? data.count ?? data.total_count);
    if (Number.isFinite(total) && total >= 0) return total;
  }
  return items.length;
}

/** Unwrap {manga:{...}, ...} / {id|manga_id, ...} into one manga-ish object. */
function normalizeManga(raw) {
  if (!raw || typeof raw !== 'object') return { id: '', title: 'بدون عنوان' };
  const inner = raw.manga && typeof raw.manga === 'object' ? raw.manga : {};
  const m = { ...inner, ...raw };
  delete m.manga;
  if (m.id == null) m.id = raw.manga_id ?? inner.id ?? '';
  if (raw.manga_title) {
    // Chapter-shaped rows (latest/continue): title is the chapter's, not the manga's.
    m.chapter_title = m.chapter_title || (raw.title !== raw.manga_title ? raw.title : '');
    m.title = raw.manga_title;
    m.title_ar = raw.manga_title_ar || m.title_ar || '';
  } else if (!m.title && !m.title_ar) {
    m.title = inner.title || raw.name || '';
    m.title_ar = inner.title_ar || '';
  }
  if (!m.cover_url) m.cover_url = raw.cover || raw.cover_remote || inner.cover_url || inner.cover_remote || '';
  if (!m.tags && Array.isArray(raw.genres)) m.tags = raw.genres;
  if (!m.tags && raw.genre) m.tags = [raw.genre];
  return m;
}

function ratingOf(m) {
  if (!m) return null;
  const r = m.rating;
  const candidates = [
    m.average_rating, m.rating_average, m.avg_rating,
    r && typeof r === 'object' ? (r.average ?? r.avg ?? r.value) : r,
  ];
  for (const c of candidates) {
    const n = Number(c);
    if (Number.isFinite(n) && n > 0) return Math.min(5, n);
  }
  return null;
}

function ratingCountOf(m) {
  if (!m) return 0;
  const r = m.rating && typeof m.rating === 'object' ? m.rating : {};
  const n = Number(m.ratings_count ?? m.rating_count ?? r.count ?? r.total ?? 0);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

function viewsOf(m) {
  if (!m) return 0;
  const n = Number(m.views ?? m.view_count ?? m.reads ?? m.read_count ?? m.popularity ?? m.chapters_read ?? 0);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function fmtCompact(n) {
  const v = Number(n) || 0;
  if (v >= 1000000) return `${(v / 1000000).toFixed(1).replace(/\.0$/, '')}م`;
  if (v >= 1000) return `${(v / 1000).toFixed(1).replace(/\.0$/, '')}ألف`;
  return String(v);
}

function timeAgo(iso) {
  if (!iso) return '';
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return '';
  const diff = Date.now() - t;
  if (diff < 60 * 1000) return 'الآن';
  const mins = Math.floor(diff / 60000);
  if (mins < 60) return mins === 1 ? 'منذ دقيقة' : mins === 2 ? 'منذ دقيقتين' : `منذ ${mins} دقيقة`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return hours === 1 ? 'منذ ساعة' : hours === 2 ? 'منذ ساعتين' : `منذ ${hours} ساعة`;
  const days = Math.floor(hours / 24);
  if (days < 30) return days === 1 ? 'منذ يوم' : days === 2 ? 'منذ يومين' : `منذ ${days} يومًا`;
  const months = Math.floor(days / 30);
  if (months < 12) return months === 1 ? 'منذ شهر' : months === 2 ? 'منذ شهرين' : `منذ ${months} أشهر`;
  const years = Math.floor(months / 12);
  return years === 1 ? 'منذ سنة' : years === 2 ? 'منذ سنتين' : `منذ ${years} سنوات`;
}

/** GET that never throws: returns {data} or {error} (404 included). */
async function apiSafe(path) {
  try {
    return { data: await api(path), error: null };
  } catch (e) {
    return { data: null, error: e };
  }
}

function emptyState(title, message, action) {
  return el('div', { class: 'empty' },
    el('div', { class: 'empty-art', 'aria-hidden': 'true' }, 'ح'),
    el('h3', {}, title),
    message ? el('p', {}, message) : null,
    action || null);
}

function skeletonGrid(count = 12) {
  return el('div', { class: 'manga-grid', 'aria-hidden': 'true' },
    Array.from({ length: count }, () =>
      el('div', {},
        el('div', { class: 'skeleton skeleton-cover' }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '82%' } }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '52%' } }))));
}

function skeletonRows(count = 6) {
  return el('div', { class: 'rank-list', 'aria-hidden': 'true' },
    Array.from({ length: count }, () =>
      el('div', { class: 'rank-item' },
        el('div', { class: 'skeleton', style: { width: '52px', height: '72px', borderRadius: '8px' } }),
        el('div', { style: { flex: '1' } },
          el('div', { class: 'skeleton skeleton-line', style: { width: '55%' } }),
          el('div', { class: 'skeleton skeleton-line', style: { width: '35%' } })))));
}

function sectionHead(title, opts = {}) {
  return el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, title,
      opts.count != null ? el('span', { class: 'section-count' }, String(opts.count)) : null),
    opts.link
      ? el('a', { class: 'btn btn-ghost btn-sm', href: opts.link.href }, opts.link.label, icon('chevron-left'))
      : (opts.note ? el('span', { class: 'chip chip-soft' }, opts.note) : null));
}

/** Generic manga card used by discover / similar / rankings grids. */
const cardCache = new Map();
function mangaCardGeneric(raw, opts = {}) {
  const item = normalizeManga(raw);
  if (item.id) cardCache.set(String(item.id), item);
  const title = displayTitle(item);
  const rating = ratingOf(item);
  const card = el('article', {
    class: 'manga-card' + (opts.compact ? ' home-card' : ''),
    role: 'link',
    tabindex: '0',
    'aria-label': title,
    onclick: () => {
      if (item.in_library || item.chapters_count) openManga(item.id);
      else addManga(item);
    },
    onkeydown: (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        if (item.in_library || item.chapters_count) openManga(item.id);
        else addManga(item);
      }
    },
  });
  const cover = el('div', { class: 'cover-wrap' }, coverNode(item, { eager: Boolean(opts.eager) }));
  if (item.in_library) cover.append(el('span', { class: 'badge' }, icon('check'), 'في مكتبتي'));
  if (item.favorite) cover.append(el('span', { class: 'badge badge-fav' }, '★ مفضلة'));
  if (item.new_count > 0) cover.append(el('span', { class: 'badge' }, `+${item.new_count} جديد`));
  if (rating) cover.append(el('span', { class: 'badge badge-rating', title: 'تقييم القراء' }, `★ ${rating.toFixed(1)}`));
  card.append(cover, el('div', { class: 'manga-title', title }, title));

  const meta = [];
  if (item.year) meta.push(String(item.year));
  if (item.status) meta.push(MANGA_STATUS[item.status] || item.status);
  if (item.chapters_count) meta.push(`${item.chapters_count} فصلًا`);
  else if (item.latest_chapter_number || item.last_chapter) {
    meta.push(`آخر فصل ${item.latest_chapter_number || item.last_chapter}`);
  }
  if (meta.length) {
    card.append(el('div', { class: 'manga-meta' },
      meta.flatMap((m, i) => (i ? [el('span', { class: 'dot' }), m] : [m]))));
  }
  const tags = (item.tags || []).slice(0, 3);
  if (tags.length && !opts.compact) {
    card.append(el('div', { class: 'result-tags' }, tags.map((t) =>
      el('button', {
        class: 'tag-mini chip', type: 'button',
        title: `تصفح تصنيف ${t}`,
        onclick: (e) => {
          e.stopPropagation();
          location.hash = `#/discover?genre=${encodeURIComponent(t)}`;
        },
      }, t))));
  }
  if (!opts.compact) {
    const action = el('button', {
      class: 'btn btn-sm ' + (item.in_library ? 'btn-dark' : 'btn-primary'),
      type: 'button',
      'aria-label': item.in_library ? `فتح صفحة ${title}` : `إضافة ${title} إلى المكتبة`,
      onclick: async (e) => {
        e.stopPropagation();
        if (item.in_library || item.chapters_count) { openManga(item.id); return; }
        action.disabled = true;
        await addManga(item);
        action.disabled = false;
        if (item.in_library) {
          action.className = 'btn btn-sm btn-dark';
          action.replaceChildren(icon('book'), 'فتح الصفحة');
        }
      },
    }, item.in_library ? icon('book') : icon('plus'),
      item.in_library ? 'فتح الصفحة' : 'أضف إلى المكتبة');
    card.append(el('div', { class: 'result-actions' }, action));
  }
  return card;
}

/* ---- on-device reading history (merges with the account history) ---- */

function getLocalHistory() {
  try {
    const rows = JSON.parse(storageGet('hibr.history', '[]'));
    return Array.isArray(rows) ? rows.filter((r) => r && r.manga_id != null) : [];
  } catch {
    return [];
  }
}

function recordLocalHistory(reader) {
  try {
    const ch = reader.ch || {};
    const manga = ch.manga || {};
    if (manga.id == null || manga.id === '') return;
    const rows = getLocalHistory().filter((r) => String(r.manga_id) !== String(manga.id));
    rows.unshift({
      manga_id: manga.id,
      title: manga.title || '',
      title_ar: manga.title_ar || '',
      cover_url: manga.cover_url || '',
      chapter_id: ch.id,
      number: ch.number,
      last_read_at: new Date().toISOString(),
    });
    storageSet('hibr.history', JSON.stringify(rows.slice(0, 50)));
  } catch { /* best effort */ }
}

applyTheme(getTheme());

function getPin() {
  try {
    return localStorage.getItem('hibr.pin') || '';
  } catch {
    return '';
  }
}

function setPin(pin) {
  try {
    if (pin) localStorage.setItem('hibr.pin', pin);
    else localStorage.removeItem('hibr.pin');
  } catch {
    /* storage may be unavailable */
  }
}

function getToken() {
  try { return localStorage.getItem('hibr.token') || ''; } catch { return ''; }
}
function setToken(token) {
  if (typeof clearApiCache === 'function') clearApiCache();
  try {
    if (token) localStorage.setItem('hibr.token', token);
    else localStorage.removeItem('hibr.token');
  } catch { /* storage may be unavailable */ }
}

function withPin(url) {
  const pin = getPin();
  if (!pin) return url;
  return url + (url.includes('?') ? '&' : '?') + 'pin=' + encodeURIComponent(pin);
}

function requestPin(message) {
  for (let i = 0; i < 3; i++) {
    let value = null;
    try {
      value = window.prompt(message || 'هذا الخادم محمي برمز دخول. أدخل الرمز (PIN):', '');
    } catch {
      value = null;
    }
    if (value == null) return false;
    value = value.trim();
    if (!value) continue;
    setPin(value);
    return true;
  }
  return false;
}


/* Client response cache: section switches render instantly from memory;
   stale entries refresh in background. Keyed by auth state. */
const apiCache = new Map();
const CACHEABLE = ['/home','/discover','/latest-chapters','/rankings','/library','/me/profile','/me/history'];
function cacheKey(path){ return path + '|' + (getToken() ? 'u' : 'g'); }
function clearApiCache(){ apiCache.clear(); }
function hasCachedApi(path){ const h=apiCache.get(cacheKey(path)); return Boolean(h && Date.now()-h.at<600000); }

async function api(path, opts = {}, retried = false) {
  const { method = 'GET', body, fresh = false } = opts;
  const cacheable = method === 'GET' && !fresh && CACHEABLE.some((p) => path === p || path.startsWith(p + '?') || path.startsWith(p + '/'));
  if (cacheable && !retried) {
    const hit = apiCache.get(cacheKey(path));
    if (hit) {
      const age = Date.now() - hit.at;
      if (age < 90000) return JSON.parse(JSON.stringify(hit.data));
      if (age < 600000 && !hit.refreshing) {
        hit.refreshing = true;
        api(path, { fresh: true }).then((d) => apiCache.set(cacheKey(path), { data: d, at: Date.now() }))
          .catch(() => { hit.refreshing = false; });
        return JSON.parse(JSON.stringify(hit.data));
      }
    }
  }
  const data = await apiFetch(path, { method, body }, retried);
  if (cacheable) apiCache.set(cacheKey(path), { data: JSON.parse(JSON.stringify(data)), at: Date.now() });
  if (method !== 'GET') clearApiCache();
  return data;
}

async function apiFetch(path, { method = 'GET', body } = {}, retried = false) {
  const init = { method, headers: {} };
  const pin = getPin();
  if (pin) init.headers['X-Hibr-Pin'] = pin;
  const token = getToken();
  if (token) init.headers.Authorization = 'Bearer ' + token;
  if (body !== undefined) {
    if (body instanceof FormData) {
      init.body = body; // browser sets multipart boundary
    } else {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
  }
  let resp;
  try {
    resp = await fetch(API + path, init);
  } catch {
    const err = new Error('تعذّر الاتصال بالخادم. تأكد من أن تطبيق حِبْر يعمل.');
    err.network = true;
    throw err;
  }
  let data = null;
  try {
    data = await resp.json();
  } catch {
    /* non-json */
  }
  if (resp.status === 401 && data && data.pin_required && !retried) {
    setPin('');
    if (requestPin(data.detail)) return apiFetch(path, { method, body }, true);
    const pinErr = new Error(data.detail || 'هذا الخادم محمي برمز دخول');
    pinErr.status = resp.status;
    throw pinErr;
  }
  if (resp.status === 401 && token && !path.startsWith('/auth/login')
      && !path.startsWith('/auth/register') && !(data && data.pin_required)) {
    setToken('');
    if (state.user) {
      state.user = null;
      updateAccountNav();
      toast('انتهت جلستك، سجّل الدخول من جديد للمتابعة من نفس الصفحة.', 'info');
      openAuthModal('login');
    }
  }
  if (!resp.ok) {
    let msg = data && (data.detail || data.message);
    if (msg && typeof msg !== 'string') msg = JSON.stringify(msg);
    const err = new Error(msg || `خطأ غير متوقع (${resp.status})`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

/* --------------------------------------------------------------------------
   Formatting helpers
   -------------------------------------------------------------------------- */

function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  try {
    return d.toLocaleDateString('ar', { numberingSystem: 'latn', year: 'numeric', month: 'short', day: 'numeric' });
  } catch {
    return d.toISOString().slice(0, 10);
  }
}

function cleanTitle(t) {
  let s = String(t || '').trim();
  if (!s || /^[-—–_\s]+$/.test(s) || s.toLowerCase() === 'null') return '';
  // Source titles sometimes mix Arabic + Japanese/Korean segments:
  // keep the Arabic segment(s) only.
  const parts = s.split(/[,،|/]/).map((x) => x.trim()).filter(Boolean);
  if (parts.length > 1) {
    const arabic = parts.filter((x) => /[\u0600-\u06FF]/.test(x));
    const cjk = parts.some((x) => /[\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]/.test(x));
    if (arabic.length && cjk) s = arabic.join('، ');
  }
  return s;
}

function displayTitle(m) {
  if (!m) return 'بدون عنوان';
  return cleanTitle(m.title_ar) || cleanTitle(m.title) || 'بدون عنوان';
}

function firstLetter(s) {
  const t = String(s || '').trim();
  return t ? Array.from(t)[0] : 'ح';
}

const MANGA_STATUS = {
  ongoing: 'مستمرة',
  completed: 'مكتملة',
  hiatus: 'متوقفة مؤقتًا',
  cancelled: 'ملغاة',
};

const LANG_LABEL = {
  ar: 'العربية',
  en: 'الإنجليزية',
  ja: 'اليابانية',
  ko: 'الكورية',
  zh: 'الصينية',
};

function langLabel(code) {
  return LANG_LABEL[code] || (code ? String(code).toUpperCase() : '—');
}

function coverNode(manga, opts = {}) {
  const title = displayTitle(manga);
  const fallback = () => el('div', { class: 'cover-fallback', 'aria-hidden': 'true' }, firstLetter(manga.title_ar || title));
  const src = manga.cover_url || manga.cover_remote;
  if (!src) return fallback();
  // width/height reserve the 2:3 box before load (no layout shift);
  // only the hero/featured cover is eager + high priority, the rest lazy.
  const img = el('img', {
    src,
    alt: `غلاف ${title}`,
    width: 300,
    height: 450,
    loading: opts.eager ? 'eager' : 'lazy',
    fetchpriority: opts.eager ? 'high' : 'low',
    decoding: 'async',
    onerror: (e) => {
      const imgEl = e.currentTarget;
      const parent = imgEl.parentElement;
      imgEl.remove();
      if (parent && !parent.querySelector('.cover-fallback')) parent.prepend(fallback());
    },
  });
  return img;
}

function progressBar(pct) {
  const value = Math.max(0, Math.min(100, Number(pct) || 0));
  return el('div', { class: 'progress', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(value) }, el('i', { style: { width: value + '%' } }));
}

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} بايت`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} ك.ب`;
  if (v < 1024 * 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(1)} م.ب`;
  return `${(v / (1024 * 1024 * 1024)).toFixed(2)} غ.ب`;
}

function notifyUser(title, body, opts = {}) {
  // Inside the Android app use the native notification bridge when present.
  try {
    if (window.HibrAndroid && typeof window.HibrAndroid.notify === 'function') {
      window.HibrAndroid.notify(String(title || 'حِبْر'), String(body || ''));
      return;
    }
  } catch {
    /* fall back to the browser Notification API */
  }
  try {
    if ('Notification' in window && Notification.permission === 'granted') {
      const n = new Notification(title, { body, icon: '/icon-192.png', lang: 'ar', dir: 'rtl', tag: opts.tag });
      n.onclick = () => {
        try { window.focus(); n.close(); } catch { /* */ }
      };
    }
  } catch {
    /* notifications are best-effort */
  }
}

/* --------------------------------------------------------------------------
   Web Push opt-in (phone notifications for new chapters)
   Server contract: GET /api/push/vapid-public-key, POST /api/push/subscribe,
   POST /api/push/unsubscribe, GET /api/push/status. The service worker
   (sw.js) shows the notification and routes clicks back into the SPA.
   -------------------------------------------------------------------------- */

function pushSupported() {
  return 'serviceWorker' in navigator && 'PushManager' in window
    && 'Notification' in window && !window.HIBR_NO_SW;
}

function isIosDevice() {
  return /iphone|ipad|ipod/i.test(navigator.userAgent || '')
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

function isStandaloneApp() {
  return Boolean(window.matchMedia
    && window.matchMedia('(display-mode: standalone)').matches)
    || window.navigator.standalone === true;
}

function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = window.atob(base64);
  const output = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) output[i] = raw.charCodeAt(i);
  return output;
}

async function getPushRegistration() {
  let registration = await navigator.serviceWorker.getRegistration();
  if (!registration
      && (location.protocol === 'https:'
        || ['localhost', '127.0.0.1'].includes(location.hostname))) {
    registration = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  }
  if (!registration) throw new Error('تعذّر تجهيز إشعارات الهاتف على هذا المتصفح.');
  // pushManager.subscribe needs an active worker; ready resolves with it.
  const ready = await Promise.race([
    navigator.serviceWorker.ready,
    new Promise((resolve) => setTimeout(() => resolve(registration), 4000)),
  ]);
  return ready || registration;
}

function pushSubscriptionBody(subscription) {
  const json = subscription && typeof subscription.toJSON === 'function'
    ? subscription.toJSON() : {};
  const keys = json.keys || {};
  return {
    endpoint: subscription.endpoint,
    keys: { p256dh: keys.p256dh || '', auth: keys.auth || '' },
  };
}

let pushSyncInFlight = null;
let pushSyncedFor = '';

/** Re-register an existing subscription with the server (login / load). */
async function syncPushSubscription() {
  if (!state.user || !pushSupported() || Notification.permission !== 'granted') return;
  if (pushSyncInFlight) return pushSyncInFlight;
  pushSyncInFlight = (async () => {
    try {
      const registration = await getPushRegistration();
      const subscription = await registration.pushManager.getSubscription();
      if (!subscription) return;
      const marker = `${state.user.username}|${subscription.endpoint}`;
      if (pushSyncedFor === marker) return;
      await api('/push/subscribe', {
        method: 'POST', body: pushSubscriptionBody(subscription),
      });
      pushSyncedFor = marker;
    } catch {
      /* best effort: the opt-in box shows the real state */
    }
  })();
  try { await pushSyncInFlight; } finally { pushSyncInFlight = null; }
}

/**
 * «إشعارات الهاتف عند نزول فصل جديد» box, shared by the notifications
 * modal and the profile page. States: unsupported (with the iOS install
 * hint), permission denied, subscribed (button stops it), not subscribed
 * (button enables it), plus guest / server-not-configured.
 */
function buildPushOptIn(opts = {}) {
  const status = el('p', { class: 'push-optin-status', role: 'status' }, 'جارٍ التحقق من حالة الإشعارات…');
  const actionBtn = el('button', {
    class: 'btn btn-primary btn-sm push-optin-btn', type: 'button', disabled: true,
  }, icon('bell'), 'تفعيل إشعارات الهاتف');
  const box = el('section', {
    class: 'push-optin' + (opts.card ? ' profile-card' : ''),
    'aria-label': 'إشعارات الهاتف عند نزول فصل جديد',
  },
    el('div', { class: 'push-optin-head' }, icon('bell'),
      el('h3', { class: 'push-optin-title' }, 'إشعارات الهاتف عند نزول فصل جديد')),
    status,
    el('div', { class: 'push-optin-actions' }, actionBtn));
  let mode = 'loading';
  let busy = false;
  let lastDraw = null;

  const draw = (nextMode, message, buttonLabel, buttonDisabled) => {
    mode = nextMode;
    lastDraw = [nextMode, message, buttonLabel, buttonDisabled];
    status.textContent = message;
    actionBtn.replaceChildren(icon('bell'), buttonLabel);
    actionBtn.disabled = Boolean(buttonDisabled) || busy;
    actionBtn.classList.toggle('btn-primary', nextMode !== 'subscribed');
    actionBtn.classList.toggle('btn-ghost', nextMode === 'subscribed');
    box.dataset.state = nextMode;
  };

  const refresh = async () => {
    if (!pushSupported()) {
      draw('unsupported',
        (window.HibrAndroid && typeof window.HibrAndroid.notify === 'function')
          ? 'أنت داخل تطبيق حِبْر على أندرويد: تصلك إشعارات الفصول الجديدة من التطبيق نفسه، ولا حاجة لتفعيل إشعارات المتصفح هنا.'
          : isIosDevice() && !isStandaloneApp()
          ? 'على آيفون/آيباد: ثبّت حِبْر على الشاشة الرئيسية أولًا (زر المشاركة ← «إضافة إلى الشاشة الرئيسية»)، ثم افتحه من الأيقونة وفعّل الإشعارات من هنا.'
          : 'متصفحك لا يدعم إشعارات الهاتف. جرّب متصفحًا حديثًا، أو ثبّت حِبْر كتطبيق على جهازك.',
        'غير مدعوم على هذا الجهاز', true);
      return;
    }
    if (!state.user) {
      draw('guest',
        'سجّل الدخول أولًا لتصلك إشعارات الفصول الجديدة لمانغا مكتبتك على هذا الهاتف.',
        'سجّل الدخول لتفعيل الإشعارات', false);
      return;
    }
    if (Notification.permission === 'denied') {
      draw('denied',
        'إشعارات حِبْر محظورة في إعدادات المتصفح. اسمح بها من إعدادات الموقع/الإشعارات ثم عُد إلى هنا.',
        'الإشعارات محظورة في المتصفح', true);
      return;
    }
    try {
      const registration = await getPushRegistration();
      const subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        // Make sure the server knows this endpoint (e.g. after rotation).
        syncPushSubscription();
        draw('subscribed',
          'مفعّلة على هذا الجهاز ✓ سيصلك إشعار عند نزول فصل جديد لمانغا تتابعها، حتى وحِبْر مغلق.',
          'إيقاف إشعارات الهاتف', false);
      } else {
        draw('unsubscribed',
          'فعّلها ليصلك إشعار على هاتفك فور نزول فصل جديد لمانغا في مكتبتك، حتى وحِبْر مغلق.',
          'تفعيل إشعارات الهاتف', false);
      }
    } catch (e) {
      draw('error', e.message || 'تعذّر التحقق من حالة الإشعارات.', 'إعادة المحاولة', false);
    }
  };

  const enable = async () => {
    if (!requireLogin('سجّل الدخول أولًا لتفعيل إشعارات الهاتف.')) return;
    const keyInfo = await api('/push/vapid-public-key');
    if (!keyInfo || !keyInfo.configured || !keyInfo.public_key) {
      toast('إشعارات الهاتف غير مفعّلة على الخادم بعد. جرّب لاحقًا.', 'error');
      draw('unconfigured',
        'إشعارات الهاتف غير مفعّلة على الخادم بعد. سنُعلمك هنا عند تفعيلها.',
        'غير متاحة حاليًا', true);
      return;
    }
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      toast('لم يُسمح بالإشعارات. فعّلها من إعدادات المتصفح إن غيّرت رأيك.', 'info');
      await refresh();
      return;
    }
    const registration = await getPushRegistration();
    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(keyInfo.public_key),
      });
    }
    try {
      await api('/push/subscribe', {
        method: 'POST', body: pushSubscriptionBody(subscription),
      });
    } catch (e) {
      // Don't leave an orphan subscription the server doesn't know about.
      try { await subscription.unsubscribe(); } catch { /* */ }
      throw e;
    }
    pushSyncedFor = `${state.user.username}|${subscription.endpoint}`;
    toast('فُعّلت إشعارات الهاتف ✓ سيصلك تنبيه عند نزول فصل جديد.', 'success');
    await refresh();
  };

  const disable = async () => {
    const registration = await getPushRegistration();
    const subscription = await registration.pushManager.getSubscription();
    if (subscription) {
      await api('/push/unsubscribe', {
        method: 'POST', body: { endpoint: subscription.endpoint },
      });
      await subscription.unsubscribe();
      pushSyncedFor = '';
    }
    toast('أُوقفت إشعارات الهاتف على هذا الجهاز.', 'success');
    await refresh();
  };

  actionBtn.addEventListener('click', async () => {
    if (busy) return;
    if (mode === 'guest') {
      requireLogin('سجّل الدخول أولًا لتفعيل إشعارات الهاتف.');
      return;
    }
    busy = true;
    actionBtn.disabled = true;
    actionBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ التنفيذ…');
    try {
      if (mode === 'subscribed') await disable();
      else await enable();
    } catch (e) {
      toast(e.message || 'تعذّر تحديث إشعارات الهاتف.', 'error');
      await refresh();
    }
    busy = false;
    if (lastDraw) draw(...lastDraw);
  });

  refresh();
  return box;
}

/* --------------------------------------------------------------------------
   Offline chapter store (IndexedDB)
   Saved pages live on the device and are used by the reader when the server is
   unreachable (or instantly when available).
   -------------------------------------------------------------------------- */

const offlineDb = (() => {
  let dbPromise = null;
  const pageKey = (chapterId, version, index) => `${Number(chapterId)}|${version}|${index}`;

  function open() {
    if (!('indexedDB' in window)) return Promise.reject(new Error('التخزين المحلي غير مدعوم'));
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      let req;
      try {
        req = indexedDB.open('hibr-offline', 1);
      } catch (e) {
        reject(e);
        return;
      }
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains('chapters')) db.createObjectStore('chapters', { keyPath: 'id' });
        if (!db.objectStoreNames.contains('pages')) db.createObjectStore('pages', { keyPath: 'key' });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('تعذّر فتح التخزين المحلي'));
    });
    dbPromise.catch(() => { dbPromise = null; });
    return dbPromise;
  }

  function tx(store, mode, fn) {
    return open().then((db) => new Promise((resolve, reject) => {
      let result;
      try {
        const t = db.transaction(store, mode);
        const os = t.objectStore(store);
        result = fn(os, t);
        t.oncomplete = () => {
          try {
            resolve(result && typeof result === 'object' && 'result' in result ? result.result : result);
          } catch {
            resolve(undefined);
          }
        };
        t.onerror = () => reject(t.error || new Error('خطأ في التخزين المحلي'));
        t.onabort = () => reject(t.error || new Error('أُلغيت عملية التخزين'));
      } catch (e) {
        reject(e);
      }
    }));
  }

  return {
    pageKey,
    async putChapter(meta) {
      return tx('chapters', 'readwrite', (os) => os.put(meta));
    },
    async getChapter(id) {
      return tx('chapters', 'readonly', (os) => os.get(Number(id)));
    },
    async listChapters() {
      return tx('chapters', 'readonly', (os) => os.getAll());
    },
    async deleteChapter(id) {
      const cid = Number(id);
      await tx('pages', 'readwrite', (os) => {
        try {
          os.delete(IDBKeyRange.bound(`${cid}|`, `${cid}|\uffff`));
        } catch {
          /* ignore range errors */
        }
      });
      return tx('chapters', 'readwrite', (os) => os.delete(cid));
    },
    async putPage(chapterId, version, index, blob) {
      const cid = Number(chapterId);
      return tx('pages', 'readwrite', (os) => os.put({
        key: pageKey(cid, version, index), chapterId: cid, version, index, blob, size: blob.size || 0,
      }));
    },
    async getPages(chapterId, version) {
      const cid = Number(chapterId);
      return tx('pages', 'readonly', (os) => os.getAll(IDBKeyRange.bound(`${cid}|${version}|`, `${cid}|${version}|\uffff`)));
    },
  };
})();

async function loadOfflineUrls(chapterId) {
  if (!('indexedDB' in window)) return null;
  let meta = null;
  try {
    meta = await offlineDb.getChapter(chapterId);
  } catch {
    meta = null;
  }
  if (!meta) return null;
  const versions = {};
  const urls = [];
  for (const v of meta.versions || []) {
    let rows = [];
    try {
      rows = await offlineDb.getPages(chapterId, v);
    } catch {
      rows = [];
    }
    rows = (rows || []).filter((r) => r && r.blob).sort((a, b) => a.index - b.index);
    if (!rows.length) continue;
    const list = [];
    for (const r of rows) list[r.index] = URL.createObjectURL(r.blob);
    versions[v] = list;
    urls.push(...list.filter(Boolean));
  }
  if (!urls.length) return null;
  return { meta, versions, urls };
}

function attachReaderOffline(reader, offline) {
  if (reader.offlineUrls && reader.offlineUrls.length) {
    for (const u of reader.offlineUrls) {
      try { URL.revokeObjectURL(u); } catch { /* */ }
    }
  }
  reader.offline = offline || null;
  reader.offlineUrls = offline ? offline.urls : [];
}

/* --------------------------------------------------------------------------
   Server notifications (new chapters, finished translations)
   -------------------------------------------------------------------------- */

const notifState = { unread: 0, polling: false, lastId: 0 };
function notifCursorKey() {
  return 'hibr.notif.last.' + (state.user ? state.user.username : 'guest');
}

function updateNotifBadge() {
  const badge = document.getElementById('notif-badge');
  if (!badge) return;
  badge.textContent = notifState.unread > 9 ? '9+' : String(notifState.unread || 0);
  badge.classList.toggle('hidden', !notifState.unread);
}

async function pollNotifications() {
  if (notifState.polling) return;
  notifState.polling = true;
  try {
    let last = 0;
    try {
      last = Number(localStorage.getItem(notifCursorKey()) || 0) || 0;
    } catch {
      last = 0;
    }
    const first = last === 0;
    const d = await api('/notifications' + (first ? '?limit=20' : `?after_id=${last}`));
    const items = (d.items || []).slice().sort((a, b) => a.id - b.id);
    let newest = last;
    const now = Date.now();
    for (const it of items) {
      newest = Math.max(newest, it.id);
      if (it.id <= last) continue;
      if (first) {
        // First run on this device: only announce recent unread events.
        if (it.read) continue;
        if (it.created_at && now - new Date(it.created_at).getTime() > 24 * 3600 * 1000) continue;
      }
      notifyUser(it.title || 'حِبْر', it.body || '', { tag: `hibr-${it.kind}-${it.id}` });
    }
    if (newest > last) {
      try { localStorage.setItem(notifCursorKey(), String(newest)); } catch { /* */ }
    }
    notifState.lastId = newest;
    notifState.unread = Number(d.unread) || 0;
    updateNotifBadge();
  } catch {
    /* offline or PIN pending: try again next tick */
  }
  notifState.polling = false;
}

function mountModal(modal) {
  const root = document.getElementById('modal-root');
  const backdrop = el('div', {
    class: 'modal-backdrop',
    onclick: (e) => {
      if (e.target === backdrop) closeModal();
    },
  }, modal);
  root.replaceChildren(backdrop);
  if (state.modalKeyHandler) window.removeEventListener('keydown', state.modalKeyHandler);
  state.modalKeyHandler = (e) => {
    if (e.key === 'Escape') closeModal();
  };
  window.addEventListener('keydown', state.modalKeyHandler);
  setTimeout(() => { try { modal.querySelector('.modal-close')?.focus(); } catch { /* */ } }, 30);
}

const JOB_STATUS_LABEL = {
  queued: 'في الانتظار',
  running: 'قيد التنفيذ',
  done: 'اكتمل',
  failed: 'فشل',
  cancelled: 'أُلغي',
  paused: 'موقوف مؤقتًا',
};

function modalHeader(title, subtitle) {
  return el('div', { class: 'modal-head' },
    el('div', {},
      el('h2', { class: 'modal-title' }, title),
      subtitle ? el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, subtitle) : null
    ),
    el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق', onclick: closeModal }, icon('x'))
  );
}


/* --------------------------------------------------------------------------
   Accounts
   -------------------------------------------------------------------------- */

const USER_STATUS = { reading: 'أقرأها الآن', completed: 'أنهيتها', plan_to_read: 'أخطط لقراءتها' };

function avatarNode(user, cls = 'avatar') {
  if (user && user.avatar_url) {
    return el('img', { class: cls, src: user.avatar_url, alt: '', width: 96, height: 96, loading: 'lazy', decoding: 'async' });
  }
  const name = (user && user.username) || 'ح';
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) % 360;
  return el('span', { class: cls + ' avatar-letter',
    style: { background: `hsl(${hash} 45% 38%)` } }, firstLetter(name));
}

async function performLogout() {
  try { await api('/auth/logout', { method: 'POST' }); } catch { /* token cleared locally regardless */ }
  setToken('');
  state.user = null;
  state.library.items = null;
  state.home = null;
  notifState.unread = 0;
  updateNotifBadge();
  updateAccountNav();
  closeModal();
  toast('تم تسجيل الخروج.', 'success');
  if (state.route.name === 'profile') location.hash = '#/';
  else if (state.route.name === 'library') render();
}

function logoutButton(cls = 'btn btn-danger-ghost btn-lg auth-submit') {
  const btn = el('button', { class: cls, type: 'button' }, icon('logout'), 'تسجيل الخروج');
  btn.addEventListener('click', () => { btn.disabled = true; performLogout(); });
  return btn;
}

function updateAccountNav() {
  const logoutBtn = document.getElementById('nav-logout');
  if (logoutBtn) logoutBtn.classList.toggle('hidden', !state.user);
  const settingsBtn = document.getElementById('nav-settings');
  if (settingsBtn) settingsBtn.classList.toggle('hidden', !(state.user && state.user.is_admin));
  const btn = document.getElementById('nav-account');
  if (!btn) return;
  const label = btn.querySelector('span:not(.avatar)');
  if (label) label.textContent = state.user ? state.user.username : 'تسجيل الدخول';
  btn.querySelectorAll('.avatar, svg.icon').forEach((n) => n.remove());
  if (state.user) btn.prepend(avatarNode(state.user, 'avatar avatar-nav'));
  else btn.prepend(icon('book'));
  btn.title = state.user ? `الملف الشخصي — ${state.user.username}` : 'إنشاء حساب أو تسجيل الدخول';
}

async function loadMe() {
  try {
    const d = await api('/auth/me');
    state.user = d.user || null;
    if (!state.user && getToken()) setToken('');
  } catch {
    state.user = null;
  }
  updateAccountNav();
  if (state.user) syncPushSubscription();
}

function requireLogin(message) {
  if (state.user) return true;
  toast(message || 'سجّل الدخول أولًا لحفظ مكتبتك وتقدم القراءة.', 'info');
  openAuthModal('login');
  return false;
}

function openAuthModal(mode = 'login') {
  let current = mode;
  const body = el('div', { class: 'auth-body' });
  const modal = el('div', { class: 'modal auth-modal', role: 'dialog', 'aria-modal': 'true' },
    modalHeader('حساب حِبْر', 'مكتبتك وتقدم قراءتك محفوظان في حسابك'),
    el('div', { class: 'modal-body' }, body));

  const finishLogin = (d, isLogin) => {
    setToken(d.token);
    state.user = d.user;
    updateAccountNav();
    state.library.items = null;
    state.home = null;
    toast(isLogin ? `أهلًا بعودتك، ${d.user.username}` : `أهلًا بك في حِبْر، ${d.user.username}`, 'success');
    if (state.route.name === 'library') render();
    pollNotifications();
    syncPushSubscription();
  };

  const drawForgot = (prefill = '') => {
    const identifier = el('input', { class: 'auth-input', type: 'text',
      autocomplete: 'username', placeholder: 'اسم المستخدم أو البريد الإلكتروني',
      'aria-label': 'اسم المستخدم أو البريد', value: prefill });
    const code = el('input', { class: 'auth-input code-input', type: 'text', inputmode: 'numeric',
      autocomplete: 'one-time-code', maxlength: '6', placeholder: 'رمز إعادة التعيين (6 أرقام)',
      'aria-label': 'رمز إعادة التعيين' });
    const newPassword = el('input', { class: 'auth-input', type: 'password',
      autocomplete: 'new-password', placeholder: 'كلمة المرور الجديدة (8 أحرف على الأقل)',
      'aria-label': 'كلمة المرور الجديدة' });
    const error = el('div', { class: 'error-box hidden' }, icon('alert'), el('div', {}));
    const note = el('p', { class: 'modal-note' },
      'اكتب اسم المستخدم أو بريدك، وسنحاول إرسال رمز إلى بريدك المسجل إن وُجد حساب به. إن لم يصلك الرمز، تواصل مع مدير الموقع.');
    const sendBtn = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' },
      'إرسال رمز إعادة التعيين');
    const resetBtn = el('button', { class: 'btn btn-primary btn-lg auth-submit hidden', type: 'button' },
      'تعيين كلمة المرور الجديدة');
    const backBtn = el('button', { class: 'btn btn-ghost auth-submit', type: 'button' },
      'عودة إلى تسجيل الدخول');
    const showError = (msg) => { error.classList.remove('hidden'); error.lastChild.textContent = msg; };
    sendBtn.addEventListener('click', async () => {
      sendBtn.disabled = true;
      error.classList.add('hidden');
      try {
        const d = await api('/auth/forgot-password',
          { method: 'POST', body: { identifier: identifier.value.trim() } });
        note.textContent = d.message || 'إن وُجد حساب بهذا الاسم أو البريد وله بريد مسجل، سنحاول إرسال رمز إليه. إن لم يصلك، تواصل مع مدير الموقع.';
        code.classList.remove('hidden');
        newPassword.classList.remove('hidden');
        resetBtn.classList.remove('hidden');
        sendBtn.textContent = 'إعادة إرسال الرمز';
        code.focus();
      } catch (e) { showError(e.message); }
      sendBtn.disabled = false;
    });
    const doReset = async () => {
      resetBtn.disabled = true;
      error.classList.add('hidden');
      try {
        await api('/auth/reset-password', { method: 'POST', body: {
          identifier: identifier.value.trim(), code: code.value.trim(),
          new_password: newPassword.value } });
        current = 'login';
        draw();
        toast('تم تغيير كلمة المرور، سجّل الدخول الآن بكلمتك الجديدة.', 'success');
      } catch (e) { showError(e.message); resetBtn.disabled = false; }
    };
    resetBtn.addEventListener('click', doReset);
    newPassword.addEventListener('keydown', (e) => { if (e.key === 'Enter') doReset(); });
    backBtn.addEventListener('click', () => { current = 'login'; draw(); });
    code.classList.add('hidden');
    newPassword.classList.add('hidden');
    body.replaceChildren(
      el('div', { class: 'auth-profile' },
        el('div', {}, el('b', {}, 'نسيت كلمة المرور؟'), note)),
      error, identifier, sendBtn, code, newPassword, resetBtn, backBtn);
    identifier.focus();
  };

  const draw = () => {
    const isLogin = current === 'login';
    const username = el('input', { class: 'auth-input', type: 'text',
      autocomplete: isLogin ? 'username' : 'username',
      placeholder: isLogin ? 'اسم المستخدم أو البريد الإلكتروني' : 'اسم المستخدم',
      'aria-label': isLogin ? 'اسم المستخدم أو البريد' : 'اسم المستخدم' });
    const email = el('input', { class: 'auth-input', type: 'email', autocomplete: 'email',
      placeholder: 'البريد الإلكتروني (اختياري)', 'aria-label': 'البريد الإلكتروني (اختياري)', dir: 'ltr' });
    const password = el('input', { class: 'auth-input', type: 'password',
      autocomplete: isLogin ? 'current-password' : 'new-password',
      placeholder: 'كلمة المرور (8 أحرف على الأقل)', 'aria-label': 'كلمة المرور' });
    const error = el('div', { class: 'error-box hidden' }, icon('alert'), el('div', {}));
    const showError = (msg) => { error.classList.remove('hidden'); error.lastChild.textContent = msg; };
    const eye = el('button', { type: 'button', class: 'auth-eye', 'aria-label': 'إظهار كلمة المرور' }, '👁');
    eye.addEventListener('click', () => {
      password.type = password.type === 'password' ? 'text' : 'password';
      eye.setAttribute('aria-label', password.type === 'password' ? 'إظهار كلمة المرور' : 'إخفاء كلمة المرور');
    });
    const passwordWrap = el('div', { class: 'auth-password-wrap' }, password, eye);
    const remember = el('input', { type: 'checkbox', checked: 'checked', class: 'auth-remember-box' });
    const rememberRow = isLogin
      ? el('label', { class: 'auth-remember' }, remember, 'تذكّرني على هذا الجهاز (90 يومًا)')
      : null;
    const submit = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' },
      isLogin ? 'تسجيل الدخول' : 'إنشاء الحساب');
    const doSubmit = async () => {
      // Inline validation before any network call.
      if (username.value.trim().length < 3) { showError('اكتب اسم المستخدم أو بريدك الإلكتروني.'); username.focus(); return; }
      if (!isLogin && email.value.trim() && !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(email.value.trim())) {
        showError('اكتب بريدًا إلكترونيًا صحيحًا (مثال: name@gmail.com).'); email.focus(); return;
      }
      if (password.value.length < 8) { showError('كلمة المرور 8 أحرف على الأقل.'); password.focus(); return; }
      submit.disabled = true;
      error.classList.add('hidden');
      try {
        const payload = { username: username.value.trim(), password: password.value,
          remember: isLogin ? remember.checked : true };
        if (!isLogin && email.value.trim()) payload.email = email.value.trim();
        const d = await api(isLogin ? '/auth/login' : '/auth/register',
          { method: 'POST', body: payload });
        finishLogin(d, isLogin);
        closeModal();
      } catch (e) {
        error.classList.remove('hidden');
        error.lastChild.textContent = e.message;
        submit.disabled = false;
      }
    };
    submit.addEventListener('click', doSubmit);
    password.addEventListener('keydown', (e) => { if (e.key === 'Enter') doSubmit(); });
    body.replaceChildren(
      el('div', { class: 'auth-tabs' },
        el('button', { type: 'button', class: 'auth-tab' + (isLogin ? ' active' : ''),
          onclick: () => { current = 'login'; draw(); } }, 'تسجيل الدخول'),
        el('button', { type: 'button', class: 'auth-tab' + (!isLogin ? ' active' : ''),
          onclick: () => { current = 'register'; draw(); } }, 'حساب جديد')),
      error, username, isLogin ? null : email, passwordWrap, rememberRow, submit,
      isLogin ? el('button', { type: 'button', class: 'auth-forgot',
        onclick: () => drawForgot(username.value.trim()) }, 'نسيت كلمة المرور؟') : null,
      el('p', { class: 'modal-note' }, isLogin
        ? 'يمكنك الدخول باسم المستخدم أو ببريدك الإلكتروني.'
        : 'البريد اختياري ولا يحتاج تأكيدًا؛ يفيدك فقط لاسترجاع كلمة المرور وإشعارات الفصول الجديدة.'));
    username.focus();
  };

  if (state.user) {
    const profileBtn = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' },
      'الملف الشخصي ومستوى القراءة');
    profileBtn.addEventListener('click', () => { closeModal(); location.hash = '#/profile'; });
    const logout = logoutButton();
    body.replaceChildren(
      el('div', { class: 'auth-profile' }, avatarNode(state.user, 'avatar avatar-lg'),
        el('div', {}, el('b', {}, state.user.username),
          el('div', { class: 'modal-note' },
            state.user.email || 'لم تضف بريدًا إلكترونيًا (اختياري)'))),
      profileBtn, logout);
  } else {
    draw();
  }
  mountModal(modal);
}

/* --------------------------------------------------------------------------
   Global state + routing
   -------------------------------------------------------------------------- */

const state = {
  route: { name: 'library' },
  library: {
    items: null,
    continueItems: [],
    loading: false,
    error: null,
    pollTimer: null,
    seen: {},
    query: '',
    filter: 'all',
    sortBy: localStorage.getItem('hibr.sort') || 'recent',
  },
  search: {
    q: '',
    source: 'asq',
    resultsSource: 'asq',
    loading: false,
    results: null,
    error: null,
    stale: false,
    message: null,
    adding: {},
    seq: 0,
  },
  user: null,
  home: null,
  homeLoading: false,
  detail: null,
  detailPollTimer: null,
  reader: null,
  settings: null,
  modalKeyHandler: null,
  installPrompt: null,
  carouselTimer: null,
  detailExtras: {},
};

function parseRoute() {
  const raw = (location.hash || '').replace(/^#/, '') || '/';
  const [path, query = ''] = raw.split('?');
  const parts = path.split('/').filter(Boolean).map((part) => {
    try { return decodeURIComponent(part); } catch { return part; }
  });
  const params = new URLSearchParams(query);
  if (parts[0] === 'profile') return { name: 'profile', params };
  if (parts[0] === 'discover') return { name: 'discover', params };
  if (parts[0] === 'rankings') return { name: 'rankings', params };
  if (parts[0] === 'latest') return { name: 'latest', params };
  if (parts[0] === 'history') return { name: 'history', params };
  if (parts[0] === 'list' && parts[1]) return { name: 'list', token: parts[1], params };
  if (parts[0] === 'genre' && parts[1]) {
    params.set('genre', parts[1]);
    return { name: 'discover', params };
  }
  if (parts[0] === 'library') return { name: 'library', section: 'library', params };
  if (parts[0] === 'manga' && parts[1]) return { name: 'manga', id: parts[1], params };
  if (parts[0] === 'read' && /^\d+$/.test(parts[1] || '')) return { name: 'read', chapterId: Number(parts[1]), params };
  if (!parts.length) return { name: 'library', section: 'home', params };
  return { name: 'not-found', params };
}

function updateNav() {
  const { name, section } = state.route;
  const activeRoute = name === 'library'
    ? (section === 'library' ? 'library' : 'home')
    : (['rankings', 'latest'].includes(name) ? 'discover' : name);
  document.querySelectorAll('.topnav [data-route], .bottom-nav [data-route]').forEach((link) => {
    const route = link.dataset.route;
    const active = route === activeRoute
      || (route === 'library' && name === 'library')
      || (route === name);
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  const bottomNav = document.querySelector('.bottom-nav');
  if (bottomNav) bottomNav.classList.toggle('hidden', name === 'read');
  const footer = document.querySelector('.footer');
  if (footer) footer.classList.toggle('hidden', name === 'read');
}

async function onRouteChange() {
  state.route = parseRoute();
  window.scrollTo(0, 0);
  closeModal();
  render();
}

function render() {
  stopHeroCarousel();
  clearTimeout(state.library.pollTimer);
  clearTimeout(state.detailPollTimer);
  if (state.reader) teardownReader();
  document.querySelectorAll('.reader-root').forEach((n) => n.remove());
  document.body.style.overflow = '';
  const app = document.getElementById('app');
  app.replaceChildren();
  updateNav();
  const { name } = state.route;
  if (name === 'profile') renderProfileView();
  else if (name === 'discover') renderDiscoverView();
  else if (name === 'rankings') renderRankingsView();
  else if (name === 'latest') renderLatestView();
  else if (name === 'history') renderHistoryView();
  else if (name === 'list') renderPublicListView();
  else if (name === 'manga') renderDetailView();
  else if (name === 'read') renderReaderView();
  else if (name === 'not-found') renderNotFoundView();
  else renderLibraryView();
}


/* --------------------------------------------------------------------------
   404: unknown hash route
   -------------------------------------------------------------------------- */

function renderNotFoundView() {
  document.title = 'الصفحة غير موجودة — حِبْر';
  const app = document.getElementById('app');
  app.replaceChildren(el('div', { class: 'view' },
    el('div', { class: 'empty not-found' },
      el('div', { class: 'empty-art', 'aria-hidden': 'true' }, 'ح'),
      el('h3', {}, 'هذه الصفحة غير موجودة'),
      el('p', {}, 'يبدو أن الرابط الذي فتحته لا يقود إلى أي صفحة في حِبْر — ربما نُقل العمل أو كُتب الرابط خطأً.'),
      el('div', { class: 'empty-actions' },
        el('a', { class: 'btn btn-primary btn-lg', href: '#/' }, icon('home'), 'العودة إلى الرئيسية'),
        el('a', { class: 'btn btn-ghost btn-lg', href: '#/discover' }, icon('search'), 'اكتشف مانغا جديدة')))));
}

/* --------------------------------------------------------------------------
   Profile: avatar, email, reading level, stats
   -------------------------------------------------------------------------- */

async function renderProfileView() {
  document.title = 'الملف الشخصي — حِبْر';
  const app = document.getElementById('app');
  if (!state.user) {
    app.replaceChildren(el('div', { class: 'view' },
      el('div', { class: 'empty' }, el('div', { class: 'empty-art' }, 'ح'),
        el('h3', {}, 'سجّل الدخول لترى ملفك الشخصي'),
        el('button', { class: 'btn btn-primary', type: 'button',
          onclick: () => openAuthModal('login') }, 'تسجيل الدخول / إنشاء حساب'))));
    return;
  }
  app.replaceChildren(el('div', { class: 'view' }, skeletonRows(4)));
  let data;
  try {
    data = await api('/me/profile');
  } catch (e) {
    app.replaceChildren(el('div', { class: 'view' },
      el('div', { class: 'error-box' }, icon('alert'), el('div', {}, e.message))));
    return;
  }
  if (state.route.name !== 'profile') return;
  state.user = data.user;
  updateAccountNav();
  app.replaceChildren(buildProfileView(data));
}

function buildProfileView(data) {
  const user = data.user;
  const stats = data.stats || {};
  const level = data.level || {};
  const view = el('div', { class: 'view profile-view' });

  // ---- header card ----
  const fileInput = el('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp',
    class: 'hidden', 'aria-label': 'اختيار صورة شخصية' });
  fileInput.addEventListener('change', async () => {
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) { toast('الصورة أكبر من 2 ميغابايت.', 'error'); return; }
    const form = new FormData();
    form.append('file', file);
    try {
      const fresh = await api('/me/avatar', { method: 'POST', body: form });
      state.user = fresh.user;
      updateAccountNav();
      toast('حُدّثت صورتك الشخصية ✓', 'success');
      renderProfileView();
    } catch (e) { toast(e.message, 'error'); }
  });
  const avatarWrap = el('button', { class: 'profile-avatar-btn', type: 'button',
    title: 'تغيير الصورة الشخصية', onclick: () => fileInput.click() },
    avatarNode(user, 'avatar avatar-xl'),
    el('span', { class: 'profile-avatar-edit' }, icon('edit')));
  const removeAvatar = user.avatar_url
    ? el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: async () => {
        try { await api('/me/avatar', { method: 'DELETE' }); renderProfileView(); }
        catch (e) { toast(e.message, 'error'); }
      } }, 'حذف الصورة')
    : null;

  const levelCard = el('section', { class: 'level-card' },
    el('div', { class: 'level-head' },
      el('span', { class: 'level-icon' }, level.icon || '🌱'),
      el('div', {},
        el('div', { class: 'level-eyebrow' }, `مستوى القراءة ${level.level || 1}`),
        el('h2', { class: 'level-title' }, level.title || 'مبتدئ')),
      el('span', { class: 'level-count' }, `${level.chapters_read || 0} فصلًا مقروءًا`)),
    progressBar(level.progress_pct || 0),
    el('p', { class: 'level-next' }, level.next_title
      ? `باقي ${level.remaining} فصلًا لتصل إلى ${level.next_icon || ''} ${level.next_title}`
      : 'وصلت إلى أعلى مستوى. أنت إمبراطور القراءة فعلًا 👑'));

  const statItems = [
    ['في المكتبة', stats.library_count], ['فصول مقروءة', stats.chapters_read],
    ['صفحات مقروءة', stats.pages_read], ['أنهيتها', stats.completed_count],
    ['المفضلة', stats.favorites_count], ['تعليقاتي', stats.comments_count],
  ];
  const statsGrid = el('section', { class: 'profile-stats' },
    statItems.map(([label, value]) =>
      el('div', { class: 'profile-stat' }, el('b', {}, String(value || 0)), el('span', {}, label))));

  view.append(el('section', { class: 'profile-head' },
    avatarWrap, fileInput,
    el('div', { class: 'profile-id' },
      el('h1', { class: 'profile-name' }, user.username,
        user.is_admin ? el('span', { class: 'admin-badge' }, 'مدير الموقع') : null),
      el('p', { class: 'modal-note' },
        `عضو منذ ${fmtDate(user.created_at)}`,
        user.email ? ` · ${user.email}` : ''),
      el('div', { class: 'profile-actions' },
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
          onclick: () => fileInput.click() }, icon('edit'), 'تغيير الصورة'),
        removeAvatar,
        el('a', { class: 'btn btn-ghost btn-sm', href: '#/library' }, icon('book'), 'مكتبتي'),
        el('a', { class: 'btn btn-ghost btn-sm', href: '#/history' }, icon('history'), 'سجل القراءة'),
        logoutButton('btn btn-danger-ghost btn-sm profile-logout-sm')))));
  const tabs = el('nav', { class: 'profile-tabs', 'aria-label': 'أقسام الملف الشخصي' },
    [['#/library', 'book', 'مكتبتي'], ['#/history', 'history', 'سجل القراءة'],
     ['#/discover', 'compass', 'اكتشف'], ['#/latest', 'clock', 'أحدث الفصول']]
      .map(([href, ic, label]) => el('a', { class: 'profile-tab', href }, icon(ic), label)),
    el('button', { class: 'profile-tab', type: 'button',
      onclick: () => document.getElementById('profile-settings')?.scrollIntoView({ behavior: 'smooth' }) },
      icon('settings'), 'الإعدادات'));
  view.append(levelCard, statsGrid, tabs);
  view.append(buildChallengeSection(data), buildMyListsSection());

  // ---- email + notifications settings ----
  const emailBox = el('section', { class: 'profile-card' },
    el('h3', { class: 'profile-card-title' }, 'البريد الإلكتروني والإشعارات'));
  {
    const emailInput = el('input', { class: 'auth-input', type: 'email', dir: 'ltr',
      placeholder: 'name@gmail.com', value: user.email || '', 'aria-label': 'البريد الإلكتروني (اختياري)' });
    const saveBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button' }, 'حفظ البريد');
    saveBtn.addEventListener('click', async () => {
      const entered = emailInput.value.trim().toLowerCase();
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(entered)) {
        toast('اكتب بريدًا إلكترونيًا صحيحًا.', 'error'); return;
      }
      saveBtn.disabled = true;
      try {
        const d = await api('/me/email', { method: 'POST', body: { email: entered } });
        if (d.user) state.user = d.user;
        toast('حُفظ بريدك. لا يحتاج أي تأكيد.', 'success');
        renderProfileView();
      } catch (e) { toast(e.message, 'error'); saveBtn.disabled = false; }
    });
    emailBox.append(
      el('p', { class: 'modal-note' }, user.email
        ? 'بريدك محفوظ ولا يحتاج تأكيدًا. يمكنك تغييره هنا.'
        : 'البريد اختياري ولا يحتاج تأكيدًا؛ يفيدك لاسترجاع كلمة المرور وإشعارات الفصول الجديدة.'),
      el('div', { class: 'profile-inline' }, emailInput, saveBtn));
  }
  const notifyToggle = el('input', { type: 'checkbox', checked: Boolean(user.notify_email) });
  notifyToggle.addEventListener('change', async () => {
    try {
      const d = await api('/me/profile', { method: 'PATCH', body: { notify_email: notifyToggle.checked } });
      state.user = d.user;
      toast(notifyToggle.checked ? 'ستصلك إشعارات الفصول الجديدة على بريدك.' : 'أُوقفت إشعارات البريد.', 'success');
    } catch (e) { notifyToggle.checked = !notifyToggle.checked; toast(e.message, 'error'); }
  });
  emailBox.append(el('label', { class: 'switch profile-switch' }, notifyToggle,
    el('span', { class: 'switch-track' }),
    el('span', {}, 'إشعار بالبريد عند نزول فصل جديد لمانغا أتابعها')));
  const settingsBox = el('div', { id: 'profile-settings', class: 'profile-settings' });
  const accountBox = el('section', { class: 'profile-card profile-account-card' },
    el('h3', { class: 'profile-card-title' }, 'الحساب'),
    el('p', { class: 'modal-note' }, `أنت مسجّل الدخول باسم ${user.username}.`),
    logoutButton('btn btn-danger-ghost btn-lg profile-logout-btn'));
  settingsBox.append(el('h2', { class: 'section-title profile-settings-title' }, icon('settings'), 'الإعدادات'), emailBox, buildPushOptIn({ card: true }), accountBox);
  view.append(settingsBox);
  if (user.is_admin) view.append(buildAdminStatsSection(), buildAdminReportsSection());
  return view;
}

/* --------------------------------------------------------------------------
   Library view
   -------------------------------------------------------------------------- */

function renderLibraryView() {
  document.title = 'حِبْر — مكتبتك من المانغا';
  const app = document.getElementById('app');
  const region = el('div', { id: 'library-region' });
  const view = el('div', { class: 'view' }, renderHero(), region);
  app.append(view);
  renderLibraryRegion();
  loadHome();
  loadLibrary();
  if (state.route.section === 'library') {
    setTimeout(() => {
      if (state.route.name !== 'library' || state.route.section !== 'library') return;
      document.getElementById('library-section-head')
        ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 450);
  }
}

function renderHero() {
  const source = 'asq';
  const isAsq = true;
  const input = el('input', {
    type: 'search',
    id: 'search-input',
    placeholder: 'ابحث عن مانغا مترجمة للعربية… (مثال: ون بيس)',
    autocomplete: 'off',
    'aria-label': 'بحث عن مانغا',
    value: state.search.q || '',
    oninput: (e) => { state.search.q = e.target.value; },
    onkeydown: (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        doSearch(input.value);
      }
    },
  });
  const searchBtn = el('button', { class: 'btn btn-primary btn-lg', type: 'button', 'aria-label': 'ابحث', onclick: () => doSearch(input.value) }, icon('search'), el('span', {}, 'ابحث'));
  const quickWords = ['ون بيس', 'هجوم العمالقة', 'قاتل الشياطين', 'ناروتو', 'بليتش'];
  const quick = quickWords.map((q) =>
    el('button', {
      class: 'quick-chip',
      type: 'button',
      onclick: () => {
        state.search.q = q;
        input.value = q;
        doSearch(q);
      },
    }, q)
  );
  return el(
    'section',
    { class: 'hero' },
    el('div', { class: 'hero-eyebrow' }, 'قارئ مانغا عربي · خفيف وسريع'),
    el('h1', { class: 'hero-title' }, 'مانغا عربية، ', el('em', {}, 'خفيفة وسريعة'), '.'),
    el('p', { class: 'hero-sub' }, 'ابحث عن مانغا مترجمة للعربية وأضفها لمكتبتك: نراقب الفصول الجديدة ونفتح الصفحات بسرعة، صفحة صفحة دون انتظار تحميل الفصل كاملًا.'),
    el('div', { class: 'searchbox' }, icon('search', 'search-ico'), input, searchBtn),
    el('div', { class: 'quick-row' }, el('span', {}, 'جرّب:'), quick),
    isAsq
      ? el('p', { class: 'source-note' }, 'كل الأعمال والترجمات مملوكة لأصحابها وفرق ترجمتها، وتُعرض هنا للقراءة الشخصية فقط.')
      : null,
    el('div', { class: 'hero-seal', 'aria-hidden': 'true' }, 'حِبْر')
  );
}

function setSearchSource(key) {
  const next = 'asq';
  if (next === state.search.source) return;
  state.search.source = next;
  try { localStorage.setItem('hibr.source', next); } catch { /* */ }
  state.search.seq += 1;
  state.search.results = null;
  state.search.error = null;
  state.search.loading = false;
  state.search.resultsQuery = '';
  const hero = document.querySelector('#app .view > .hero');
  if (hero) hero.replaceWith(renderHero());
  renderLibraryRegion();
  if (state.route.name === 'library') {
    const q = (state.search.q || '').trim();
    if (q) doSearch(q);
  }
}

/* Shown when the source is unreachable and the API served a saved copy. */
function staleBanner(message) {
  return el('div', { class: 'error-box warn', style: { marginBottom: '12px' } },
    icon('alert'),
    el('div', {}, message || 'المصدر غير متاح مؤقتًا — نعرض نسخة محفوظة'));
}

async function doSearch(q) {
  const seq = ++state.search.seq;
  const source = 'asq';
  state.search.q = String(q || '').trim();
  state.search.resultsSource = source;
  state.search.loading = true;
  state.search.error = null;
  state.search.results = null;
  state.search.resultsQuery = state.search.q;
  renderLibraryRegion();
  try {
    const d = await api('/search?q=' + encodeURIComponent(state.search.q) + '&source=' + encodeURIComponent(source));
    if (seq !== state.search.seq) return;
    state.search.results = d.results || [];
    state.search.stale = Boolean(d.stale);
    state.search.message = d.message || null;
  } catch (e) {
    if (seq !== state.search.seq) return;
    state.search.error = e.message;
  }
  state.search.loading = false;
  renderLibraryRegion();
}

function clearSearch() {
  state.search.seq += 1;
  state.search.q = '';
  state.search.loading = false;
  state.search.results = null;
  state.search.error = null;
  state.search.stale = false;
  state.search.message = null;
  state.search.resultsQuery = '';
  const input = document.getElementById('search-input');
  if (input) input.value = '';
  renderLibraryRegion();
}

function applyLibraryData(d, initial) {
  const items = d.items || [];
  state.library.items = items;
  state.library.continueItems = (d.continue || []).map((it) => ({
    ...it,
    title: it.manga_title,
    title_ar: it.manga_title_ar,
  }));
  const prev = state.library.seen || {};
  const nextSeen = {};
  for (const item of items) {
    const label = displayTitle(item);
    const old = prev[item.id];
    if (!initial && old) {
      if ((item.new_count || 0) > (old.new_count || 0)) {
        notifyUser(`فصول جديدة في «${label}»`, `نزل ${item.new_count - old.new_count} فصلًا جديدًا.`);
      }
      if ((old.translating_count || 0) > 0 && (item.translating_count || 0) === 0) {
        if ((item.failed_count || 0) > (old.failed_count || 0)) {
          notifyUser(`تعذّرت الترجمة في «${label}»`, 'افتح صفحة المانغا لمراجعة الفصل وإعادة المحاولة.');
        } else {
          notifyUser(`اكتملت الترجمة في «${label}»`, old.translating_number ? `الفصل ${old.translating_number} جاهز للقراءة.` : 'الفصول الجديدة جاهزة للقراءة.');
        }
      }
    }
    nextSeen[item.id] = {
      new_count: item.new_count || 0,
      translating_count: item.translating_count || 0,
      translating_number: item.translating ? item.translating.number : (old && old.translating_count && !item.translating_count ? old.translating_number : null),
      failed_count: item.failed_count || 0,
    };
  }
  state.library.seen = nextSeen;
}

async function loadLibrary() {
  const initial = !state.library.items;
  if (!state.library.items) state.library.loading = true;
  state.library.error = null;
  try {
    const d = await api('/library');
    applyLibraryData(d, initial);
  } catch (e) {
    state.library.error = e.message;
  }
  state.library.loading = false;
  if (state.route.name === 'library' && state.search.results === null && !state.search.loading) {
    renderLibraryRegion();
  }
  scheduleLibraryPoll();
}

function scheduleLibraryPoll() {
  clearTimeout(state.library.pollTimer);
  if (state.route.name !== 'library') return;
  const items = state.library.items || [];
  const busy = items.some((i) => i.translating_count > 0);
  // Busy libraries refresh every 2.5s; idle ones check now and then for watcher arrivals.
  const delay = busy ? 2500 : 45000;
  state.library.pollTimer = setTimeout(async () => {
    if (state.route.name !== 'library') return;
    const wasNull = !state.library.items;
    try {
      const d = await api('/library');
      applyLibraryData(d, wasNull);
    } catch {
      /* keep old data */
    }
    if (state.route.name !== 'library') return;
    if (state.search.results === null && !state.search.loading) renderLibraryRegion();
    scheduleLibraryPoll();
  }, delay);
}

async function loadHome() {
  if (state.homeLoading) return;
  state.homeLoading = true;
  try {
    state.home = await api('/home');
    if (state.home.user) state.user = state.home.user;
    updateAccountNav();
    applyLibraryData({ items: state.home.library || [], continue: state.home.continue || [] }, true);
  } catch (e) {
    state.home = null;
    state.homeError = e.message;
  }
  state.homeLoading = false;
  const idle = window.requestIdleCallback || ((fn) => setTimeout(fn, 800));
  idle(() => { ['/discover?page=1','/latest-chapters?limit=40&offset=0','/rankings?period=weekly&limit=50'].forEach((p) => api(p).catch(() => {})); });
  if (state.route.name === 'library' && state.search.results === null && !state.search.loading) {
    renderLibraryRegion();
  }
}

function renderHomeSection(title, items, opts = {}) {
  if (!items || !items.length) return null;
  const row = el('div', { class: 'home-row' });
  // Render 18 cards first (36+36 covers was heavy on phones); the rest
  // are already in the payload, one tap away, no extra request.
  const INITIAL = 12;
  const renderCards = (list, offset) => list.forEach((item, i) => {
    const idx = offset + i;
    const card = el('article', { class: 'manga-card home-card' });
    const cover = el('div', { class: 'cover-wrap' }, coverNode(item));
    if (opts.rank) cover.append(el('span', { class: 'rank-badge' }, String(idx + 1)));
    if (item.in_library) cover.append(el('span', { class: 'badge' }, icon('check'), 'في مكتبتي'));
    if (item.favorite) cover.append(el('span', { class: 'badge badge-fav' }, '★ مفضلة'));
    const itemRating = ratingOf(item);
    if (itemRating) cover.append(el('span', { class: 'badge badge-rating', title: 'تقييم القراء' }, `★ ${itemRating.toFixed(1)}`));
    card.append(cover, el('div', { class: 'manga-title', title: displayTitle(item) }, displayTitle(item)));
    if (item.chapters_count) {
      const pct = Math.round(100 * (item.chapters_read || 0) / item.chapters_count);
      card.append(el('div', { class: 'card-progress' }, progressBar(pct),
        el('span', {}, `قُرئ ${item.chapters_read || 0} من ${item.chapters_count}`)));
    }
    card.addEventListener('click', () => {
      if (item.in_library || item.chapters_count) openManga(item.id);
      else addManga(item);
    });
    row.append(card);
  });
  renderCards(items.slice(0, INITIAL), 0);
  const section = el('section', { class: 'home-section' },
    el('div', { class: 'section-head' },
      el('h2', { class: 'section-title' }, title,
        el('span', { class: 'section-count' }, `${items.length}`)),
      opts.link
        ? el('a', { class: 'btn btn-ghost btn-sm', href: opts.link.href }, opts.link.label, icon('chevron-left'))
        : (opts.note ? el('span', { class: 'chip chip-soft' }, opts.note) : null)),
    row);
  if (items.length > INITIAL) {
    const more = el('button', {
      class: 'btn btn-ghost btn-sm', type: 'button',
      onclick: () => { renderCards(items.slice(INITIAL), INITIAL); more.remove(); },
    }, `عرض المزيد (${items.length - INITIAL})`);
    section.append(more);
  }
  return section;
}
function renderHomeSections() {
  const wrap = el('div', {});
  const home = state.home;
  if (!home && state.homeError) {
    wrap.append(emptyState('تعذّر تحميل الرئيسية', 'حدث خلل مؤقت. أعد المحاولة بعد لحظات.',
      el('button', { class: 'btn btn-primary btn-sm', type: 'button',
        onclick: () => { state.homeError = null; loadHome(); } }, icon('sync'), 'إعادة المحاولة')));
    return wrap;
  }
  if (!home) {
    wrap.append(el('div', { class: 'manga-grid' }, Array.from({ length: 6 }, () =>
      el('div', {}, el('div', { class: 'skeleton skeleton-cover' }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '80%' } })))));
    return wrap;
  }
  if (home.stale) wrap.append(staleBanner(home.message));
  // Continue reading first: it is the main reason returning readers open حِبْر.
  const continueSection = renderContinueSection(state.library.continueItems);
  if (continueSection) wrap.append(continueSection);
  const featuredItems = (home.featured && home.featured.length)
    ? home.featured : (home.popular || []).slice(0, 5);
  const carousel = buildHeroCarousel(featuredItems);
  if (carousel) wrap.append(carousel);
  wrap.append(homeQuickLinks());
  if (Number(home.catalog_total) > 0) {
    wrap.append(el('p', { class: 'modal-note catalog-count', role: 'status' },
      `في كتالوج حِبْر ${home.catalog_total} عملًا مترجمًا — `,
      el('a', { href: '#/discover' }, 'تصفحها كلها')));
  }
  if (!state.user) {
    wrap.append(el('section', { class: 'account-cta' },
      el('div', {}, el('h3', {}, 'أنشئ حسابك مجانًا'),
        el('p', {}, 'حتى تجد المانغا التي بدأت قراءتها وتكملها، وتعرف ما أنهيته وما تفضّله.')),
      el('button', { class: 'btn btn-primary', type: 'button', onclick: () => openAuthModal('register') },
        'إنشاء حساب')));
  }
  wrap.append(animeXBanner());
  const popular = renderHomeSection('الأكثر شعبية', home.popular, { rank: true, link: { href: '#/rankings', label: 'كل التصنيفات' } });
  if (popular) wrap.append(popular);
  const latest = renderHomeSection('أحدث التحديثات', home.latest, { link: { href: '#/latest', label: 'أحدث الفصول' } });
  if (latest) wrap.append(latest);
  if ((home.genres || []).length) {
    wrap.append(el('section', { class: 'home-section' },
      el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'تصفح حسب التصنيف')),
      el('div', { class: 'genre-chips' }, home.genres.map((g) =>
        el('a', { class: 'genre-chip chip', href: `#/discover?genre=${encodeURIComponent(g)}`,
          'aria-label': `تصفح مانغا ${g}` }, g)))));
  }
  const favs = renderHomeSection('مفضلتي', home.favorites);
  if (favs) wrap.append(favs);
  if (home.source_error && !(home.popular || []).length) {
    wrap.append(el('div', { class: 'error-box warn' }, icon('alert'),
      el('div', {}, 'تعذّر جلب الأقسام حاليًا، مكتبتك بالأسفل تعمل كالمعتاد.')));
  }
  return wrap;
}

function renderLibraryRegion() {
  const region = document.getElementById('library-region');
  if (!region) return;
  region.replaceChildren();
  const s = state.search;
  if (s.loading || s.results !== null || s.error) {
    region.append(renderSearchSection());
    return;
  }
  region.append(renderHomeSections());
  region.append(renderLibrarySection());
}

function renderSearchSection() {
  const s = state.search;
  const wrap = el('section', {});
  const asqSearch = s.resultsSource === 'asq';
  const heading = s.loading
    ? (asqSearch && !s.resultsQuery ? 'جارٍ جلب أحدث الإصدارات…' : 'جارٍ البحث…')
    : (s.resultsQuery
      ? `نتائج البحث عن «${s.resultsQuery}»`
      : (asqSearch ? 'أحدث المانغا المترجمة للعربية' : 'نتائج البحث'));
  const head = el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, heading,
      !s.loading && s.results ? el('span', { class: 'section-count' }, `${s.results.length} نتيجة`) : null),
    el('div', { class: 'section-actions' },
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: clearSearch }, icon('arrow-right'), 'العودة إلى المكتبة'))
  );
  wrap.append(head);
  if (s.stale && !s.loading && !s.error) wrap.append(staleBanner(s.message));

  if (s.loading) {
    wrap.append(el('div', { class: 'manga-grid' }, Array.from({ length: 6 }, () =>
      el('div', {}, el('div', { class: 'skeleton skeleton-cover' }), el('div', { class: 'skeleton skeleton-line', style: { width: '82%' } }), el('div', { class: 'skeleton skeleton-line', style: { width: '52%' } }))
    )));
    return wrap;
  }
  if (s.error) {
    wrap.append(el('div', { class: 'error-box' }, icon('alert'), el('div', {}, `فشل البحث: ${s.error}`),
      el('button', { class: 'btn btn-sm', type: 'button', style: { marginInlineStart: 'auto' }, onclick: () => doSearch(s.q) }, icon('sync'), 'إعادة المحاولة')));
    return wrap;
  }
  const results = s.results || [];
  if (!results.length) {
    wrap.append(el('div', { class: 'empty' }, el('div', { class: 'empty-art' }, '؟'), el('h3', {}, 'لا توجد نتائج'),
      el('p', {}, asqSearch ? 'جرّب اسم المانغا بالعربية أو بالإنجليزية.' : 'جرّب كتابة جزء من العنوان أو الاسم بالإنجليزية.')));
    return wrap;
  }
  const grid = el('div', { class: 'manga-grid' });
  for (const item of results) grid.append(renderSearchCard(item));
  wrap.append(grid);
  return wrap;
}

function renderSearchCard(item) {
  const adding = Boolean(state.search.adding[item.id]);
  const inLib = Boolean(item.in_library);
  const title = displayTitle(item);
  const card = el('article', { class: 'manga-card result-card' });
  const isArabicSource = item.source === 'asq';
  const cover = el('div', { class: 'cover-wrap' }, coverNode(item),
    inLib ? el('span', { class: 'badge' }, icon('check'), 'في المكتبة') : null,
    isArabicSource ? el('span', { class: 'badge badge-ar' }, 'ترجمة عربية') : null);

  let action;
  if (inLib) {
    action = el('a', { class: 'btn btn-dark btn-sm', href: `#/manga/${encodeURIComponent(item.id)}`, onclick: (e) => e.stopPropagation() }, icon('book'), 'فتح الصفحة');
  } else {
    action = el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      disabled: adding,
      onclick: (e) => {
        e.stopPropagation();
        addManga(item);
      },
    }, adding ? el('div', { class: 'spinner', style: { width: '15px', height: '15px', borderWidth: '2px' } }) : icon('plus'), adding ? 'جارٍ الإضافة…' : 'أضف إلى المكتبة');
  }

  const tags = (item.tags || []).slice(0, 3);
  card.append(
    cover,
    el('div', { class: 'manga-title', title }, title),
    el('div', { class: 'manga-meta' },
      item.year ? String(item.year) : null,
      item.year && item.status ? el('span', { class: 'dot' }) : null,
      item.status ? (MANGA_STATUS[item.status] || item.status) : null,
    ),
    el('div', { class: 'result-tags' }, tags.map((t) => el('span', { class: 'tag-mini' }, t))),
    el('p', { class: 'result-desc' }, (item.description || '').replace(/\s+/g, ' ').trim() || 'لا يوجد وصف متاح.'),
    el('div', { class: 'result-actions' }, action)
  );
  return card;
}

async function addManga(item, openAfter = false) {
  if (!requireLogin('سجّل الدخول أولًا لإضافة المانغا إلى مكتبتك.')) return;
  if (state.search.adding[item.id]) return;
  state.search.adding[item.id] = true;
  renderLibraryRegion();
  try {
    const detail = await api('/library', { method: 'POST', body: { manga_id: item.id, source: item.source || undefined } });
    item.in_library = true;
    const added = detail.sync_result && detail.sync_result.added;
    toast(added ? `أُضيفت «${displayTitle(detail)}» مع ${added} فصلًا إلى مكتبتك.` : `أُضيفت «${displayTitle(detail)}» إلى المكتبة.`, 'success');
    if (detail.stale) toast(detail.message || 'المصدر غير متاح مؤقتًا — نعرض نسخة محفوظة', 'info');
    delete state.search.adding[item.id];
    state.home = null; loadHome(); loadLibrary();
    if (openAfter) openManga(detail.id || item.id);
  } catch (e) {
    delete state.search.adding[item.id];
    toast(e.message, 'error');
  }
  if (state.route.name === 'library' && state.search.results !== null) renderLibraryRegion();
}

function renderContinueSection(items) {
  if (!items || !items.length) return null;
  const strip = el('div', { class: 'continue-strip' });
  for (const it of items) {
    const total = Math.max(1, Number(it.pages_count) || 1);
    const current = it.read ? total : Math.min(total, (Number(it.last_page) || 0) + 1);
    const pct = Math.round(100 * current / total);
    strip.append(el('a', {
      class: 'continue-card',
      href: `#/read/${it.chapter_id}`,
      title: `متابعة قراءة ${displayTitle(it)}`,
    },
      el('div', { class: 'continue-cover' }, coverNode(it)),
      el('div', { class: 'continue-info' },
        el('div', { class: 'continue-manga' }, displayTitle(it)),
        el('div', { class: 'continue-chapter' }, `الفصل ${it.number}${it.read ? ' · أُكمل القراءة' : ''}`),
        progressBar(pct),
        el('div', { class: 'continue-meta' }, it.read ? 'أعد القراءة من البداية' : `تابع من الصفحة ${current} من ${total}`)
      )
    ));
  }
  return el('section', { class: 'continue-section' },
    sectionHead('متابعة القراءة', { link: { href: '#/history', label: 'سجل القراءة' } }),
    strip
  );
}

function libraryVisibleItems(items) {
  const q = (state.library.query || '').trim().toLowerCase();
  const filter = state.library.filter || 'all';
  let list = items.filter((item) => {
    if (q) {
      const hay = `${item.title || ''} ${item.title_ar || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (filter === 'new') return (item.new_count || 0) > 0;
    if (filter === 'translating') return (item.translating_count || 0) > 0;
    if (filter === 'failed') return (item.failed_count || 0) > 0;
    if (filter === 'unread') return (item.chapters_read || 0) < (item.chapters_count || 0);
    if (filter === 'favorite') return Boolean(item.favorite);
    if (filter === 'history') return Boolean(item.last_read) || (item.chapters_read || 0) > 0;
    if (['reading', 'completed', 'plan_to_read'].includes(filter)) return item.user_status === filter;
    return true;
  });
  const sort = state.library.sortBy || 'recent';
  if (sort === 'title') {
    list = list.slice().sort((a, b) => displayTitle(a).localeCompare(displayTitle(b), 'ar'));
  } else if (sort === 'chapters') {
    list = list.slice().sort((a, b) => (b.chapters_count || 0) - (a.chapters_count || 0));
  } else if (sort === 'progress') {
    const ratio = (m) => ((m.chapters_count || 0) ? (m.chapters_read || 0) / m.chapters_count : 0);
    list = list.slice().sort((a, b) => ratio(b) - ratio(a));
  } else if (sort === 'new') {
    list = list.slice().sort((a, b) => (b.new_count || 0) - (a.new_count || 0));
  }
  return list;
}

function renderLibraryGrid(items) {
  const visible = libraryVisibleItems(items);
  if (!visible.length) {
    return el('div', { class: 'empty', style: { padding: '34px 20px' } },
      el('div', { class: 'empty-art' }, '؟'),
      el('h3', {}, 'لا توجد نتائج داخل المكتبة'),
      el('p', {}, 'جرّب تعديل كلمة التصفية أو إلغاء الفلاتر.')
    );
  }
  const grid = el('div', { class: 'manga-grid' });
  visible.forEach((item, idx) => {
    const card = el('article', {
      class: 'manga-card',
      role: 'link',
      tabindex: '0',
      style: { animationDelay: `${Math.min(idx, 12) * 28}ms` },
      'aria-label': displayTitle(item),
      onclick: () => openManga(item.id),
      onkeydown: (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          openManga(item.id);
        }
      },
    });
    const cover = el('div', { class: 'cover-wrap' }, coverNode(item));
    if (item.new_count > 0) cover.append(el('span', { class: 'badge' }, `+${item.new_count} جديد`));
    if (item.source === 'asq') cover.append(el('span', { class: 'badge badge-ar', title: 'فصول مترجمة للعربية' }, 'ترجمة عربية'));
    if (item.translating) {
      cover.append(el('div', { class: 'cover-progress' },
        el('span', {}, item.translating.status === 'queued' ? `الفصل ${item.translating.number} في الانتظار` : `جارٍ ترجمة الفصل ${item.translating.number}… ${item.translating.progress || 0}%`),
        progressBar(item.translating.progress)
      ));
    }
    cover.append(el('button', {
      class: 'card-del',
      type: 'button',
      title: 'إزالة من المكتبة',
      'aria-label': `إزالة ${displayTitle(item)} من المكتبة`,
      onclick: (e) => {
        e.stopPropagation();
        removeManga(item);
      },
    }, icon('trash')));

    const latest = item.latest_chapter;
    const meta = [];
    if (latest) meta.push(`آخر فصل ${latest.number}`);
    if (item.chapters_count) meta.push(`${item.chapters_count} فصلًا`);
    if (item.failed_count > 0) meta.push(`${item.failed_count} فشل`);
    card.append(cover,
      el('div', { class: 'manga-title', title: displayTitle(item) }, displayTitle(item)),
      el('div', { class: 'manga-meta' }, meta.flatMap((m, i) => (i ? [el('span', { class: 'dot' }), m] : [m])))
    );
    if (item.chapters_count) {
      const pct = Math.round(100 * (item.chapters_read || 0) / item.chapters_count);
      card.append(el('div', { class: 'card-progress' },
        progressBar(pct),
        el('span', {}, `قُرئ ${item.chapters_read || 0} من ${item.chapters_count}`)
      ));
    }
    grid.append(card);
  });
  return grid;
}

function renderLibrarySection() {
  const lib = state.library;
  const items = lib.items || [];
  const section = el('section', {});

  const head = el('div', { class: 'section-head', id: 'library-section-head' },
    el('h2', { class: 'section-title' }, 'مكتبتك', items.length ? el('span', { class: 'section-count' }, `${items.length} عمل`) : null),
    el('div', { class: 'section-actions' },
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', title: 'إضافة عدة مانغا عربية دفعة واحدة من الروابط', onclick: openImportModal }, icon('plus'), 'استيراد دفعة'),
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => { state.library.items = state.library.items || []; loadLibrary(); } }, icon('sync'), 'تحديث')));
  section.append(head);

  const importNote = state.library.importNote;
  if (importNote) section.append(el('div', { class: 'error-box warn', style: { marginBottom: '12px' } }, icon('alert'), el('div', {}, importNote)));

  if (lib.error) {
    section.append(el('div', { class: 'error-box' }, icon('alert'), el('div', {}, lib.error)));
    return section;
  }
  if (lib.loading && !lib.items) {
    section.append(el('div', { class: 'manga-grid' }, Array.from({ length: 8 }, () =>
      el('div', {}, el('div', { class: 'skeleton skeleton-cover' }), el('div', { class: 'skeleton skeleton-line', style: { width: '80%' } }), el('div', { class: 'skeleton skeleton-line', style: { width: '48%' } }))
    )));
    return section;
  }
  if (!items.length) {
    section.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-art' }, 'ح'),
      el('h3', {}, state.user ? 'مكتبتك فارغة بعد' : 'سجّل الدخول لترى مكتبتك'),
      state.user ? null : el('button', { class: 'btn btn-primary', type: 'button',
        onclick: () => openAuthModal('login') }, 'تسجيل الدخول / إنشاء حساب'),
      el('p', {}, 'ابحث في الأعلى عن مانغا وأضفها، وسنتولى نحن متابعة الفصول الجديدة وترجمتها إلى العربية تلقائيًا.')
    ));
    return section;
  }

  const active = items.find((i) => i.translating);
  if (active) {
    const percent = Math.max(0, Math.min(100, Number(active.translating.progress) || 0));
    section.append(el('div', { class: 'activity-strip' },
      el('span', { class: 'pulse' }),
      el('span', {}, `جارٍ ترجمة الفصل ${active.translating.number} من «${displayTitle(active)}»`),
      progressBar(percent),
      el('span', { style: { fontWeight: 700, direction: 'ltr' } }, `${percent}%`)
    ));
  }

  // ---- folder toolbar: search, filters, sort ----
  const wrap = el('div', { id: 'library-grid-wrap' }, renderLibraryGrid(items));
  const refreshGrid = () => {
    const node = document.getElementById('library-grid-wrap');
    if (node) node.replaceChildren(renderLibraryGrid(state.library.items || []));
  };
  const queryInput = el('input', {
    type: 'search',
    class: 'library-search',
    placeholder: 'ابحث داخل مكتبتك…',
    'aria-label': 'بحث داخل المكتبة',
    value: state.library.query || '',
    oninput: (e) => {
      state.library.query = e.target.value;
      refreshGrid();
    },
  });
  const sortSelect = el('select', {
    class: 'library-sort',
    'aria-label': 'ترتيب المكتبة',
    onchange: (e) => {
      state.library.sortBy = e.target.value;
      try { localStorage.setItem('hibr.sort', state.library.sortBy); } catch { /* */ }
      refreshGrid();
    },
  }, [
    ['recent', 'الأحدث إضافة'],
    ['title', 'أبجديًا'],
    ['progress', 'الأكثر قراءة'],
    ['chapters', 'الأكثر فصولًا'],
    ['new', 'الأكثر جديدًا'],
  ].map(([val, label]) => el('option', { value: val, selected: state.library.sortBy === val }, label)));
  const filters = [
    ['all', 'الكل'],
    ['reading', 'أقرأها الآن'],
    ['completed', 'أنهيتها'],
    ['plan_to_read', 'أخطط لقراءتها'],
    ['favorite', 'المفضلة'],
    ['history', 'سجل القراءة'],
    ['unread', 'غير مقروءة'],
    ['new', 'بها جديد'],
    ['translating', 'قيد الترجمة'],
    ['failed', 'بها فشل'],
  ];
  const chipRow = el('div', { class: 'filter-chips' }, filters.map(([key, label]) =>
    el('button', {
      type: 'button',
      class: 'filter-chip chip' + (state.library.filter === key ? ' active' : ''),
      'aria-pressed': String(state.library.filter === key),
      onclick: () => {
        state.library.filter = key;
        renderLibraryRegion();
      },
    }, label)
  ));
  section.append(el('div', { class: 'library-toolbar' }, queryInput, sortSelect, chipRow));
  section.append(wrap);
  return section;
}

function openManga(id) {
  location.hash = `#/manga/${encodeURIComponent(id)}`;
}

async function removeManga(item) {
  const ok = window.confirm(`إزالة «${displayTitle(item)}» من مكتبتك؟\nيبقى تقدم قراءتك محفوظًا في حسابك.`);
  if (!ok) return;
  try {
    await api('/library/' + encodeURIComponent(item.id), { method: 'DELETE' });
    toast('أُزيلت من المكتبة.', 'success');
    state.library.items = (state.library.items || []).filter((i) => i.id !== item.id);
    renderLibraryRegion();
    loadLibrary();
  } catch (e) {
    toast(e.message, 'error');
  }
}

function openImportModal() {
  const ta = el('textarea', {
    class: 'import-textarea',
    dir: 'ltr',
    rows: '7',
    spellcheck: 'false',
    placeholder: 'الصق رابط المانغا هنا\nرابط واحد في كل سطر',
    'aria-label': 'روابط المانغا للاستيراد',
  });
  const resultBox = el('div', { class: 'import-results hidden' });
  const startBtn = el('button', { class: 'btn btn-primary', type: 'button' }, icon('plus'), 'ابدأ الاستيراد');
  startBtn.addEventListener('click', async () => {
    const items = ta.value.split(/\s+/).map((x) => x.trim()).filter(Boolean);
    if (!items.length) {
      toast('ألصق رابطًا واحدًا على الأقل (رابط في كل سطر).', 'error');
      ta.focus();
      return;
    }
    startBtn.disabled = true;
    startBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ الاستيراد… قد يستغرق دقائق');
    try {
      const res = await api('/library/import', { method: 'POST', body: { items } });
      resultBox.classList.remove('hidden');
      resultBox.replaceChildren(...(res.results || []).map((r) => {
        const label = r.title || r.input || r.id;
        if (r.status === 'imported') {
          return el('div', { class: 'import-row ok' }, icon('check'),
            el('span', {}, `أُضيفت «${label}» (${r.added || 0} فصلًا${r.queued ? `، ${r.queued} في قائمة الترجمة` : ''})`));
        }
        if (r.status === 'exists') {
          return el('div', { class: 'import-row' }, icon('info'), el('span', {}, `«${label}» موجودة في المكتبة مسبقًا`));
        }
        return el('div', { class: 'import-row err' }, icon('alert'), el('span', {}, `${r.input}: ${r.error || 'فشل الاستيراد'}`));
      }));
      toast(res.imported ? `استُورد ${res.imported} عملًا جديدًا${res.existing ? `، و${res.existing} موجودة مسبقًا` : ''}.` : 'لم يُستورد أي عمل جديد.', res.imported ? 'success' : 'info');
      if (res.imported) {
        state.library.items = null;
        loadLibrary();
      }
    } catch (e) {
      toast(e.message, 'error');
    }
    startBtn.disabled = false;
    startBtn.replaceChildren(icon('plus'), 'ابدأ الاستيراد');
  });
  const modal = el('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'import-title' },
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'import-title' }, 'استيراد دفعة من الروابط'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, 'الصق روابط المانغا — رابط واحد في كل سطر، حتى 50 رابطًا.')
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق', onclick: closeModal }, icon('x'))
    ),
    el('div', { class: 'modal-body' },
      ta,
      el('p', { class: 'modal-note', style: { marginTop: '8px' } }, 'تُجلب آخر الفصول العربية لكل عمل وتُضاف إلى المكتبة وتُقرأ مباشرة.'),
      resultBox
    ),
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'يمكنك لصق رابط صفحة المانغا مباشرة.'),
      startBtn
    )
  );
  mountModal(modal);
  setTimeout(() => { try { ta.focus(); } catch { /* */ } }, 40);
}

/* --------------------------------------------------------------------------
   Notifications center
   -------------------------------------------------------------------------- */

const NOTIF_ICON = {
  new_chapter: 'book',
  translation_done: 'check',
  translation_failed: 'alert',
};

async function openNotifications() {
  const body = el('div', { class: 'activity-list notif-list' }, el('span', { class: 'setting-help' }, 'جارٍ التحميل…'));
  const markBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button' }, icon('check'), 'تعليم الكل كمقروء');
  let items = [];
  const draw = () => {
    body.replaceChildren();
    if (!items.length) {
      body.append(el('span', { class: 'setting-help' }, 'لا توجد إشعارات بعد. ستظهر هنا الفصول الجديدة واكتمال الترجمات.'));
      return;
    }
    for (const it of items) {
      const target = it.chapter_id && it.kind !== 'new_chapter'
        ? `#/read/${it.chapter_id}`
        : (it.manga_id ? `#/manga/${encodeURIComponent(it.manga_id)}` : null);
      const row = el('div', { class: 'activity-item notif-item' + (it.read ? '' : ' is-unread') },
        el('span', { class: 'chip ' + (it.kind === 'translation_failed' ? 'chip-failed' : it.kind === 'new_chapter' ? 'chip-new' : 'chip-ready') }, icon(NOTIF_ICON[it.kind] || 'bell')),
        el('div', { class: 'activity-info' },
          el('div', { class: 'activity-title' }, it.title || ''),
          el('div', { class: 'activity-msg' }, it.body || ''),
          target ? el('a', { class: 'notif-link', href: target, onclick: () => markRead([it.id]) }, it.kind === 'new_chapter' ? 'فتح صفحة المانغا' : 'فتح الفصل') : null
        ),
        el('span', { class: 'activity-time', dir: 'ltr' }, fmtDate(it.created_at))
      );
      body.append(row);
    }
  };
  const markRead = async (ids, all = false) => {
    try {
      const res = await api('/notifications/read', { method: 'POST', body: all ? { all: true } : { ids } });
      items = res.items || items;
      notifState.unread = Number(res.unread) || 0;
      updateNotifBadge();
      draw();
    } catch (e) {
      toast(e.message, 'error');
    }
  };
  markBtn.addEventListener('click', async () => {
    markBtn.disabled = true;
    await markRead([], true);
    markBtn.disabled = false;
    closeModal();
    toast('عُلّمت كل الإشعارات كمقروءة.', 'success');
  });
  const modal = el('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'notif-title' },
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'notif-title' }, 'الإشعارات'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, 'الفصول الجديدة في مكتبتك واكتمال الترجمات — محفوظة على الخادم وتصلك أيضًا على الهاتف.')
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق', onclick: closeModal }, icon('x'))
    ),
    el('div', { class: 'modal-body' }, buildPushOptIn(), body),
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'تُحدَّث القائمة تلقائيًا كل بضع ثوانٍ أثناء فتح التطبيق.'),
      markBtn)
  );
  mountModal(modal);
  try {
    const d = await api('/notifications?limit=40');
    items = d.items || [];
    notifState.unread = Number(d.unread) || 0;
    updateNotifBadge();
    draw();
  } catch (e) {
    body.replaceChildren(el('span', { class: 'setting-help' }, e.message));
  }
}

/* --------------------------------------------------------------------------
   Manga detail view
   -------------------------------------------------------------------------- */

function lazyWhenVisible(node, fn) {
  if (!('IntersectionObserver' in window)) { fn(); return; }
  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) { io.disconnect(); fn(); }
  }, { rootMargin: '600px' });
  io.observe(node);
}

async function renderDetailView() {
  document.title = 'حِبْر — تفاصيل المانغا';
  const app = document.getElementById('app');
  const id = state.route.id;
  const back = el('div', { class: 'detail-top' }, el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'المكتبة'));
  const card = cardCache.get(String(id));
  if (card && !hasCachedApi('/library/' + encodeURIComponent(id))) {
    document.title = `${displayTitle(card)} — حِبْر`;
    app.replaceChildren(el('div', { class: 'view' }, back,
      el('section', { class: 'detail-hero' },
        el('div', { class: 'detail-hero-inner' },
          el('div', { class: 'detail-cover' }, coverNode(card, { eager: true })),
          el('div', { class: 'detail-info' },
            el('h1', { class: 'detail-title' }, displayTitle(card)),
            el('p', { class: 'setting-help' }, 'جارٍ تحميل الفصول…')))),
      skeletonRows(3)));
  } else {
    app.replaceChildren(el('div', { class: 'view' }, back, skeletonRows(3), skeletonGrid(6)));
  }
  state.detail = null;
  try {
    const d = await api('/library/' + encodeURIComponent(id));
    if (state.route.name !== 'manga' || state.route.id !== id) return;
    state.detail = d;
  } catch (e) {
    if (state.route.name !== 'manga' || state.route.id !== id) return;
    app.replaceChildren(el('div', { class: 'view' }, back, el('div', { class: 'error-box' }, icon('alert'), el('div', {}, e.message))));
    return;
  }
  drawDetail();
}

function drawDetail() {
  const d = state.detail;
  if (!d) return;
  document.title = `${displayTitle(d)} — حِبْر`;
  const app = document.getElementById('app');
  const y = window.scrollY;
  app.replaceChildren(buildDetailView(d));
  window.scrollTo(0, y);
  scheduleDetailPoll();
}

function scheduleDetailPoll() {
  clearTimeout(state.detailPollTimer);
  const d = state.detail;
  if (!d) return;
  const busy = d.chapters.some((c) => c.status === 'queued' || c.status === 'translating');
  if (!busy || state.route.name !== 'manga') return;
  state.detailPollTimer = setTimeout(async () => {
    if (state.route.name !== 'manga') return;
    try {
      const fresh = await api('/library/' + encodeURIComponent(state.route.id));
      if (state.route.name !== 'manga') return;
      state.detail = fresh;
      drawDetail();
    } catch {
      scheduleDetailPoll();
    }
  }, 2500);
}

function buildDetailView(d) {
  const view = el('div', { class: 'view' });
  view.append(el('div', { class: 'detail-top' },
    el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'المكتبة'),
    el('span', { class: 'chip chip-soft' }, d.last_checked_at ? `آخر فحص: ${fmtDate(d.last_checked_at)}` : 'لم يُفحص بعد')
  ));
  if (d.stale) view.append(staleBanner(d.message));

  // ---- hero ----
  const isArabicSource = d.source === 'asq';
  const chips = [];
  if (isArabicSource) chips.push(el('span', { class: 'chip chip-ready', title: 'فصول هذا العمل مترجمة للعربية' }, 'ترجمة عربية'));
  if (d.year) chips.push(el('span', { class: 'chip chip-lang' }, d.year));
  if (d.status) chips.push(el('span', { class: 'chip chip-lang' }, MANGA_STATUS[d.status] || d.status));
  if (d.author) chips.push(el('span', { class: 'chip chip-soft', title: 'المؤلف' }, `المؤلف: ${d.author}`));
  if (d.artist && d.artist !== d.author) chips.push(el('span', { class: 'chip chip-soft', title: 'الرسام' }, `الرسام: ${d.artist}`));
  (d.tags || []).slice(0, 8).forEach((t) => chips.push(el('a', {
    class: 'chip chip-soft', href: `#/discover?genre=${encodeURIComponent(t)}`,
    title: `تصفح مانغا ${t}`,
  }, t)));
  const detailRating = ratingOf(d);
  if (detailRating) chips.push(el('span', { class: 'badge badge-rating', title: 'تقييم القراء' },
    `★ ${detailRating.toFixed(1)}${ratingCountOf(d) ? ` (${ratingCountOf(d)})` : ''}`));
  if (d.favorite) chips.push(el('span', { class: 'badge badge-fav' }, '★ في المفضلة'));
  if (d.stats && d.stats.new > 0) chips.push(el('span', { class: 'badge' }, `+${d.stats.new} فصل جديد`));

  const desc = d.description ? String(d.description).trim() : '';
  let descNode = null;
  if (desc) {
    descNode = el('p', { class: 'detail-desc clamped' }, desc);
    if (desc.length > 260) {
      const toggle = el('button', { class: 'btn btn-ghost btn-sm', type: 'button', style: { padding: '2px 8px', marginTop: '4px' } }, 'قراءة المزيد');
      toggle.addEventListener('click', () => {
        const clamped = descNode.classList.toggle('clamped');
        toggle.textContent = clamped ? 'قراءة المزيد' : 'أقل';
      });
      descNode = el('div', {}, descNode, toggle);
    }
  }

  const autoSwitch = el('input', { type: 'checkbox', checked: Boolean(d.auto_translate) });
  autoSwitch.addEventListener('change', async () => {
    autoSwitch.disabled = true;
    try {
      const fresh = await api('/library/' + encodeURIComponent(d.id), { method: 'PATCH', body: { auto_translate: autoSwitch.checked } });
      state.detail = { ...state.detail, ...fresh };
      toast(autoSwitch.checked ? 'ستُترجم الفصول الجديدة تلقائيًا.' : 'أُوقفت الترجمة التلقائية لهذه المانغا.', 'success');
    } catch (e) {
      autoSwitch.checked = !autoSwitch.checked;
      toast(e.message, 'error');
    }
    autoSwitch.disabled = false;
  });

  const statusSelect = el('select', { class: 'library-sort status-select', 'aria-label': 'حالة القراءة',
    onchange: async (e) => {
      if (!requireLogin()) { e.target.value = d.user_status || 'reading'; return; }
      try {
        const fresh = await api('/library/' + encodeURIComponent(d.id),
          { method: 'PATCH', body: { status: e.target.value } });
        state.detail = { ...state.detail, ...fresh };
        toast('حُفظت حالة القراءة في حسابك.', 'success');
      } catch (err) { toast(err.message, 'error'); }
    } },
    Object.entries(USER_STATUS).map(([val, label]) =>
      el('option', { value: val, selected: (d.user_status || 'reading') === val }, label)));
  const favBtn = el('button', { class: 'btn btn-ghost btn-sm' + (d.favorite ? ' fav-on' : ''), type: 'button',
    onclick: async () => {
      if (!requireLogin()) return;
      try {
        const fresh = await api('/library/' + encodeURIComponent(d.id),
          { method: 'PATCH', body: { favorite: !d.favorite } });
        state.detail = { ...state.detail, ...fresh };
        drawDetail();
      } catch (err) { toast(err.message, 'error'); }
    } }, d.favorite ? '★ في المفضلة' : '☆ أضف للمفضلة');
  const syncBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => syncNow(syncBtn) }, icon('sync'), 'مزامنة الآن');
  const listBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
    title: 'أضف هذا العمل إلى قائمة قراءة خاصة بك',
    onclick: () => openAddToList(d) }, icon('list'), 'أضف إلى قائمة');
  const addBtn = !d.in_library ? el('button', {
    class: 'btn btn-primary btn-lg', type: 'button',
    onclick: async () => {
      await addManga({ id: d.id, title: d.title, title_ar: d.title_ar, source: d.source });
      if (state.route.name === 'manga' && state.route.id === d.id) renderDetailView();
    },
  }, icon('plus'), d.catalog_only ? 'أضف إلى مكتبتي واجلب الفصول' : 'أضف إلى مكتبتي') : null;
  const delBtn = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button', onclick: () => removeFromDetail(d) }, icon('trash'), 'إزالة');
  const untranslated = Number((d.stats || {}).untranslated) || 0;
  const bulkBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'إضافة كل الفصول غير المترجمة إلى قائمة الترجمة (بأولوية خلفية)',
    disabled: untranslated === 0,
    onclick: () => bulkTranslate(d),
  }, icon('translate'), untranslated ? `ترجمة غير المترجم (${untranslated})` : 'كل الفصول مترجمة');
  const moreBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: isArabicSource
      ? 'جلب فصول أقدم'
      : 'جلب فصول أقدم',
    onclick: () => loadMoreChapters(d, moreBtn),
  }, icon('download'), 'جلب فصول أقدم');
  const glossaryBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'قاموس الأسماء والمصطلحات الخاص بهذه المانغا',
    onclick: () => openGlossary(d),
  }, icon('glossary'), 'قاموس الترجمة');
  const rerenderBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'إعادة رسم الصفحات المترجمة بالخط وإعدادات الطباعة الحالية دون إعادة ترجمة',
    onclick: () => rerenderManga(d, rerenderBtn),
  }, icon('palette'), 'إعادة رسم المترجم');

  const chaptersAsc = [...(d.chapters || [])].sort((a, b) =>
    (parseFloat(a.number) || 0) - (parseFloat(b.number) || 0));
  const inProgress = [...chaptersAsc].reverse()
    .find((c) => !c.read && Number(c.last_page) > 0);
  const firstUnread = chaptersAsc.find((c) => !c.read);
  const startChapter = inProgress || firstUnread || chaptersAsc[0] || null;
  const anyRead = chaptersAsc.some((c) => c.read || Number(c.last_page) > 0);
  const startBtn = startChapter ? el('button', {
    class: 'btn btn-primary btn-lg', type: 'button',
    'aria-label': `${anyRead ? 'متابعة' : 'بدء'} قراءة ${displayTitle(d)} من الفصل ${startChapter.number}`,
    onclick: () => openReader(startChapter.id),
  }, icon('play'), anyRead
    ? `تابع من الفصل ${startChapter.number}`
    : `ابدأ القراءة · الفصل ${startChapter.number}`) : null;
  const detailExtras = el('div', { class: 'detail-extras',
    style: { display: 'grid', gap: '10px', marginTop: '14px' } },
    buildRatingWidget(d), buildShareRow(d));

  const hero = el('section', { class: 'detail-hero' },
    el('div', { class: 'detail-backdrop', style: d.cover_url ? { backgroundImage: `url("${d.cover_url}")` } : {} }),
    el('div', { class: 'detail-hero-inner' },
      el('div', { class: 'detail-cover' }, coverNode(d, { eager: true })),
      el('div', { class: 'detail-info' },
        el('h1', { class: 'detail-title' }, displayTitle(d)),
        d.title_ar && d.title_ar !== d.title ? el('p', { class: 'detail-alt' }, d.title_ar) : null,
        chips.length ? el('div', { class: 'detail-chips' }, chips) : null,
        descNode,
        el('div', { class: 'detail-stats' },
          el('span', { class: 'stat' }, el('b', {}, String((d.stats || {}).total)), 'فصلًا'),
          el('span', { class: 'stat' }, el('b', {}, String(d.stats.translated)), 'جاهز للقراءة'),
          d.stats.new > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.new)), 'جديد') : null,
          d.stats.translating > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.translating)), 'قيد الترجمة') : null
        ),
        el('div', { class: 'detail-actions' },
          addBtn,
          startBtn,
          statusSelect, favBtn, listBtn,
          syncBtn,
          isArabicSource ? null : bulkBtn,
          moreBtn,
          isArabicSource ? null : glossaryBtn,
          isArabicSource ? null : rerenderBtn,
          isArabicSource ? null : el('label', { class: 'switch', title: 'ترجمة الفصول الجديدة تلقائيًا عند نزولها' }, autoSwitch, el('span', { class: 'switch-track' }), el('span', {}, 'ترجمة تلقائية للفصول الجديدة')),
          delBtn
        ),
        detailExtras,
        d.last_error ? el('div', { class: 'detail-errors' }, el('div', { class: 'error-box warn' }, icon('alert'), el('div', {}, `تعذّر آخر فحص: ${d.last_error}`))) : null
      )
    )
  );
  view.append(hero);

  // ---- chapters ----
  const chapters = d.chapters || [];
  const head = el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, 'الفصول', el('span', { class: 'section-count' }, `${chapters.length} فصلًا`)),
    el('div', { class: 'section-actions' }, el('span', { class: 'chip chip-soft' }, icon('clock'), 'نفحص الفصول الجديدة تلقائيًا كل بضع دقائق'))
  );
  view.append(head);

  if (!chapters.length) {
    view.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-art' }, '…'),
      el('h3', {}, 'لا توجد فصول متاحة بعد'),
      el('p', {}, isArabicSource
        ? (d.catalog_only ? 'هذا العمل في الكتالوج ولم تُجلب فصوله بعد. اضغط «أضف إلى مكتبتي واجلب الفصول».' : 'لم نعثر على فصول منشورة لهذا العمل حتى الآن. اضغط «مزامنة الآن» لاحقًا للتحقق مجددًا.')
        : 'لا توجد فصول عربية لهذا العمل بعد. اضغط «مزامنة الآن» لاحقًا.')
    ));
    view.append(buildSimilarSection(d));
    view.append(renderCommentsSection(d));
    return view;
  }

  const list = el('div', { class: 'chapter-list' });
  let visibleChapters = chapters;
  let shownChapters = 0;
  const renderChapterBatch = () => {
    const next = visibleChapters.slice(shownChapters, shownChapters + 60);
    for (const ch of next) list.append(buildChapterRow(ch, d));
    shownChapters += next.length;
    if (!visibleChapters.length) {
      list.append(el('div', { class: 'empty' }, el('p', {}, 'لا توجد فصول مطابقة لبحثك.')));
    } else if (shownChapters < visibleChapters.length) {
      const more = el('button', { class: 'btn btn-ghost', type: 'button', style: { margin: '14px auto', display: 'block' },
        onclick: () => { more.remove(); renderChapterBatch(); } },
        `عرض المزيد من الفصول (${visibleChapters.length - shownChapters} متبقٍ)`);
      list.append(more);
    }
  };
  const chapterSearch = el('input', { class: 'auth-input chapter-search', type: 'search',
    inputmode: 'search', placeholder: 'ابحث برقم الفصل أو عنوانه…',
    'aria-label': 'بحث في الفصول' });
  let sortAsc = false;
  const sortBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button' }, 'الأحدث أولًا');
  const applyChapterFilter = () => {
    const q = chapterSearch.value.trim().toLowerCase();
    visibleChapters = chapters.filter((ch) => !q
      || String(ch.number).toLowerCase().includes(q)
      || String(ch.title || '').toLowerCase().includes(q));
    if (sortAsc) visibleChapters = [...visibleChapters].sort((a, b) =>
      (parseFloat(a.number) || 0) - (parseFloat(b.number) || 0));
    shownChapters = 0;
    list.replaceChildren();
    renderChapterBatch();
  };
  chapterSearch.addEventListener('input', applyChapterFilter);
  sortBtn.addEventListener('click', () => {
    sortAsc = !sortAsc;
    sortBtn.textContent = sortAsc ? 'الأقدم أولًا' : 'الأحدث أولًا';
    applyChapterFilter();
  });
  view.append(el('div', { class: 'chapter-tools' }, chapterSearch, sortBtn));
  renderChapterBatch();
  view.append(list);

  view.append(el('p', { class: 'modal-note', style: { marginTop: '18px', textAlign: 'center' } },
    isArabicSource
      ? 'الفصول بترجمة عربية جاهزة كما نشرها فريق الترجمة الأصلي، والمحتوى مملوك لأصحابه. تُجلب الصفحات عند فتح الفصل أول مرة ثم تُحفظ للقراءة دون اتصال.'
      : 'اضغط على أي فصل لقراءته.'));
  view.append(buildSimilarSection(d));
  view.append(renderCommentsSection(d));
  return view;
}


/* --------------------------------------------------------------------------
   Moderation (admin only; controls are hidden for everyone else and the
   API enforces admin rights regardless of what the UI shows)
   -------------------------------------------------------------------------- */

async function toggleBanUser(author, after) {
  const banned = Boolean(author.is_banned);
  let reason = null;
  if (banned) {
    if (!window.confirm(`رفع الحظر عن ${author.username}؟ سيتمكن من الدخول والتعليق مجددًا.`)) return;
  } else {
    reason = window.prompt(
      `حظر ${author.username}؟ ستُنهى جلساته فورًا ولن يستطيع الدخول أو التعليق.\nسبب الحظر (اختياري، سيظهر له عند محاولة الدخول):`, '');
    if (reason == null) return;
  }
  try {
    await api(`/admin/users/${author.id}/${banned ? 'unban' : 'ban'}`,
      { method: 'POST', body: { reason: reason ? reason.trim() || null : null } });
    toast(banned ? `رُفع الحظر عن ${author.username} ✓`
      : `حُظر ${author.username} وأُنهيت جلساته ✓`, 'success');
    if (after) after();
  } catch (e) { toast(e.message, 'error'); }
}

function banToggleButton(author, after) {
  return el('button', { class: 'btn btn-ghost btn-sm comment-mod', type: 'button',
    title: author.is_banned ? 'رفع الحظر عن هذا الكاتب' : 'حظر هذا الكاتب (مدير الموقع)',
    onclick: () => toggleBanUser(author, after) },
    author.is_banned ? 'رفع الحظر' : 'حظر الكاتب');
}

function buildAdminReportsSection() {
  const list = el('div', { class: 'reports-list' },
    el('span', { class: 'setting-help' }, 'جارٍ تحميل البلاغات…'));
  const count = el('span', { class: 'section-count' }, '');
  const section = el('section', { class: 'profile-card admin-reports' },
    el('h3', { class: 'profile-card-title' }, 'بلاغات التعليقات', count),
    el('p', { class: 'modal-note' },
      'أنت مدير الموقع: راجع البلاغات المعلّقة، ثم تجاهل البلاغ أو احذف التعليق أو احظر كاتبه.'),
    list);

  const resolve = async (report, action, btn) => {
    if (action === 'delete_comment'
        && !window.confirm('حذف هذا التعليق نهائيًا؟')) return;
    btn.disabled = true;
    try {
      await api(`/admin/reports/${report.id}/resolve`,
        { method: 'POST', body: { action } });
      toast(action === 'delete_comment' ? 'حُذف التعليق ✓' : 'تُجاهل البلاغ ✓', 'success');
      load();
    } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
  };

  const reportNode = (r) => {
    const author = (r.comment && r.comment.author) || {};
    const dismissBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
      onclick: (e) => resolve(r, 'dismiss', e.currentTarget) }, 'تجاهل البلاغ');
    const deleteBtn = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button',
      onclick: (e) => resolve(r, 'delete_comment', e.currentTarget) },
      icon('trash'), 'حذف التعليق');
    const actions = el('div', { class: 'report-actions' }, dismissBtn, deleteBtn);
    if (author.id && !author.is_admin) actions.append(banToggleButton(author, load));
    return el('article', { class: 'report-item' },
      el('div', { class: 'report-meta' },
        el('span', {}, `بلاغ من ${r.reporter.username} · ${fmtDate(r.created_at)}`),
        r.reason ? el('span', { class: 'report-reason' }, `السبب: ${r.reason}`) : null),
      // Comment text is a text node via el(): markup can never execute.
      el('p', { class: 'comment-body report-body' }, r.comment ? r.comment.body : ''),
      el('div', { class: 'report-meta' },
        el('span', {}, `تعليق ${author.username || 'قارئ'}`),
        author.is_banned ? el('span', { class: 'banned-badge' }, 'محظور') : null,
        r.comment && (r.comment.manga_title || r.comment.manga_id)
          ? el('span', {}, `على: ${r.comment.manga_title || r.comment.manga_id}`) : null),
      actions);
  };

  const load = async () => {
    try {
      const data = await api('/admin/reports');
      const items = data.items || [];
      count.textContent = items.length ? `${data.total} بلاغ معلّق` : '';
      list.replaceChildren();
      if (!items.length) {
        list.append(el('p', { class: 'modal-note' }, 'لا توجد بلاغات معلّقة ✓'));
      }
      for (const r of items) list.append(reportNode(r));
    } catch (e) {
      list.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  load();
  return section;
}

/* --------------------------------------------------------------------------
   Comments (per manga; plain text only, rendered as text nodes)
   -------------------------------------------------------------------------- */

function renderCommentsSection(d, opts = {}) {
  const chapterId = opts.chapterId || null;
  const chapterNumber = opts.chapterNumber || null;
  const list = el('div', { class: 'comments-list' },
    el('span', { class: 'setting-help' }, 'جارٍ تحميل التعليقات…'));
  const count = el('span', { class: 'section-count' }, '');
  let offset = 0;
  const moreBtn = el('button', { class: 'btn btn-ghost btn-sm hidden', type: 'button' },
    'عرض تعليقات أقدم');

  const commentNode = (c) => {
    const isAdmin = Boolean(state.user && state.user.is_admin);
    const head = el('div', { class: 'comment-head' },
      avatarNode(c.user, 'avatar avatar-sm'),
      el('b', { class: 'comment-author' }, c.user.username),
      c.user.is_admin ? el('span', { class: 'admin-badge' }, 'مدير الموقع') : null,
      c.user.is_banned ? el('span', { class: 'banned-badge' }, 'محظور') : null,
      el('span', { class: 'level-badge' }, `${c.user.level_icon || ''} ${c.user.level_title || ''}`),
      c.chapter_number ? el('span', { class: 'chip chip-soft comment-chapter' }, `الفصل ${c.chapter_number}`) : null,
      el('span', { class: 'comment-time' }, fmtDate(c.created_at)));
    const actions = el('div', { class: 'comment-actions' });
    if (state.user && !c.mine) {
      const reportBtn = el('button', { class: 'btn btn-ghost btn-sm comment-mod',
        type: 'button', title: 'إبلاغ الإدارة عن هذا التعليق' }, 'إبلاغ');
      reportBtn.addEventListener('click', async () => {
        const reason = window.prompt('سبب الإبلاغ (اختياري):', '');
        if (reason == null) return;
        reportBtn.disabled = true;
        try {
          const d = await api('/comments/' + c.id + '/report',
            { method: 'POST', body: { reason: reason.trim() || null } });
          toast(d.already_reported ? 'سبق أن أبلغت عن هذا التعليق.'
            : 'وصل بلاغك إلى الإدارة، شكرًا لك ✓', 'success');
          reportBtn.textContent = 'تم الإبلاغ ✓';
        } catch (e) { toast(e.message, 'error'); reportBtn.disabled = false; }
      });
      actions.append(reportBtn);
    }
    if (isAdmin && !c.mine && c.user.id && !c.user.is_admin) {
      actions.append(banToggleButton(c.user, () => load(true)));
    }
    if (c.mine || isAdmin) {
      actions.append(el('button', { class: 'btn btn-ghost btn-sm comment-del', type: 'button',
        title: c.mine ? 'حذف تعليقي' : 'حذف التعليق (مدير الموقع)', onclick: async () => {
          if (!window.confirm('حذف هذا التعليق؟')) return;
          try { await api('/comments/' + c.id, { method: 'DELETE' }); load(true); }
          catch (e) { toast(e.message, 'error'); }
        } }, icon('trash')));
    }
    if (actions.childNodes.length) head.append(actions);
    // Body is a text node via el(): markup in comments can never execute.
    return el('article', { class: 'comment' }, head, el('p', { class: 'comment-body' }, c.body));
  };

  const load = async (reset = false) => {
    if (reset) { offset = 0; list.replaceChildren(); }
    try {
      const qs = chapterId ? `&chapter_id=${chapterId}` : '';
      const data = await api(`/manga/${encodeURIComponent(d.id)}/comments?limit=30&offset=${offset}${qs}`);
      count.textContent = data.total ? `${data.total} تعليق` : '';
      if (reset && !(data.items || []).length) {
        list.append(el('p', { class: 'modal-note' }, 'لا توجد تعليقات بعد. كن أول من يعلّق!'));
      }
      for (const c of data.items || []) list.append(commentNode(c));
      offset += (data.items || []).length;
      moreBtn.classList.toggle('hidden', offset >= (data.total || 0));
    } catch (e) {
      list.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  moreBtn.addEventListener('click', () => load(false));

  let composer;
  if (state.user) {
    const input = el('textarea', { class: 'comment-input', rows: '3', maxlength: '1000',
      placeholder: chapterId ? `شارك رأيك في الفصل ${chapterNumber || ''}…` : 'شارك رأيك في هذه المانغا…',
      'aria-label': 'اكتب تعليقًا' });
    const post = el('button', { class: 'btn btn-primary btn-sm', type: 'button' }, 'نشر التعليق');
    post.addEventListener('click', async () => {
      const text = input.value.trim();
      if (!text) { input.focus(); return; }
      post.disabled = true;
      try {
        await api(`/manga/${encodeURIComponent(d.id)}/comments`,
          { method: 'POST', body: { body: text, chapter_id: chapterId } });
        input.value = '';
        toast('نُشر تعليقك ✓', 'success');
        load(true);
      } catch (e) { toast(e.message, 'error'); }
      post.disabled = false;
    });
    composer = el('div', { class: 'comment-composer' },
      avatarNode(state.user, 'avatar avatar-sm'), input, post);
  } else {
    composer = el('div', { class: 'comment-login' },
      el('span', {}, 'سجّل الدخول لتشارك في التعليقات.'),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button',
        onclick: () => openAuthModal('login') }, 'تسجيل الدخول'));
  }

  const section = el('section', { class: 'comments-section' },
    el('div', { class: 'section-head' },
      el('h2', { class: 'section-title' },
        chapterId ? `تعليقات الفصل ${chapterNumber || ''}` : 'التعليقات', count)),
    composer, list, moreBtn);
  lazyWhenVisible(section, () => load(true));
  return section;
}

function chapterStatusChip(ch) {
  if (ch.status === 'queued' || ch.status === 'translating') {
    const pct = ch.job ? ch.job.progress || 0 : 0;
    return el('div', { class: 'ch-progress' },
      ch.job && ch.job.status === 'running' ? el('div', { class: 'spinner', style: { width: '15px', height: '15px', borderWidth: '2px' } }) : icon('clock'),
      el('span', {}, ch.job && ch.job.status === 'running' ? `جارٍ الترجمة ${pct}%` : 'في الانتظار…'),
      progressBar(pct)
    );
  }
  if (ch.status === 'paused') return el('span', { class: 'chip chip-soft' }, icon('pause'), 'موقوف مؤقتًا');
  if (ch.status === 'ignored') return el('span', { class: 'chip chip-soft' }, 'تم تجاهله');
  if (ch.status === 'failed') return el('span', { class: 'chip chip-failed' }, icon('alert'), 'فشلت الترجمة');
  if (ch.is_translated) return el('span', { class: 'chip chip-ready' }, icon('check'), ch.language === 'ar' ? 'عربي جاهز' : 'مترجم وجاهز');
  return el('span', { class: 'chip chip-soft' }, 'غير مترجم');
}

function buildChapterRow(ch, d) {
  const busy = ch.status === 'queued' || ch.status === 'translating';
  const row = el('div', {
    class: 'chapter-row' + (ch.read ? ' is-read' : ''),
    role: 'link',
    tabindex: '0',
    'aria-label': `الفصل ${ch.number}`,
    onclick: () => openReader(ch.id),
    onkeydown: (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openReader(ch.id);
      }
    },
  });

  const meta = [el('span', {}, ch.pages_count ? `${ch.pages_count} صفحة` : 'عدد الصفحات يُحسب عند الفتح'), el('span', {}, langLabel(ch.language))];
  if (ch.group_name) meta.push(el('span', {}, ch.group_name));
  if (ch.publish_at) meta.push(el('span', {}, fmtDate(ch.publish_at)));
  if (ch.downloaded) meta.push(el('span', { style: { color: 'var(--teal)', fontWeight: 600 } }, 'محفوظ دون اتصال'));
  if (ch.read) meta.push(el('span', { style: { color: 'var(--teal)', fontWeight: 600 } }, 'مقروء'));

  const titleRow = el('div', { class: 'ch-title' },
    ch.is_new ? el('span', { class: 'ch-new-dot', title: 'جديد' }) : null,
    ch.title ? `${ch.title}` : 'بدون عنوان'
  );

  const main = el('div', { class: 'ch-main' },
    titleRow,
    el('div', { class: 'ch-meta' }, meta.flatMap((m, i) => (i ? [el('span', { class: 'dot', style: { width: '3px', height: '3px', borderRadius: '50%', background: 'currentColor', opacity: '.6' } }), m] : [m]))),
    ch.status === 'failed' && ch.error ? el('div', { class: 'ch-error', title: ch.error }, ch.error) : null
  );

  const actions = el('div', { class: 'ch-actions' });
  const readBtn = el('button', {
    class: 'btn btn-dark btn-sm',
    type: 'button',
    onclick: (e) => {
      e.stopPropagation();
      openReader(ch.id);
    },
  }, icon('book'), ch.read ? 'إعادة القراءة' : 'اقرأ');
  actions.append(readBtn);

  const stop = (e) => e.stopPropagation();
  if (busy) {
    actions.append(el('button', {
      class: 'btn btn-ghost btn-sm',
      type: 'button',
      title: 'إيقاف الترجمة مؤقتًا',
      'aria-label': 'إيقاف مؤقت',
      onclick: (e) => { stop(e); chapterAction(ch, 'pause', 'أُوقفت الترجمة مؤقتًا.'); },
    }, icon('pause')));
    actions.append(el('button', {
      class: 'btn btn-danger-ghost btn-sm',
      type: 'button',
      title: 'إلغاء الترجمة',
      'aria-label': 'إلغاء الترجمة',
      onclick: (e) => { stop(e); chapterAction(ch, 'cancel', 'أُلغيت الترجمة.'); },
    }, icon('stop')));
  } else if (ch.status === 'paused') {
    actions.append(el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      title: 'استئناف الترجمة',
      onclick: (e) => { stop(e); chapterAction(ch, 'resume', 'استُئنفت الترجمة.'); },
    }, icon('play'), 'استئناف'));
    actions.append(el('button', {
      class: 'btn btn-danger-ghost btn-sm',
      type: 'button',
      title: 'إلغاء الترجمة',
      'aria-label': 'إلغاء الترجمة',
      onclick: (e) => { stop(e); chapterAction(ch, 'cancel', 'أُلغيت الترجمة.'); },
    }, icon('stop')));
  } else if (!ch.is_translated) {
    const retry = ch.status === 'failed';
    actions.append(el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      title: retry ? 'إعادة محاولة ترجمة الصفحات الناقصة' : 'ترجمة هذا الفصل إلى العربية',
      onclick: (e) => {
        e.stopPropagation();
        translateChapter(ch.id);
      },
    }, icon(retry ? 'sync' : 'translate'), retry ? 'إعادة المحاولة' : 'ترجمة'));
    if (retry) {
      actions.append(el('button', {
        class: 'btn btn-ghost btn-sm',
        type: 'button',
        title: 'تجاهل هذا الفصل وإخفاء الخطأ',
        onclick: (e) => { stop(e); chapterAction(ch, 'ignore', 'تم تجاهل الفصل.'); },
      }, 'تجاهل'));
    }
  }

  row.append(
    el('div', { class: 'ch-num' }, el('small', {}, 'فصل'), el('strong', {}, ch.number || '؟')),
    main,
    el('div', { class: 'ch-status' }, chapterStatusChip(ch)),
    actions
  );
  return row;
}

async function refreshDetailQuiet() {
  if (state.route.name !== 'manga' || !state.route.id) return;
  try {
    const d = await api('/library/' + encodeURIComponent(state.route.id));
    if (state.route.name !== 'manga') return;
    state.detail = d;
    drawDetail();
  } catch {
    scheduleDetailPoll();
  }
}

async function syncNow(btn) {
  if (!state.detail) return;
  const original = Array.from(btn.childNodes);
  btn.disabled = true;
  btn.replaceChildren(icon('sync', 'spin'), 'جارٍ الفحص…');
  try {
    const res = await api('/library/' + encodeURIComponent(state.detail.id) + '/sync', { method: 'POST' });
    state.detail = res;
    const sr = res.sync_result || {};
    if (res.stale) {
      toast(res.message || 'المصدر غير متاح مؤقتًا — نعرض نسخة محفوظة', 'info');
    } else if (sr.added > 0) {
      toast(sr.queued > 0 ? `وُجد ${sr.added} فصلًا جديدًا، وجارٍ ترجمة ${sr.queued} منها تلقائيًا.` : `وُجد ${sr.added} فصلًا جديدًا وأُضيف إلى المكتبة.`, 'success');
    } else {
      toast('لا توجد فصول جديدة حتى الآن.', 'info');
    }
    drawDetail();
  } catch (e) {
    toast(e.message, 'error');
    btn.disabled = false;
    btn.replaceChildren(...original);
    refreshDetailQuiet();
  }
}

async function translateChapter(chapterId) {
  try {
    await api(`/chapters/${chapterId}/translate`, { method: 'POST' });
    toast('أُضيف الفصل إلى قائمة الترجمة — سنُعلمك حين يكتمل.', 'info');
    refreshDetailQuiet();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function chapterAction(ch, action, okMsg) {
  try {
    await api(`/chapters/${ch.id}/${action}`, { method: 'POST' });
    if (okMsg) toast(okMsg, 'success');
    refreshDetailQuiet();
  } catch (e) {
    toast(e.message, 'error');
    refreshDetailQuiet();
  }
}

async function bulkTranslate(d) {
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/translate-untranslated', {
      method: 'POST',
      body: { limit: 100, include_failed: false },
    });
    if (res.queued > 0) toast(`أُضيف ${res.queued} فصلًا إلى قائمة الترجمة بأولوية خلفية.`, 'success');
    else toast('لا توجد فصول جديدة قابلة للإضافة للترجمة.', 'info');
    refreshDetailQuiet();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function loadMoreChapters(d, btn) {
  const original = Array.from(btn.childNodes);
  btn.disabled = true;
  btn.replaceChildren(icon('sync', 'spin'), 'جارٍ جلب الفصول الأقدم…');
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/more', { method: 'POST', body: { count: 50 } });
    state.detail = res;
    const sr = res.sync_result || {};
    if (sr.added > 0) toast(`أُضيف ${sr.added} فصلًا أقدم إلى المكتبة (دون ترجمة تلقائية).`, 'success');
    else toast('لا توجد فصول أقدم إضافية.', 'info');
    drawDetail();
  } catch (e) {
    toast(e.message, 'error');
    btn.disabled = false;
    btn.replaceChildren(...original);
  }
}

async function rerenderManga(d, btn) {
  const original = Array.from(btn.childNodes);
  btn.disabled = true;
  btn.replaceChildren(icon('sync', 'spin'), 'جارٍ إعادة الرسم…');
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/rerender', { method: 'POST' });
    toast(`أُعيد رسم ${res.rerendered || 0} صفحة بالإعدادات الحالية.` + (res.skipped ? ` (تُخطّي ${res.skipped})` : ''), 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
  btn.disabled = false;
  btn.replaceChildren(...original);
}

async function openGlossary(d) {
  let entries;
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/glossary');
    entries = res.entries || [];
  } catch (e) {
    toast(e.message, 'error');
    return;
  }
  const rows = el('div', { class: 'glossary-rows' });
  const addRow = (entry = {}) => {
    const custom = (entry.origin || 'custom') === 'custom';
    const sourceInput = el('input', {
      type: 'text', class: 'gloss-input', placeholder: 'المصطلح بالإنجليزية', value: entry.source || '',
      'aria-label': 'المصطلح الأصلي', readonly: !custom ? 'readonly' : null, dir: 'ltr',
    });
    const targetInput = el('input', {
      type: 'text', class: 'gloss-input', placeholder: 'الترجمة العربية المعتمدة', value: entry.target || '',
      'aria-label': 'الترجمة المعتمدة',
    });
    const badge = el('span', { class: 'gloss-badge' + (custom ? ' custom' : '') },
      custom ? (entry.overrides_builtin ? 'تعديل مدمج' : 'مخصص') : 'مدمج');
    const row = el('div', { class: 'gloss-row', dataset: { custom: custom ? '1' : '0' } },
      badge, sourceInput, targetInput,
      custom ? el('button', {
        type: 'button', class: 'btn btn-danger-ghost btn-sm', title: 'حذف المصطلح', 'aria-label': 'حذف المصطلح',
        onclick: () => row.remove(),
      }, icon('trash')) : el('span', { class: 'gloss-reset-hint', title: 'عدّل الترجمة لتصبح قاعدة خاصة بهذه المانغا، أو أعدها كما كانت لتُلغى التعديلات.' }, 'افتراضي')
    );
    rows.append(row);
  };
  // Custom entries first, built-ins after.
  entries.filter((e) => e.origin !== 'builtin').forEach((e) => addRow(e));
  entries.filter((e) => e.origin === 'builtin').forEach((e) => addRow(e));

  const searchInput = el('input', {
    type: 'search', class: 'gloss-search', placeholder: 'صفِّ المصطلحات…', 'aria-label': 'تصفية المصطلحات',
    oninput: (e) => {
      const q = e.target.value.trim().toLowerCase();
      rows.querySelectorAll('.gloss-row').forEach((r) => {
        r.classList.toggle('hidden', Boolean(q) && !r.textContent.toLowerCase().includes(q));
      });
    },
  });
  const addBtn = el('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => { addRow({ origin: 'custom' }); rows.lastElementChild?.querySelector('input')?.focus(); } }, icon('plus'), 'إضافة مصطلح');
  const saveBtn = el('button', { type: 'button', class: 'btn btn-primary' }, icon('check'), 'حفظ القاموس');
  saveBtn.addEventListener('click', async () => {
    const payload = [];
    const seen = new Set();
    rows.querySelectorAll('.gloss-row').forEach((r) => {
      const inputs = r.querySelectorAll('input');
      const source = (inputs[0]?.value || '').trim();
      const target = (inputs[1]?.value || '').trim();
      if (!source || !target) return;
      const key = source.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      payload.push({ source, target });
    });
    saveBtn.disabled = true;
    saveBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ الحفظ…');
    try {
      const res = await api('/library/' + encodeURIComponent(d.id) + '/glossary', { method: 'PUT', body: { entries: payload } });
      toast(`حُفظ القاموس (${res.entries.length} مصطلحًا). يُطبّق على الترجمات الجديدة وعند إعادة رسم الصفحات.`, 'success');
      closeModal();
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'حفظ القاموس');
    }
  });
  const modal = el('div', { class: 'modal modal-wide', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'glossary-title' },
    modalHeader('قاموس الأسماء والمصطلحات', `«${displayTitle(d)}» — الأسماء التي تستبدل ترجمة محرك الترجمة الحرفية بنسخة عربية موحّدة.`),
    el('div', { class: 'gloss-toolbar' }, searchInput, addBtn),
    rows,
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'التعديلات تُطبَّق على الترجمات الجديدة، ولإعادة تطبيقها على الصفحات المترجمة استخدم «إعادة رسم المترجم».'),
      saveBtn)
  );
  modal.querySelector('.modal-head').replaceWith(
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'glossary-title' }, 'قاموس الأسماء والمصطلحات'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, `«${displayTitle(d)}» — الأسماء التي تستبدل ترجمة محرك الترجمة الحرفية بنسخة عربية موحّدة.`)
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق', onclick: closeModal }, icon('x'))
    )
  );
  mountModal(modal);
}

async function removeFromDetail(d) {
  const ok = window.confirm(`إزالة «${displayTitle(d)}» من المكتبة؟\nستُحذف الفصول المحمّلة والترجمات المخزنة لها.`);
  if (!ok) return;
  try {
    await api('/library/' + encodeURIComponent(d.id), { method: 'DELETE' });
    state.library.items = null;
    toast('أُزيلت من المكتبة.', 'success');
    location.hash = '#/';
  } catch (e) {
    toast(e.message, 'error');
  }
}

/* --------------------------------------------------------------------------
   Reader
   -------------------------------------------------------------------------- */

function openReader(chapterId) {
  const hash = `#/read/${chapterId}`;
  if (location.hash === hash) {
    state.route = parseRoute();
    render();
  } else {
    location.hash = hash;
  }
}

async function renderReaderView() {
  const chapterId = state.route.chapterId;
  document.title = 'حِبْر — القارئ';
  const root = el('div', { class: 'reader-root reader' });
  document.body.append(root);
  document.body.style.overflow = 'hidden';
  root.append(el('div', { class: 'loading-block', style: { margin: 'auto', color: 'rgba(244,237,224,.75)' } }, el('div', { class: 'spinner light' }), 'جارٍ فتح الفصل…'));

  let ch;
  let offlineOnly = false;
  try {
    ch = await api('/chapters/' + chapterId);
  } catch (e) {
    // Server unreachable (or PIN not entered yet): try the on-device copy.
    let snapshot = null;
    try {
      snapshot = await offlineDb.getChapter(chapterId);
    } catch {
      snapshot = null;
    }
    if (snapshot && snapshot.chapter) {
      ch = { ...snapshot.chapter };
      offlineOnly = true;
    } else {
      if (state.route.name !== 'read' || state.route.chapterId !== chapterId) { root.remove(); return; }
      root.replaceChildren(el('div', { class: 'loading-block', style: { margin: 'auto' } },
        el('div', { class: 'error-box' }, icon('alert'), el('div', {}, `تعذّر فتح الفصل: ${e.message}`)),
        el('a', { class: 'btn btn-dark', href: '#/' }, icon('arrow-right'), 'العودة إلى المكتبة')));
      return;
    }
  }
  if (state.route.name !== 'read' || state.route.chapterId !== chapterId) { root.remove(); return; }

  // Saved pages on this device load instantly and keep working without internet.
  let offline = null;
  try {
    offline = await loadOfflineUrls(chapterId);
  } catch {
    offline = null;
  }
  if (state.route.name !== 'read' || state.route.chapterId !== chapterId) {
    if (offline && offline.urls) offline.urls.forEach((u) => { try { URL.revokeObjectURL(u); } catch { /* */ } });
    root.remove();
    return;
  }
  if (offline && offline.meta) {
    if (!Number(ch.pages_count) && offline.meta.pages_count) ch.pages_count = offline.meta.pages_count;
    if (!ch.manga && offline.meta.chapter && offline.meta.chapter.manga) ch.manga = offline.meta.chapter.manga;
  }

  const pages = Number(ch.pages_count) || 0;
  if (pages <= 0) {
    root.replaceChildren(el('div', { class: 'loading-block', style: { margin: 'auto' } },
      el('div', { class: 'error-box warn' }, icon('alert'), el('div', {}, 'لم تُعرف صفحات هذا الفصل. جرّب مزامنة المانغا من صفحتها ثم أعد المحاولة.')),
      el('a', { class: 'btn btn-dark', href: ch.manga ? `#/manga/${encodeURIComponent(ch.manga.id)}` : '#/' }, icon('arrow-right'), 'العودة')));
    return;
  }

  if (offline) ch.offlineLocal = true;
  const reader = {
    offlineOnly,
    ch,
    root,
    pages,
    index: 0,
    mode: localStorage.getItem('hibr.mode') === 'webtoon' ? 'webtoon' : 'paged',
    zoom: localStorage.getItem('hibr.zoom') === 'width' ? 'width' : 'page',
    fit: ['width', 'page', 'original'].includes(storageGet('hibr.fit'))
      ? storageGet('hibr.fit')
      : (localStorage.getItem('hibr.zoom') === 'width' ? 'width' : 'page'),
    brightness: Math.max(40, Math.min(130, Number(storageGet('hibr.brightness', '100')) || 100)),
    night: storageGet('hibr.night') === '1',
    pageSize: ['small', 'medium', 'large', 'full'].includes(storageGet('hibr.pageSize'))
      ? storageGet('hibr.pageSize') : 'medium',
    settingsOpen: false,
    spread: localStorage.getItem('hibr.spread') === '1',
    dir: localStorage.getItem('hibr.dir') === 'ltr' ? 'ltr' : 'rtl',
    showOriginal: false,
    dom: {},
    pollTimer: null,
    saveTimer: null,
    scrollRaf: 0,
    observer: null,
    prefetched: new Set(),
    bannerRefs: null,
    onKey: null,
    onScroll: null,
    onVisibility: null,
  };
  reader.index = (!ch.read && ch.last_page > 0 && ch.last_page < pages) ? Math.floor(ch.last_page) : 0;
  state.reader = reader;
  attachReaderOffline(reader, offline);
  openReaderDom(reader);
  if (offlineOnly) {
    toast('أنت غير متصل بالخادم — تُعرض النسخة المحفوظة على جهازك.', 'info');
  }
}

function pageUrl(reader, index, bust = '') {
  const ch = reader.ch;
  const showingOriginal = !ch.is_translated || (reader.showOriginal && ch.language !== 'ar');
  const version = showingOriginal ? 'orig' : 'ar';
  const local = reader.offline && reader.offline.versions && reader.offline.versions[version];
  if (local && local[index]) return local[index];
  const params = new URLSearchParams({ v: version });
  if (showingOriginal && ch.is_translated) params.set('src', 'orig');
  if (bust) params.set('r', bust);
  return withPin(`${API}/chapters/${ch.id}/pages/${index}?${params.toString()}`);
}

function openReaderDom(reader) {
  const { ch, root, pages } = reader;
  const manga = ch.manga || { id: '', title: '' };
  document.title = `الفصل ${ch.number} — ${displayTitle(manga)} — حِبْر`;

  // ---- top bar ----
  const translateBtn = el('button', {
    class: 'reader-btn cta wide',
    type: 'button',
    title: 'ترجمة هذا الفصل إلى العربية',
    onclick: () => requestReaderTranslation(reader),
  }, icon('translate'), el('span', {}, ch.status === 'failed' ? 'إعادة الترجمة' : 'ترجمة الفصل'));

  const modePagesBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'وضع الصفحات', onclick: () => setReaderMode(reader, 'paged') }, icon('pages'), el('span', {}, 'صفحات'));
  const modeScrollBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'وضع التمرير المستمر', onclick: () => setReaderMode(reader, 'webtoon') }, icon('scroll'), el('span', {}, 'تمرير'));
  const zoomBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ملء العرض', onclick: () => toggleReaderZoom(reader) }, icon('zoom'), el('span', {}, 'عرض كامل'));
  const origBtn = el('button', { class: 'reader-btn wide hidden', type: 'button', title: 'عرض الصفحات الأصلية دون ترجمة', onclick: () => toggleReaderSource(reader) }, icon('translate'), el('span', {}, 'الأصل'));
  const spreadBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'عرض صفحتين متجاورتين (وضع الصفحات)', onclick: () => toggleReaderSpread(reader) }, icon('spread'), el('span', {}, 'مزدوج'));
  const dirBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'اتجاه تقليب الصفحات', onclick: () => toggleReaderDir(reader) }, icon('arrow-lr'), el('span', {}, 'يمين ← يسار'));
  const downloadBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'حفظ صفحات الفصل على الجهاز للقراءة دون اتصال', onclick: () => downloadChapterOffline(reader) }, icon('download'), el('span', {}, 'حفظ'));
  const editorBtn = el('button', { class: 'reader-btn wide hidden', type: 'button', title: 'تعديل نصوص الفقاعات في هذه الصفحة وإعادة رسمها', onclick: () => openBubbleEditor(reader) }, icon('edit'), el('span', {}, 'تعديل النص'));
  const settingsBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'إعدادات القراءة: الملاءمة والسطوع والاتجاه', 'aria-label': 'إعدادات القراءة', 'aria-expanded': 'false', onclick: () => toggleReaderSettings(reader) }, icon('settings'), el('span', {}, 'إعدادات'));
  const chapterCommentsBtn = el('button', { class: 'reader-btn wide', type: 'button',
    title: 'تعليقات هذا الفصل', 'aria-label': 'تعليقات هذا الفصل',
    onclick: () => openChapterComments(reader) }, icon('comment'), el('span', {}, 'تعليقات الفصل'));

  const top = el('div', { class: 'reader-top' },
    el('a', { class: 'reader-btn', href: manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/', 'aria-label': 'العودة إلى صفحة المانغا', title: 'العودة' }, icon('arrow-right')),
    el('div', { class: 'reader-title' },
      el('strong', {}, `الفصل ${ch.number}${ch.title ? ` — ${ch.title}` : ''}`),
      el('span', {}, `${displayTitle(manga)}${manga.position ? ` · الفصل ${manga.position} من ${manga.chapters_total}` : ''}`)
    ),
    el('div', { class: 'reader-tools' }, modePagesBtn, modeScrollBtn, zoomBtn, spreadBtn, dirBtn, origBtn, downloadBtn, editorBtn, chapterCommentsBtn, settingsBtn, translateBtn)
  );

  // ---- main stage ----
  const stage = el('div', { class: 'reader-stage', id: 'reader-stage' });
  const banner = el('div', { class: 'reader-banner hidden' });
  const offlineBanner = el('div', {
    class: 'reader-banner reader-offline-banner hidden', role: 'status',
  }, icon('alert'), el('span', {}, 'أنت دون اتصال — تقرأ نسخة محفوظة'));
  const main = el('div', { class: 'reader-main' }, stage, offlineBanner, banner);

  // ---- bottom bar ----
  const prevPageBtn = el('button', { class: 'reader-btn', type: 'button', title: 'الصفحة السابقة', 'aria-label': 'الصفحة السابقة', onclick: () => readerStep(reader, -1) }, icon('chevron-right'));
  const nextPageBtn = el('button', { class: 'reader-btn', type: 'button', title: 'الصفحة التالية', 'aria-label': 'الصفحة التالية', onclick: () => readerStep(reader, 1) }, icon('chevron-left'));
  const counter = el('span', { class: 'page-counter' });
  const range = el('input', {
    type: 'range', min: '0', max: String(pages - 1), step: '1', value: String(reader.index),
    'aria-label': 'التنقل بين الصفحات',
    oninput: (e) => {
      const target = Number(e.target.value);
      if (reader.mode === 'paged') goPage(reader, target);
      else {
        reader.index = target;
        updateReaderBar(reader);
        scrollWebtoonToPage(reader, target);
        queueProgressSave(reader);
      }
    },
  });

  const chapterNav = el('div', { class: 'reader-chapter-nav' },
    ch.prev_id ? el('a', { class: 'reader-btn wide', href: `#/read/${ch.prev_id}`, title: 'الفصل السابق', 'aria-label': 'الفصل السابق' }, icon('chevron-right'), el('span', {}, 'الفصل السابق')) : null);
  const endActions = el('div', { class: 'reader-end-actions' },
    el('button', { class: 'reader-btn wide', type: 'button', title: 'العودة إلى قائمة الفصول', onclick: () => { location.hash = manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/'; } }, icon('book'), el('span', {}, 'الفصول')),
    ch.next_id ? el('a', { class: 'reader-btn cta wide', href: `#/read/${ch.next_id}`, title: 'الفصل التالي', 'aria-label': 'الفصل التالي' }, el('span', {}, 'الفصل التالي'), icon('chevron-left')) : null
  );
  const bar = el('div', { class: 'reader-bar' },
    chapterNav,
    el('div', { class: 'reader-pager' }, prevPageBtn, counter, range, nextPageBtn),
    endActions
  );

  const progressFill = el('i', { style: { width: '0%' } });
  const progress = el('div', { class: 'reader-progress reader-progress-top', role: 'progressbar',
    'aria-label': 'تقدم قراءة الفصل', 'aria-valuemin': '0', 'aria-valuemax': '100',
    'aria-valuenow': '0' }, progressFill);
  const settingsPanel = buildReaderSettingsPanel(reader);
  root.replaceChildren(top, progress, main, bar, settingsPanel);
  Object.assign(reader.dom, { stage, banner, offlineBanner, img: null, img2: null, veil: null, spreadWrap: null, prevZone: null, nextZone: null, counter, range, prevPageBtn, nextPageBtn, translateBtn, modePagesBtn, modeScrollBtn, zoomBtn, origBtn, spreadBtn, dirBtn, downloadBtn, editorBtn, settingsBtn, settingsPanel, progress, progressFill, webtoonPages: [] });
  recordLocalHistory(reader);

  // ---- keyboard (direction-aware: RTL = left arrow advances, LTR = right arrow advances) ----
  const fwdKey = () => (reader.dir === 'ltr' ? 'ArrowRight' : 'ArrowLeft');
  const backKey = () => (reader.dir === 'ltr' ? 'ArrowLeft' : 'ArrowRight');
  reader.onKey = (e) => {
    if (state.reader !== reader) return;
    if (e.key === 'Escape' && reader.settingsOpen) {
      e.preventDefault();
      toggleReaderSettings(reader, false);
      return;
    }
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key === fwdKey()) {
      e.preventDefault();
      readerStep(reader, 1);
    } else if (e.key === backKey()) {
      e.preventDefault();
      readerStep(reader, -1);
    } else if (e.key === ' ' || e.key === 'PageDown') {
      if (reader.mode === 'paged') {
        e.preventDefault();
        readerStep(reader, 1);
      }
    } else if (e.key === 'PageUp') {
      if (reader.mode === 'paged') {
        e.preventDefault();
        readerStep(reader, -1);
      }
    } else if (e.key === 'Home' && reader.mode === 'paged') {
      e.preventDefault();
      goPage(reader, 0);
    } else if (e.key === 'End' && reader.mode === 'paged') {
      e.preventDefault();
      goPage(reader, pages - 1);
    }
  };
  window.addEventListener('keydown', reader.onKey);

  // ---- flush progress when tab hidden ----
  reader.onVisibility = () => {
    if (document.visibilityState === 'hidden' && state.reader === reader) flushReaderProgress(reader);
  };
  document.addEventListener('visibilitychange', reader.onVisibility);

  applyReaderMode(reader);
  renderReaderControls(reader);
  renderBanner(reader);
  updateReaderOfflineNotice(reader);
  scheduleReaderPoll(reader);
  queueProgressSave(reader);
}

function renderReaderControls(reader) {
  const { dom, mode, zoom } = reader;
  dom.modePagesBtn.classList.toggle('active', mode === 'paged');
  dom.modeScrollBtn.classList.toggle('active', mode === 'webtoon');
  dom.zoomBtn.classList.toggle('active', readerFit(reader) === 'width');
  dom.zoomBtn.classList.toggle('hidden', false);
  const canTranslate = !reader.ch.is_translated && reader.ch.status !== 'queued' && reader.ch.status !== 'translating';
  dom.translateBtn.classList.toggle('hidden', !canTranslate);
  dom.translateBtn.title = reader.ch.status === 'failed' ? 'إعادة محاولة الترجمة' : 'ترجمة هذا الفصل إلى العربية';
  const canToggleSource = Boolean(reader.ch.is_translated) && reader.ch.language !== 'ar';
  dom.origBtn.classList.toggle('hidden', !canToggleSource);
  dom.origBtn.classList.toggle('active', canToggleSource && reader.showOriginal);
  dom.origBtn.querySelector('span').textContent = reader.showOriginal ? 'العربية' : 'الأصل';
  dom.origBtn.title = reader.showOriginal ? 'العودة إلى الترجمة العربية' : 'عرض الصفحات الأصلية دون ترجمة';

  const paged = mode === 'paged';
  const isLtr = reader.dir === 'ltr';
  dom.spreadBtn.classList.toggle('hidden', !paged);
  dom.spreadBtn.classList.toggle('active', paged && reader.spread);
  dom.dirBtn.classList.toggle('hidden', !paged);
  dom.dirBtn.querySelector('span').textContent = isLtr ? 'يسار ← يمين' : 'يمين ← يسار';
  dom.dirBtn.title = isLtr ? 'الاتجاه الحالي: من اليسار إلى اليمين — اضغط للتبديل' : 'الاتجاه الحالي: من اليمين إلى اليسار — اضغط للتبديل';
  // Bottom pager arrows should match the reading direction.
  const setChevron = (btn, name) => {
    const use = btn && btn.querySelector('use');
    if (use) use.setAttribute('href', `#i-${name}`);
  };
  setChevron(dom.prevPageBtn, isLtr ? 'chevron-left' : 'chevron-right');
  setChevron(dom.nextPageBtn, isLtr ? 'chevron-right' : 'chevron-left');

  const savedOffline = Boolean(reader.ch.downloaded || reader.ch.offlineLocal);
  dom.downloadBtn.classList.toggle('active', savedOffline);
  const dlLabel = dom.downloadBtn.querySelector('span');
  if (dlLabel && !reader.savingOffline) dlLabel.textContent = savedOffline ? 'محفوظ' : 'حفظ';
  dom.downloadBtn.title = savedOffline
    ? 'هذا الفصل محفوظ للقراءة دون اتصال — اضغط لتحديث النسخة المحفوظة'
    : 'حفظ صفحات الفصل على هذا الجهاز للقراءة دون اتصال';

  const canEdit = Boolean(reader.ch.is_translated) && reader.ch.language !== 'ar' && paged;
  dom.editorBtn.classList.toggle('hidden', !canEdit);
}

function reloadReaderPage(reader, bust = String(Date.now())) {
  reader.prefetched = new Set();
  reader.retriedFor = null;
  if (reader.mode === 'paged') {
    loadPagedImage(reader, bust);
  } else {
    applyReaderMode(reader);
    renderReaderControls(reader);
  }
}

function toggleReaderSpread(reader) {
  if (reader.mode !== 'paged') return;
  reader.spread = !reader.spread;
  try { localStorage.setItem('hibr.spread', reader.spread ? '1' : '0'); } catch { /* */ }
  if (reader.spread) {
    // Snap the current page into a valid spread pair.
    const pair = readerSpreadPair(reader);
    if (reader.index !== pair[0]) reader.index = pair[0];
  }
  applyReaderMode(reader);
  renderReaderControls(reader);
  updateReaderBar(reader);
  queueProgressSave(reader);
}

function toggleReaderDir(reader) {
  reader.dir = reader.dir === 'ltr' ? 'rtl' : 'ltr';
  try { localStorage.setItem('hibr.dir', reader.dir); } catch { /* */ }
  if (reader.mode === 'paged') applyReaderMode(reader);
  renderReaderControls(reader);
}

async function downloadChapterOffline(reader) {
  const btn = reader.dom.downloadBtn;
  if (!btn || btn.disabled || reader.savingOffline) return;
  reader.savingOffline = true;
  btn.disabled = true;
  const label = btn.querySelector('span');
  const setLabel = (t) => { if (label) label.textContent = t; };
  setLabel('جارٍ الحفظ…');
  const ch = reader.ch;
  const pages = Number(reader.pages) || 0;
  const showingOriginal = !ch.is_translated || (reader.showOriginal && ch.language !== 'ar');
  const version = showingOriginal ? 'orig' : 'ar';
  try {
    if (pages <= 0) throw new Error('عدد صفحات الفصل غير معروف بعد.');
    // 1) Ask the server to cache the original pages too (so the chapter is
    //    available from the server as well); failures here don't block the local copy.
    try {
      await api(`/chapters/${ch.id}/download`, { method: 'POST' });
    } catch {
      /* local saving below still works */
    }
    // 2) Save every page of the shown version into the on-device store.
    const pin = getPin();
    let bytes = 0;
    for (let i = 0; i < pages; i++) {
      if (state.reader !== reader) return;
      setLabel(`حفظ ${i + 1}/${pages}`);
      const params = new URLSearchParams({ v: version });
      if (showingOriginal && ch.is_translated) params.set('src', 'orig');
      const resp = await fetch(`${API}/chapters/${ch.id}/pages/${i}?${params.toString()}`, {
        headers: pin ? { 'X-Hibr-Pin': pin } : {},
      });
      if (!resp.ok) throw new Error(`تعذّر حفظ الصفحة ${i + 1} (${resp.status})`);
      const blob = await resp.blob();
      if (!blob || blob.size < 100) throw new Error(`الصفحة ${i + 1} فارغة`);
      bytes += blob.size;
      await offlineDb.putPage(ch.id, version, i, blob);
    }
    let prev = null;
    try { prev = await offlineDb.getChapter(ch.id); } catch { prev = null; }
    const versions = Array.from(new Set([...((prev && prev.versions) || []), version]));
    const versionsBytes = { ...((prev && prev.versionsBytes) || {}) };
    versionsBytes[version] = bytes;
    const totalBytes = Object.values(versionsBytes).reduce((a, b) => a + (Number(b) || 0), 0);
    const meta = {
      id: Number(ch.id),
      chapter_id: Number(ch.id),
      manga_id: ch.manga ? ch.manga.id : null,
      manga_title: ch.manga ? displayTitle(ch.manga) : '',
      number: ch.number,
      title: ch.title || '',
      language: ch.language || '',
      is_translated: Boolean(ch.is_translated),
      pages_count: pages,
      versions,
      versionsBytes,
      bytes: totalBytes,
      saved_at: new Date().toISOString(),
      chapter: {
        id: ch.id,
        number: ch.number,
        title: ch.title || '',
        language: ch.language || '',
        is_translated: Boolean(ch.is_translated),
        pages_count: pages,
        status: 'ready',
        read: Boolean(ch.read),
        last_page: Number(ch.last_page) || 0,
        manga: ch.manga || null,
        prev_id: ch.prev_id != null ? ch.prev_id : null,
        next_id: ch.next_id != null ? ch.next_id : null,
        position: ch.position != null ? ch.position : null,
        chapters_total: ch.chapters_total != null ? ch.chapters_total : null,
      },
    };
    await offlineDb.putChapter(meta);
    const offline = await loadOfflineUrls(ch.id);
    attachReaderOffline(reader, offline);
    reader.ch = { ...reader.ch, offlineLocal: true };
    toast(`حُفظت ${pages} صفحة على هذا الجهاز — يمكن قراءتها دون اتصال بالإنترنت.`, 'success');
  } catch (e) {
    toast(e.message || 'تعذّر حفظ الفصل على الجهاز. تأكد من توفّر مساحة كافية.', 'error');
  }
  reader.savingOffline = false;
  btn.disabled = false;
  if (state.reader === reader) {
    renderReaderControls(reader);
    if (reader.ch.offlineLocal) {
      if (reader.mode === 'paged') loadPagedImage(reader, '');
      else { applyReaderMode(reader); renderReaderControls(reader); }
    }
  }
}

function toggleReaderSource(reader) {
  if (!reader.ch.is_translated || reader.ch.language === 'ar') return;
  reader.showOriginal = !reader.showOriginal;
  reader.prefetched = new Set();
  reader.retriedFor = null;
  renderReaderControls(reader);
  if (reader.mode === 'paged') {
    loadPagedImage(reader, String(Date.now()));
  } else {
    applyReaderMode(reader);
    renderReaderControls(reader);
  }
}

function setReaderMode(reader, mode) {
  if (reader.mode === mode) return;
  reader.mode = mode;
  localStorage.setItem('hibr.mode', mode);
  applyReaderMode(reader);
  renderReaderControls(reader);
}

function toggleReaderZoom(reader) {
  setReaderFit(reader, readerFit(reader) === 'width' ? 'page' : 'width');
  if (reader.mode === 'paged') reader.dom.stage.scrollTop = 0;
}

function applyReaderMode(reader) {
  if (reader.observer) {
    reader.observer.disconnect();
    reader.observer = null;
  }
  if (reader.onScroll) {
    reader.dom.stage.removeEventListener('scroll', reader.onScroll);
    reader.onScroll = null;
  }
  if (reader.mode === 'paged') buildPagedStage(reader);
  else buildWebtoonStage(reader);
  applyReaderFit(reader);
  updateReaderBar(reader);
}

/* ---- paged mode ---- */

function readerSpreadPair(reader) {
  const index = reader.index;
  if (!reader.spread || reader.mode !== 'paged' || index <= 0) return [index, null];
  // Page 0 (cover) always stands alone; afterwards pages are paired (1,2), (3,4), ...
  const first = index % 2 === 1 ? index : index - 1;
  const second = first + 1 < reader.pages ? first + 1 : null;
  return [first, second];
}

function buildPagedStage(reader) {
  const stage = reader.dom.stage;
  const isLtr = reader.dir === 'ltr';
  stage.className = 'reader-stage' + (reader.zoom === 'width' ? ' zoom-width' : '') + (isLtr ? ' ltr' : '') + (reader.spread ? ' spread' : '');
  stage.scrollTop = 0;

  const img = el('img', { class: 'page-img', alt: '', draggable: false, loading: 'eager', fetchpriority: 'high', decoding: 'async' });
  const img2 = el('img', { class: 'page-img second', alt: '', draggable: false, loading: 'lazy', decoding: 'async' });
  const wrap = el('div', { class: 'spread-wrap' }, img, img2);
  const veil = el('div', { class: 'reader-veil' });
  const prevZone = el('button', { class: 'reader-zone prev', type: 'button', 'aria-label': 'الصفحة السابقة', onclick: (e) => { e.stopPropagation(); if (reader.index > 0) readerStep(reader, -1); } }, el('span', {}, icon(isLtr ? 'chevron-left' : 'chevron-right')));
  const nextZone = el('button', { class: 'reader-zone next', type: 'button', 'aria-label': 'الصفحة التالية', onclick: (e) => { e.stopPropagation(); readerStep(reader, 1); } }, el('span', {}, icon(isLtr ? 'chevron-right' : 'chevron-left')));

  stage.replaceChildren(prevZone, wrap, veil, nextZone);
  Object.assign(reader.dom, { img, img2, wrap, veil, prevZone, nextZone });
  loadPagedImage(reader);
}

function loadPagedImage(reader, bust = '') {
  const { img, img2, veil, wrap } = reader.dom;
  if (!img) return;
  const index = reader.index;
  const pair = readerSpreadPair(reader);
  const second = pair[1];
  if (wrap) {
    wrap.classList.toggle('double', second != null);
    wrap.style.direction = reader.dir === 'ltr' ? 'ltr' : 'rtl';
  }
  veil.replaceChildren(el('div', { class: 'spinner light' }), el('span', {}, second != null ? 'جارٍ تحميل الصفحتين…' : 'جارٍ تحميل الصفحة…'));
  veil.classList.remove('hidden');
  veil.style.background = '';
  img.alt = `صفحة ${index + 1} من ${reader.pages}`;
  img.onload = () => {
    if (state.reader !== reader || reader.index !== index) return;
    veil.classList.add('hidden');
  };
  img.onerror = () => {
    if (state.reader !== reader || reader.index !== index) return;
    if (reader.retriedFor !== index) {
      // The chapter may not be downloaded yet on the server: try once more.
      reader.retriedFor = index;
      setTimeout(() => {
        if (state.reader === reader && reader.index === index) loadPagedImage(reader, String(Date.now()));
      }, 700);
      return;
    }
    veil.classList.remove('hidden');
    veil.style.background = 'rgba(14,13,12,.92)';
    veil.replaceChildren(
      el('div', { class: 'error-box', style: { maxWidth: '420px' } }, icon('alert'), el('div', {}, 'تعذّر تحميل هذه الصفحة. قد يكون الفصل غير متاح حاليًا أو أن الاتصال متقطع.')),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { reader.retriedFor = null; loadPagedImage(reader, String(Date.now())); } }, icon('sync'), 'إعادة المحاولة')
    );
  };
  img.src = pageUrl(reader, index, bust);

  if (img2) {
    if (second != null) {
      img2.classList.remove('hidden');
      img2.alt = `صفحة ${second + 1} من ${reader.pages}`;
      let retried = false;
      img2.onload = () => { img2.classList.remove('hidden'); };
      img2.onerror = () => {
        if (state.reader !== reader || reader.index !== index || readerSpreadPair(reader)[1] !== second) return;
        if (!retried) {
          retried = true;
          setTimeout(() => {
            if (state.reader === reader && reader.index === index) {
              img2.src = pageUrl(reader, second, String(Date.now()));
            }
          }, 800);
          return;
        }
        img2.classList.add('hidden');
      };
      img2.src = pageUrl(reader, second, bust);
    } else {
      img2.classList.add('hidden');
      img2.removeAttribute('src');
      img2.onload = null;
      img2.onerror = null;
    }
  }
  if (reader.zoom === 'width') reader.dom.stage.scrollTop = 0;

  // Prefetch next pages (2 ahead; none on Save-Data / 2G so the current
  // page never competes with speculative downloads on slow links).
  const conn = navigator.connection || {};
  const prefetchAhead = (conn.saveData || /2g/.test(conn.effectiveType || '')) ? 0 : 2;
  const step = second != null ? 2 : 1;
  for (let k = 1; k <= prefetchAhead; k++) {
    const next = index + k * step;
    if (next >= reader.pages) break;
    const key = `${reader.ch.is_translated ? 'ar' : 'orig'}:${next}`;
    if (reader.prefetched.has(key)) continue;
    reader.prefetched.add(key);
    const pre = new Image();
    pre.decoding = 'async';
    pre.src = pageUrl(reader, next);
  }
}

/* ---- webtoon mode ---- */

function buildWebtoonStage(reader) {
  const stage = reader.dom.stage;
  stage.className = 'reader-stage webtoon';
  stage.replaceChildren();
  reader.dom.img = null;
  reader.dom.img2 = null;
  reader.dom.wrap = null;
  reader.dom.veil = null;
  reader.dom.prevZone = null;
  reader.dom.nextZone = null;

  const pagesEls = [];
  for (let i = 0; i < reader.pages; i++) {
    const isFirst = i === reader.index;
    const img = el('img', {
      alt: `صفحة ${i + 1}`, draggable: false,
      loading: isFirst ? 'eager' : 'lazy',
      fetchpriority: isFirst ? 'high' : 'low',
      decoding: 'async',
    });
    const page = el('div', { class: 'webtoon-page', dataset: { index: String(i) }, style: { aspectRatio: '19 / 30' } },
      el('div', { class: 'page-loader' }, el('div', { class: 'spinner' })),
      img
    );
    img.addEventListener('load', () => {
      page.classList.add('loaded');
      page.style.aspectRatio = 'auto';
    });
    img.addEventListener('error', () => {
      page.classList.remove('loaded');
      page.style.aspectRatio = 'auto';
      const loader = page.querySelector('.page-loader');
      if (loader) {
        loader.replaceChildren(
          el('span', {}, `تعذّر تحميل الصفحة ${i + 1}`),
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { img.dataset.loading = ''; img.src = pageUrl(reader, i, String(Date.now())); } }, 'إعادة المحاولة')
        );
        loader.style.flexDirection = 'column';
        loader.style.gap = '10px';
      }
    });
    stage.append(page);
    pagesEls.push(page);
  }
  reader.dom.webtoonPages = pagesEls;

  reader.observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) loadWebtoonPage(reader, entry.target);
    }
  }, { root: stage, rootMargin: '1400px 0px 1400px 0px', threshold: 0 });
  pagesEls.forEach((p) => reader.observer.observe(p));

  reader.onScroll = () => {
    if (reader.scrollRaf) return;
    reader.scrollRaf = requestAnimationFrame(() => {
      reader.scrollRaf = 0;
      if (state.reader !== reader) return;
      detectWebtoonIndex(reader);
    });
  };
  stage.addEventListener('scroll', reader.onScroll, { passive: true });

  // Jump to the saved page after layout settles.
  requestAnimationFrame(() => {
    if (state.reader !== reader) return;
    scrollWebtoonToPage(reader, reader.index, true);
  });
}

function loadWebtoonPage(reader, pageEl) {
  const img = pageEl.querySelector('img');
  if (!img || img.dataset.loading === '1' || pageEl.classList.contains('loaded')) return;
  const index = Number(pageEl.dataset.index);
  img.dataset.loading = '1';
  img.src = pageUrl(reader, index);
  img.addEventListener('load', () => { img.dataset.loading = '0'; }, { once: true });
  img.addEventListener('error', () => { img.dataset.loading = ''; }, { once: true });
}

function scrollWebtoonToPage(reader, index, instant = false) {
  const stage = reader.dom.stage;
  const pageEl = reader.dom.webtoonPages[index];
  if (!stage || !pageEl) return;
  stage.scrollTo({ top: pageEl.offsetTop - 10, behavior: instant ? 'auto' : 'smooth' });
}

function detectWebtoonIndex(reader) {
  const stage = reader.dom.stage;
  const pagesEls = reader.dom.webtoonPages;
  if (!stage || !pagesEls.length) return;
  const line = stage.scrollTop + stage.clientHeight * 0.42;
  let current = reader.index;
  for (const pageEl of pagesEls) {
    const top = pageEl.offsetTop;
    const bottom = top + pageEl.offsetHeight;
    if (line >= top && line < bottom) {
      current = Number(pageEl.dataset.index);
      break;
    }
    if (top > line) break;
    current = Number(pageEl.dataset.index);
  }
  // Near the very bottom -> last page
  if (stage.scrollTop + stage.clientHeight >= stage.scrollHeight - 6) current = reader.pages - 1;
  if (current !== reader.index) {
    reader.index = current;
    updateReaderBar(reader);
    queueProgressSave(reader);
  }
}

/* ---- shared reader controls ---- */

function goPage(reader, target) {
  let clamped = Math.max(0, Math.min(reader.pages - 1, target));
  if (reader.mode === 'paged' && reader.spread) {
    if (clamped > 0 && clamped % 2 === 0) clamped -= 1; // snap to the spread starting on an odd page
    if (clamped === readerSpreadPair(reader)[0]) return;
  } else if (clamped === reader.index) {
    return;
  }
  reader.index = clamped;
  updateReaderBar(reader);
  if (reader.mode === 'paged') loadPagedImage(reader);
  else scrollWebtoonToPage(reader, clamped);
  queueProgressSave(reader);
}

function readerStep(reader, delta) {
  const pair = reader.mode === 'paged' ? readerSpreadPair(reader) : [reader.index, null];
  const lastShown = pair[1] != null ? pair[1] : pair[0];
  if (delta > 0 && lastShown >= reader.pages - 1) {
    if (reader.ch.next_id) {
      toast('انتهى الفصل — ننتقل إلى الفصل التالي.', 'info');
      location.hash = `#/read/${reader.ch.next_id}`;
    }
    return;
  }
  if (delta < 0 && pair[0] <= 0) {
    if (reader.ch.prev_id) location.hash = `#/read/${reader.ch.prev_id}`;
    return;
  }
  if (reader.mode === 'paged' && reader.spread) {
    const start = readerSpreadPair(reader)[0];
    goPage(reader, start + delta * 2);
  } else {
    goPage(reader, reader.index + delta);
  }
}

function updateReaderBar(reader) {
  const { counter, range, prevPageBtn, nextPageBtn } = reader.dom;
  if (!counter) return;
  const pair = reader.mode === 'paged' ? readerSpreadPair(reader) : [reader.index, null];
  const lastShown = pair[1] != null ? pair[1] : pair[0];
  const labelFirst = pair[1] != null ? pair[0] + 1 : reader.index + 1;
  counter.replaceChildren(
    el('span', {}, String(labelFirst)),
    el('small', {}, pair[1] != null ? `–${pair[1] + 1} / ${reader.pages}` : ` / ${reader.pages}`)
  );
  if (range) range.value = String(reader.index);
  if (prevPageBtn) prevPageBtn.disabled = pair[0] <= 0 && !reader.ch.prev_id;
  if (nextPageBtn) nextPageBtn.disabled = lastShown >= reader.pages - 1 && !reader.ch.next_id;
  if (reader.dom.progressFill) {
    const pct = reader.pages > 1
      ? Math.round(100 * lastShown / (reader.pages - 1)) : 100;
    reader.dom.progressFill.style.width = `${pct}%`;
    if (reader.dom.progress) reader.dom.progress.setAttribute('aria-valuenow', String(pct));
  }
}

/** Clear offline notice: shown when the chapter came from the on-device
 *  copy (offlineOnly) or the browser reports no connection. Pages may be
 *  served from the explicit IndexedDB save or the SW page cache. */
function updateReaderOfflineNotice(reader) {
  const node = reader && reader.dom && reader.dom.offlineBanner;
  if (!node) return;
  const offline = Boolean(reader.offlineOnly) || !navigator.onLine;
  node.classList.toggle('hidden', !offline);
}

function renderBanner(reader) {
  const banner = reader.dom.banner;
  const ch = reader.ch;
  banner.replaceChildren();
  banner.classList.remove('failed', 'hidden');
  reader.bannerRefs = null;

  if (ch.status === 'queued' || ch.status === 'translating') {
    const pct = ch.job ? Math.max(0, Math.min(100, Number(ch.job.progress) || 0)) : 0;
    const isQueued = ch.status === 'queued' || !ch.job || ch.job.status === 'queued';
    const label = el('span', {}, isQueued ? 'في قائمة انتظار الترجمة…' : `جارٍ ترجمة الفصل… ${pct}%`);
    const fill = el('i', { style: { width: pct + '%' } });
    banner.append(el('span', { class: 'spinner light', style: { width: '16px', height: '16px', borderWidth: '2px' } }), label, el('div', { class: 'progress' }, fill), el('small', { style: { opacity: '.68' } }, 'تُعرض النسخة الأصلية مؤقتًا'));
    reader.bannerRefs = { label, fill, isQueued };
  } else if (ch.status === 'paused') {
    banner.append(
      icon('pause'),
      el('span', {}, 'ترجمة هذا الفصل موقوفة مؤقتًا.'),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => requestReaderAction(reader, 'resume', 'استُئنفت الترجمة.') }, icon('play'), 'استئناف'),
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => requestReaderAction(reader, 'cancel', 'أُلغيت الترجمة.') }, 'إلغاء')
    );
  } else if (ch.status === 'failed') {
    banner.classList.add('failed');
    banner.append(
      icon('alert'),
      el('span', {}, `فشلت ترجمة الفصل${ch.error ? `: ${ch.error}` : ''}`),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => requestReaderTranslation(reader) }, icon('sync'), 'إعادة المحاولة')
    );
    const failedPages = Array.isArray(ch.failed_pages) ? ch.failed_pages : [];
    if (failedPages.length) {
      banner.append(el('div', { class: 'failed-pages' },
        el('span', {}, 'صفحات فشلت:'),
        failedPages.map((p) => el('button', {
          class: 'failed-page-btn',
          type: 'button',
          title: p.error || 'إعادة محاولة هذه الصفحة',
          onclick: () => retryReaderPage(reader, p.index),
        }, `صفحة ${p.index + 1}`))
      ));
    }
  } else {
    banner.classList.add('hidden');
  }
}

async function requestReaderAction(reader, action, okMsg) {
  try {
    await api(`/chapters/${reader.ch.id}/${action}`, { method: 'POST' });
    if (okMsg) toast(okMsg, 'success');
    const fresh = await api('/chapters/' + reader.ch.id);
    if (state.reader !== reader) return;
    applyFreshChapter(reader, fresh);
    scheduleReaderPoll(reader);
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function retryReaderPage(reader, index) {
  try {
    await api(`/chapters/${reader.ch.id}/pages/${index}/retry`, { method: 'POST' });
    toast(`أُعيدت محاولة الصفحة ${index + 1} — ستُترجم الصفحات الناقصة فقط.`, 'info');
    const fresh = await api('/chapters/' + reader.ch.id);
    if (state.reader !== reader) return;
    applyFreshChapter(reader, fresh);
    scheduleReaderPoll(reader);
  } catch (e) {
    toast(e.message, 'error');
  }
}

function updateBannerProgress(reader) {
  const ch = reader.ch;
  if (reader.bannerRefs && (ch.status === 'queued' || ch.status === 'translating')) {
    const pct = ch.job ? Math.max(0, Math.min(100, Number(ch.job.progress) || 0)) : 0;
    const queuedNow = ch.status === 'queued' || !ch.job || ch.job.status === 'queued';
    if (reader.bannerRefs.isQueued !== queuedNow) {
      renderBanner(reader);
      return;
    }
    reader.bannerRefs.fill.style.width = pct + '%';
    if (!queuedNow) reader.bannerRefs.label.textContent = `جارٍ ترجمة الفصل… ${pct}%`;
  } else {
    renderBanner(reader);
  }
}

async function requestReaderTranslation(reader) {
  try {
    const fresh = await api(`/chapters/${reader.ch.id}/translate`, { method: 'POST' });
    if (state.reader !== reader) return;
    applyFreshChapter(reader, fresh);
    scheduleReaderPoll(reader);
    toast('بدأت الترجمة في الخلفية — يمكنك متابعة القراءة الآن.', 'info');
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function openBubbleEditor(reader) {
  const ch = reader.ch;
  if (!ch.is_translated || ch.language === 'ar') return;
  const index = reader.index;
  const manga = ch.manga || {};
  const modal = el('div', { class: 'modal modal-wide editor-modal', role: 'dialog', 'aria-modal': 'true' });
  mountModal(modal);
  modal.append(
    modalHeader('تعديل نصوص الفقاعات', `الصفحة ${index + 1} — الفصل ${ch.number}${manga.title ? ` — ${displayTitle(manga)}` : ''}`),
    el('div', { class: 'editor-loading' }, el('div', { class: 'spinner' }), el('span', {}, 'جارٍ تحليل الصفحة وتحميل النصوص…'))
  );

  let data;
  try {
    data = await api(`/chapters/${ch.id}/pages/${index}/layout`);
  } catch (e) {
    closeModal();
    toast(e.message, 'error');
    return;
  }
  const layout = data.layout || {};
  const blocks = Array.isArray(layout.blocks) ? layout.blocks : [];

  const preview = el('img', {
    class: 'editor-preview',
    src: pageUrl(reader, index, String(Date.now())),
    alt: `معاينة الصفحة ${index + 1}`,
    loading: 'lazy',
    decoding: 'async',
  });
  const list = el('div', { class: 'editor-list' });
  const skipText = (b) => {
    if (b.overflow || b.skipped === 'fit') {
      return ['لم يُرسم', 'لم يتسع النص داخل الفقاعة دون تصغيره كثيرًا، لذا تُركت الفقاعة الأصلية كما هي دون رسم'];
    }
    if (b.rendered === false && b.skipped === 'merged') {
      return ['مدمج', 'نص هذه الفقاعة مدمج مع نص فقاعة مجاورة في نفس الفقاعة'];
    }
    if (b.rendered === false && b.skipped && b.skipped !== 'hidden' && b.skipped !== 'empty') {
      const why = {
        credit: 'سطر حقوق أو إهداء من فريق الترجمة، يُترك كما هو في الأصل',
        art: 'نص فني أو شعار أو مؤثر صوتي جزء من الرسم، يُترك كما هو',
        background: 'النص فوق رسم مزدحم لا يمكن مسحه دون إتلاف الصورة، تُرك كما هو',
        junk: 'شظية نص قصيرة مبتورة من OCR لا تُعد جملة حوار، تُركت كما هي',
        error: 'تعذّر رسم هذا النص، تُرك الأصل كما هو',
      }[b.skipped] || 'لم يُرسم هذا النص، تُرك الأصل كما هو';
      return ['أُبقي الأصل', why];
    }
    return null;
  };
  const rows = blocks.map((b) => {
    if (!b || !b.text) return null;
    const skip = skipText(b);
    const area = el('textarea', {
      class: 'editor-text', rows: '2', dir: 'rtl', value: b.translated || '',
      'aria-label': `نص الفقاعة ${(list.childElementCount || 0) + 1}`,
    });
    const hide = el('input', { type: 'checkbox', checked: Boolean(b.hidden) });
    const kind = b.sfx ? 'مؤثر صوتي' : 'حوار';
    const box = el('div', { class: 'editor-block' + (b.hidden ? ' is-hidden' : '') },
      el('div', { class: 'editor-block-head' },
        el('span', { class: 'editor-block-no' }, `#${list.childElementCount + 1}`),
        el('span', { class: 'editor-orig', dir: 'ltr', title: 'النص الأصلي من الصورة' }, b.text || ''),
        el('span', { class: 'chip chip-soft' }, kind),
        skip ? el('span', { class: 'editor-overflow', title: skip[1] }, skip[0]) : null,
        el('label', { class: 'editor-hide-check', title: 'إخفاء النص من الصفحة (تُترك الفقاعة الأصلية)' }, hide, el('span', {}, 'إخفاء'))
      ),
      area
    );
    hide.addEventListener('change', () => box.classList.toggle('is-hidden', hide.checked));
    list.append(box);
    return { area, hide };
  });

  if (!blocks.some((b) => b && b.text)) {
    list.append(el('div', { class: 'empty', style: { padding: '26px 16px' } },
      el('p', {}, 'لم نعثر على نصوص قابلة للتعديل في هذه الصفحة.')));
  }

  const saveBtn = el('button', { class: 'btn btn-primary', type: 'button' }, icon('check'), 'حفظ وإعادة رسم الصفحة');
  saveBtn.addEventListener('click', async () => {
    const patches = blocks.map((b, i) => {
      const row = rows[i];
      if (!row) return null;
      return { translated: row.area.value.trim(), hidden: row.hide.checked };
    });
    saveBtn.disabled = true;
    saveBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ إعادة الرسم…');
    try {
      await api(`/chapters/${ch.id}/pages/${index}/layout`, { method: 'PUT', body: { blocks: patches } });
      closeModal();
      toast('حُفظ تعديل الصفحة وأُعيد رسمها.', 'success');
      reloadReaderPage(reader, String(Date.now()));
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'حفظ وإعادة رسم الصفحة');
    }
  });

  const body = el('div', { class: 'editor-body' }, el('div', { class: 'editor-side' }, preview), list);
  const footer = el('div', { class: 'modal-foot' },
    el('span', { class: 'modal-note' }, 'عدّل الترجمة أو أخفِ النص داخل الفقاعة. لا تُعاد ترجمة الصفحة عند الحفظ — يُعاد رسمها فقط بالنصوص المعدّلة.'),
    saveBtn
  );
  modal.replaceChildren(
    modalHeader('تعديل نصوص الفقاعات', `الصفحة ${index + 1} — الفصل ${ch.number}${manga.title ? ` — ${displayTitle(manga)}` : ''}`),
    body,
    footer
  );
}

function scheduleReaderPoll(reader) {
  clearTimeout(reader.pollTimer);
  const ch = reader.ch;
  if (ch.status !== 'queued' && ch.status !== 'translating') return;
  reader.pollTimer = setTimeout(async () => {
    if (state.reader !== reader) return;
    try {
      const fresh = await api('/chapters/' + reader.ch.id);
      if (state.reader !== reader) return;
      applyFreshChapter(reader, fresh);
    } catch {
      /* network hiccup: retry */
    }
    if (state.reader === reader) scheduleReaderPoll(reader);
  }, 2500);
}

function applyFreshChapter(reader, fresh) {
  const wasTranslated = Boolean(reader.ch.is_translated);
  const merged = { ...reader.ch, ...fresh };
  if (fresh.manga == null) merged.manga = reader.ch.manga;
  reader.ch = merged;
  reader.pages = Number(fresh.pages_count) || reader.pages;

  renderReaderControls(reader);
  if (!wasTranslated && merged.is_translated) {
    reader.bannerRefs = null;
    renderBanner(reader);
    toast('اكتملت الترجمة العربية للفصل.', 'success');
    reader.prefetched = new Set();
    reader.retriedFor = null;
    if (reader.showOriginal) return; // keep viewing the original pages by choice
    if (reader.mode === 'paged') loadPagedImage(reader, String(Date.now()));
    else {
      applyReaderMode(reader); // rebuild webtoon pages with translated images
      renderReaderControls(reader);
    }
  } else {
    updateBannerProgress(reader);
    if (merged.status === 'failed' && fresh.status === 'failed') renderBanner(reader);
  }
}

/* ---- progress saving ---- */

function pendingProgressBody(reader) {
  const atEnd = reader.index >= reader.pages - 1;
  const body = { last_page: reader.index };
  if (atEnd) body.read = true;
  return body;
}

function queueProgressSave(reader) {
  clearTimeout(reader.saveTimer);
  reader.saveTimer = setTimeout(() => {
    reader.saveTimer = null;
    if (state.reader === reader) saveReaderProgress(reader);
  }, 650);
}

async function saveReaderProgress(reader) {
  if (!state.user) return; // guests read freely; progress needs an account
  const body = pendingProgressBody(reader);
  try {
    await api(`/chapters/${reader.ch.id}/progress`, { method: 'POST', body });
    if (body.read) reader.ch.read = true;
  } catch {
    /* non-fatal */
  }
}

function flushReaderProgress(reader) {
  if (!state.user) return;
  clearTimeout(reader.saveTimer);
  reader.saveTimer = null;
  const body = pendingProgressBody(reader);
  try {
    fetch(`${API}/chapters/${reader.ch.id}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + getToken() },
      body: JSON.stringify(body),
      keepalive: true,
    }).catch(() => {});
  } catch {
    /* ignore */
  }
}

function teardownReader() {
  const reader = state.reader;
  if (!reader) return;
  clearTimeout(reader.pollTimer);
  clearTimeout(reader.saveTimer);
  if (reader.scrollRaf) cancelAnimationFrame(reader.scrollRaf);
  if (reader.observer) reader.observer.disconnect();
  if (reader.onKey) window.removeEventListener('keydown', reader.onKey);
  if (reader.onVisibility) document.removeEventListener('visibilitychange', reader.onVisibility);
  // Persist the last page synchronously-ish.
  if (!reader.offlineOnly) flushReaderProgress(reader);
  if (reader.offlineUrls && reader.offlineUrls.length) {
    for (const u of reader.offlineUrls) {
      try { URL.revokeObjectURL(u); } catch { /* */ }
    }
    reader.offlineUrls = [];
  }
  reader.root.remove();
  document.querySelectorAll('.reader-root').forEach((n) => n.remove());
  document.body.style.overflow = '';
  state.reader = null;
}

/* --------------------------------------------------------------------------
   Settings modal
   -------------------------------------------------------------------------- */

function closeModal() {
  const root = document.getElementById('modal-root');
  if (root) root.replaceChildren();
  if (state.modalKeyHandler) {
    window.removeEventListener('keydown', state.modalKeyHandler);
    state.modalKeyHandler = null;
  }
}

async function openSettings() {
  if (!state.user || !state.user.is_admin) { toast('هذه الإعدادات لمدير الموقع فقط.', 'info'); return; }
  let s = state.settings;
  if (!s) {
    try {
      s = await api('/settings');
      state.settings = s;
    } catch (e) {
      toast(e.message, 'error');
      return;
    }
  }
  renderSettingsModal(s);
}

function settingRow(label, help, ...controls) {
  return el('div', { class: 'setting-row' },
    el('div', {},
      el('div', { class: 'setting-label' }, label),
      help ? el('div', { class: 'setting-help' }, help) : null
    ),
    el('div', { class: 'setting-controls' }, ...controls)
  );
}

function settingsSection(title, ...children) {
  return el('section', { class: 'settings-section' }, el('h3', { class: 'settings-section-title' }, title), ...children);
}

function renderSettingsModal(s) {
  const root = document.getElementById('modal-root');
  const auto = el('input', { type: 'checkbox', checked: Boolean(s.auto_translate_new) });
  const provider = el('select', {}, [
    ['google', 'Google — سريع (مع بدائل تلقائية)'],
    ['mymemory', 'MyMemory — بديل مجاني'],
    ['local', 'محلي (Argos) — بدون إنترنت، أبطأ'],
    ['llm', 'ذكاء اصطناعي (OpenAI / Ollama / Gemini) — أفضل جودة'],
  ].map(([val, label]) => el('option', { value: val, selected: s.translation_provider === val }, label)));
  const poll = el('input', { type: 'number', min: '2', max: '720', step: '1', value: String(Math.round(Number(s.poll_minutes) || 20)), style: { width: '110px' }, 'aria-label': 'فاصل الفحص بالدقائق' });

  // ---- LLM provider fields ----
  const llmBase = el('input', { type: 'url', class: 'field-input', dir: 'ltr', placeholder: 'http://localhost:11434/v1', value: s.llm_base_url || '', 'aria-label': 'عنوان خدمة الذكاء الاصطناعي' });
  const llmModel = el('input', { type: 'text', class: 'field-input', dir: 'ltr', placeholder: 'qwen2.5:7b أو gemini-2.5-flash', value: s.llm_model || '', 'aria-label': 'اسم النموذج' });
  const llmKey = el('input', {
    type: 'password', class: 'field-input', dir: 'ltr', autocomplete: 'off',
    placeholder: s.llm_api_key_set ? 'مفتاح محفوظ — اتركه فارغًا للإبقاء عليه' : 'مفتاح API (غير مطلوب مع Ollama المحلي)',
    'aria-label': 'مفتاح API',
  });
  // ---- LLM presets + connection test ----
  const LLM_PRESETS = {
    gemini: { label: 'Google Gemini (مجاني بحدود)', base: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash', keyHint: 'مفتاح مجاني من Google AI Studio (aistudio.google.com)' },
    groq: { label: 'Groq (سريع جدًا، مجاني بحدود)', base: 'https://api.groq.com/openai/v1', model: 'llama-3.3-70b-versatile', keyHint: 'مفتاح مجاني من console.groq.com' },
    openrouter: { label: 'OpenRouter (نماذج متعددة)', base: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini', keyHint: 'مفتاح من openrouter.ai/keys' },
    deepseek: { label: 'DeepSeek', base: 'https://api.deepseek.com/v1', model: 'deepseek-chat', keyHint: 'مفتاح من platform.deepseek.com' },
    openai: { label: 'OpenAI', base: 'https://api.openai.com/v1', model: 'gpt-4o-mini', keyHint: 'مفتاح من platform.openai.com' },
    ollama: { label: 'Ollama (محلي على جهازك — بدون مفتاح)', base: 'http://localhost:11434/v1', model: 'qwen2.5:7b', keyHint: 'لا يحتاج مفتاحًا' },
    custom: { label: 'مخصص…', base: '', model: '', keyHint: '' },
  };
  const detectLlmPreset = () => {
    const base = String(s.llm_base_url || '').replace(/\/+$/, '').toLowerCase();
    if (!base) return 'ollama';
    for (const [k, p] of Object.entries(LLM_PRESETS)) {
      if (p.base && p.base.replace(/\/+$/, '').toLowerCase() === base) return k;
    }
    return 'custom';
  };
  const presetSelect = el('select', { 'aria-label': 'مزوّد الذكاء الاصطناعي الجاهز' },
    Object.entries(LLM_PRESETS).map(([k, p]) => el('option', { value: k, selected: detectLlmPreset() === k }, p.label)));
  presetSelect.addEventListener('change', () => {
    const p = LLM_PRESETS[presetSelect.value];
    if (p && p.base) {
      llmBase.value = p.base;
      llmModel.value = p.model;
    }
    if (p && p.keyHint) llmKey.placeholder = p.keyHint;
    if (presetSelect.value === 'ollama') llmKey.value = '';
  });
  const testBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button', title: 'إرسال جملة قصيرة للتأكد من أن المزوّد يستجيب' }, icon('sparkle'), 'اختبار المزوّد');
  const testOut = el('span', { class: 'setting-help', dir: 'auto' });
  testBtn.addEventListener('click', async () => {
    if (!llmBase.value.trim() || !llmModel.value.trim()) {
      toast('أدخل عنوان الخدمة واسم النموذج أولًا.', 'error');
      return;
    }
    testBtn.disabled = true;
    testBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ الاختبار…');
    testOut.textContent = '';
    try {
      const body = { base_url: llmBase.value.trim(), model: llmModel.value.trim() };
      if (llmKey.value.trim()) body.api_key = llmKey.value.trim();
      const res = await api('/llm/test', { method: 'POST', body });
      testOut.textContent = `نجح الاتصال ✓ الترجمة التجريبية: «${res.sample || ''}»`;
      toast('مزوّد الذكاء الاصطناعي يعمل بنجاح.', 'success');
    } catch (e) {
      testOut.textContent = e.message;
      toast(e.message, 'error');
    }
    testBtn.disabled = false;
    testBtn.replaceChildren(icon('sparkle'), 'اختبار المزوّد');
  });

  const llmBox = el('div', { class: 'llm-box' + (s.translation_provider === 'llm' ? '' : ' hidden') },
    el('div', { class: 'llm-help' }, 'اختر مزوّدًا جاهزًا (Gemini أو Groq مجانيان بحدود بعدد الطلبات، أو Ollama المحلي بلا إنترنت ومفتاح). يمكنك أيضًا كتابة أي خدمة متوافقة مع OpenAI. عند فشل المزوّد نعود تلقائيًا إلى Google ثم البدائل.'),
    el('div', { class: 'llm-grid' },
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'مزوّد جاهز'), presetSelect),
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'عنوان الخدمة (Base URL)'), llmBase),
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'النموذج (Model)'), llmModel),
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'مفتاح API'), llmKey)
    ),
    el('div', { class: 'inline-row wrap', style: { marginTop: '10px' } }, testBtn, testOut)
  );
  provider.addEventListener('change', () => llmBox.classList.toggle('hidden', provider.value !== 'llm'));

  // ---- typography ----
  const fonts = (Array.isArray(s.fonts) ? s.fonts : []).filter((f) => f && f.available);
  const fontSelect = el('select', {}, fonts.map((f) => el('option', { value: f.key, selected: s.arabic_font === f.key }, f.label)));
  const scaleOut = el('span', { class: 'range-out', dir: 'ltr' }, `${Math.round((Number(s.text_scale) || 1) * 100)}%`);
  const scale = el('input', {
    type: 'range', min: '0.75', max: '1.3', step: '0.05', value: String(Number(s.text_scale) || 1),
    'aria-label': 'حجم النص',
    oninput: () => { scaleOut.textContent = `${Math.round(Number(scale.value) * 100)}%`; },
  });
  const minFont = el('input', { type: 'number', min: '6', max: '24', step: '1', value: String(Number(s.min_font_size) || 10), style: { width: '84px' }, 'aria-label': 'أصغر حجم خط' });

  // ---- notifications ----
  const notifBox = el('div', { class: 'inline-row' });
  const renderNotif = () => {
    notifBox.replaceChildren();
    if (!('Notification' in window)) {
      notifBox.append(el('span', { class: 'chip chip-soft' }, 'غير مدعوم في هذا المتصفح'));
      return;
    }
    const perm = Notification.permission;
    if (perm === 'granted') {
      notifBox.append(
        el('span', { class: 'chip chip-ready' }, icon('check'), 'الإشعارات مفعّلة'),
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => notifyUser('حِبْر', 'ستصلك إشعارات الفصول الجديدة واكتمال الترجمة هنا.') }, icon('bell'), 'تجربة')
      );
    } else if (perm === 'denied') {
      notifBox.append(el('span', { class: 'chip chip-failed' }, 'محجوبة من إعدادات المتصفح'));
    } else {
      notifBox.append(el('button', {
        class: 'btn btn-primary btn-sm', type: 'button',
        onclick: async () => {
          try {
            await Notification.requestPermission();
            renderNotif();
            if (Notification.permission === 'granted') notifyUser('حِبْر', 'ستصلك إشعارات الفصول الجديدة واكتمال الترجمة هنا.');
          } catch { /* */ }
        },
      }, icon('bell'), 'تفعيل الإشعارات'));
    }
  };
  renderNotif();

  // ---- auto-start (Windows) ----
  const autoStartBox = el('div', { class: 'inline-row' }, el('span', { class: 'spinner', style: { width: '16px', height: '16px', borderWidth: '2px' } }));
  (async () => {
    try {
      const info = await api('/autostart');
      autoStartBox.replaceChildren();
      if (!info.supported) {
        autoStartBox.append(el('span', { class: 'chip chip-soft' }, 'متاح على ويندوز فقط'));
        return;
      }
      const cb = el('input', { type: 'checkbox', checked: Boolean(info.enabled) });
      cb.addEventListener('change', async () => {
        cb.disabled = true;
        try {
          const res = await api('/autostart', { method: 'POST', body: { enabled: cb.checked } });
          cb.checked = Boolean(res.enabled);
          toast(res.enabled ? 'سيعمل حِبْر تلقائيًا عند تسجيل الدخول إلى ويندوز.' : 'أُلغي تشغيل حِبْر التلقائي عند بدء التشغيل.', 'success');
        } catch (e) {
          cb.checked = !cb.checked;
          toast(e.message, 'error');
        }
        cb.disabled = false;
      });
      autoStartBox.append(el('label', { class: 'switch' }, cb, el('span', { class: 'switch-track' })), el('span', { class: 'setting-help' }, 'تشغيل الخادم في الخلفية عند تسجيل الدخول'));
    } catch {
      autoStartBox.replaceChildren(el('span', { class: 'chip chip-soft' }, 'تعذّر قراءة الحالة'));
    }
  })();

  // ---- storage ----
  const storageBox = el('div', { class: 'storage-box' }, el('span', { class: 'setting-help' }, 'جارٍ حساب المساحة…'));
  const keepSelect = el('select', { 'aria-label': 'عدد الفصول الحديثة التي تُبقي صفحاتها الأصلية' }, [
    ['5', 'إبقاء الأصلية لآخر 5 فصول مقروءة'],
    ['10', 'إبقاء الأصلية لآخر 10 فصول'],
    ['0', 'حذف كل الصفحات الأصلية المترجمة'],
  ].map(([val, label]) => el('option', { value: val }, label)));
  const loadStorage = async () => {
    try {
      const st = await api('/storage');
      storageBox.replaceChildren(
        el('div', { class: 'storage-row' }, el('span', {}, 'كل البيانات'), el('strong', { dir: 'ltr' }, fmtBytes(st.data_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'الفصول المخزنة'), el('strong', { dir: 'ltr' }, fmtBytes(st.chapters_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'منها الصفحات الأصلية'), el('strong', { dir: 'ltr' }, fmtBytes(st.originals_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'الأغلفة'), el('strong', { dir: 'ltr' }, fmtBytes(st.covers_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'قاعدة البيانات'), el('strong', { dir: 'ltr' }, fmtBytes(st.db_bytes))),
        el('div', { class: 'storage-path', dir: 'ltr' }, st.data_dir || '')
      );
    } catch (e) {
      storageBox.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  loadStorage();
  const cleanupBtn = el('button', {
    class: 'btn btn-ghost btn-sm', type: 'button',
    title: 'حذف الصفحات الأصلية المخزنة للفصول المترجمة القديمة (تبقى الصفحات العربية)',
    onclick: async () => {
      if (!window.confirm('سيتم حذف الصفحات الأصلية المخزنة للفصول المترجمة القديمة. الصفحات العربية تبقى سليمة، وتُعاد الصفحات الأصلية تلقائيًا عند طلبها.')) return;
      cleanupBtn.disabled = true;
      try {
        const res = await api('/storage/cleanup', { method: 'POST', body: { keep_recent: Number(keepSelect.value) || 0 } });
        toast(`حُرّرت ${fmtBytes(res.freed_bytes)} من ${res.chapters_cleaned} فصلًا.`, 'success');
        await loadStorage();
      } catch (e) {
        toast(e.message, 'error');
      }
      cleanupBtn.disabled = false;
    },
  }, icon('trash'), 'تنظيف الصفحات الأصلية القديمة');

  // ---- backup / restore ----
  const restoreInput = el('input', { type: 'file', accept: '.zip,application/zip', class: 'hidden' });
  const restoreBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => restoreInput.click() }, icon('sync'), 'استعادة نسخة احتياطية');
  restoreInput.addEventListener('change', async () => {
    const file = restoreInput.files && restoreInput.files[0];
    restoreInput.value = '';
    if (!file) return;
    if (!window.confirm(`استعادة «${file.name}»؟\nسيُستبدل المكتبة وقاعدة البيانات الحالية بمحتوى النسخة الاحتياطية.`)) return;
    restoreBtn.disabled = true;
    restoreBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ الاستعادة…');
    try {
      const buf = await file.arrayBuffer();
      const restoreHeaders = { 'Content-Type': 'application/zip' };
      if (getPin()) restoreHeaders['X-Hibr-Pin'] = getPin();
      const resp = await fetch(API + '/backup/restore', { method: 'POST', headers: restoreHeaders, body: buf });
      let payload = null;
      try { payload = await resp.json(); } catch { /* */ }
      if (!resp.ok) throw new Error((payload && payload.detail) || `فشلت الاستعادة (${resp.status})`);
      toast('استُعيدت النسخة الاحتياطية بنجاح — سنعيد تحميل التطبيق.', 'success');
      setTimeout(() => { try { location.reload(); } catch { /* */ } }, 700);
    } catch (e) {
      toast(e.message, 'error');
      restoreBtn.disabled = false;
      restoreBtn.replaceChildren(icon('sync'), 'استعادة نسخة احتياطية');
    }
  });
  const backupBox = el('div', { class: 'inline-row wrap' },
    s.storage_backend === 'postgres'
      ? el('span', { class: 'setting-help' }, 'الخادم يستخدم PostgreSQL — النسخ الاحتياطي والاستعادة المحليان معطّلان هنا؛ استخدم نسخ قاعدة البيانات من لوحة مزوّد الاستضافة.')
      : null,
    el('a', { class: 'btn btn-ghost btn-sm', href: withPin(API + '/backup'), download: '', title: 'تنزيل ملف ZIP يحتوي قاعدة البيانات والأغلفة' }, icon('download'), 'تنزيل نسخة احتياطية'),
    restoreBtn,
    restoreInput
  );

  // ---- on-device offline chapters ----
  const offlineBox = el('div', { class: 'activity-list offline-list' }, el('span', { class: 'setting-help' }, 'جارٍ القراءة…'));
  const loadOfflineList = async () => {
    let items;
    try {
      items = await offlineDb.listChapters();
    } catch {
      offlineBox.replaceChildren(el('span', { class: 'setting-help' }, 'التخزين المحلي لهذا الجهاز غير متاح هنا.'));
      return;
    }
    items = (items || []).slice().sort((a, b) => String(b.saved_at || '').localeCompare(String(a.saved_at || '')));
    if (!items.length) {
      offlineBox.replaceChildren(el('span', { class: 'setting-help' }, 'لا توجد فصول محفوظة على هذا الجهاز بعد. افتح أي فصل واضغط زر «حفظ» في القارئ لتنزيله.'));
      return;
    }
    offlineBox.replaceChildren();
    for (const it of items) {
      const del = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button', title: 'حذف النسخة المحفوظة من الجهاز', 'aria-label': `حذف الفصل ${it.number} من الجهاز` }, icon('trash'));
      del.addEventListener('click', async () => {
        del.disabled = true;
        try {
          await offlineDb.deleteChapter(it.id);
          if (state.reader && state.reader.ch && Number(state.reader.ch.id) === Number(it.id)) {
            state.reader.ch.offlineLocal = false;
            attachReaderOffline(state.reader, null);
          }
          toast('حُذف الفصل المحفوظ من هذا الجهاز.', 'success');
        } catch (e) {
          toast('تعذّر الحذف: ' + (e.message || ''), 'error');
        }
        loadOfflineList();
      });
      offlineBox.append(el('div', { class: 'activity-item' },
        el('span', { class: 'chip chip-ready' }, icon('download')),
        el('div', { class: 'activity-info' },
          el('div', { class: 'activity-title' }, `${it.manga_title || 'مانغا'} — الفصل ${it.number}${it.title ? `: ${it.title}` : ''}`),
          el('div', { class: 'activity-msg' }, `${it.pages_count || 0} صفحة · ${fmtBytes(it.bytes || 0)}${it.saved_at ? ` · حُفظ ${fmtDate(it.saved_at)}` : ''}`)
        ),
        el('a', { class: 'btn btn-ghost btn-sm', href: `#/read/${it.id}`, onclick: closeModal, title: 'فتح الفصل' }, icon('book')),
        del
      ));
    }
  };
  loadOfflineList();

  // ---- server & privacy ----
  const serverInfo = el('div', { class: 'storage-box' },
    el('div', { class: 'storage-row' }, el('span', {}, 'قاعدة البيانات'), el('strong', {}, s.storage_backend === 'postgres' ? 'PostgreSQL (دائمة)' : 'SQLite (محلية)')),
    el('div', { class: 'storage-row' }, el('span', {}, 'حفظ الأغلفة والصفحات داخل قاعدة البيانات'), el('strong', {}, s.blob_persistence ? 'مفعّل' : 'غير مفعّل')),
    el('div', { class: 'storage-row' }, el('span', {}, 'المزامنة المجدولة على الخادم'), el('strong', {}, s.cron_configured ? 'مفعّلة' : 'غير مفعّلة')),
    el('div', { class: 'storage-row' }, el('span', {}, 'رمز حماية الوصول (PIN)'), el('strong', {}, s.pin_required ? 'مفعّل — مطلوب عند الدخول' : 'غير مفعّل'))
  );
  const linksRow = el('div', { class: 'inline-row wrap', style: { marginTop: '10px' } },
    el('a', { class: 'btn btn-ghost btn-sm', href: (window.HIBR_API_BASE || '') + '/privacy', target: '_blank', rel: 'noopener' }, icon('external'), 'سياسة الخصوصية'),
    el('a', { class: 'btn btn-ghost btn-sm', href: 'https://github.com/djarou650-pixel/hibr', target: '_blank', rel: 'noopener' }, icon('external'), 'الكود المصدري على GitHub')
  );

  // ---- activity ----
  const activityBox = el('div', { class: 'activity-list' }, el('span', { class: 'setting-help' }, 'جارٍ التحميل…'));
  (async () => {
    try {
      const d = await api('/activity');
      const items = d.items || [];
      if (!items.length) {
        activityBox.replaceChildren(el('span', { class: 'setting-help' }, 'لا يوجد نشاط ترجمة بعد.'));
        return;
      }
      activityBox.replaceChildren();
      const statusClass = { done: 'chip-ready', failed: 'chip-failed', running: 'chip-progress', queued: 'chip-progress', paused: 'chip-soft', cancelled: 'chip-soft' };
      for (const it of items) {
        const label = JOB_STATUS_LABEL[it.status] || it.status;
        activityBox.append(el('div', { class: 'activity-item' },
          el('span', { class: 'chip ' + (statusClass[it.status] || 'chip-soft') }, label),
          el('div', { class: 'activity-info' },
            el('div', { class: 'activity-title' }, `${it.manga_title || 'مانغا'} — الفصل ${it.number ?? '؟'}`),
            el('div', { class: 'activity-msg' + (it.error ? ' is-error' : '') }, it.error || it.message || ''),
          ),
          el('span', { class: 'activity-time', dir: 'ltr' }, fmtDate(it.finished_at || it.created_at))
        ));
      }
    } catch (e) {
      activityBox.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  })();

  const saveBtn = el('button', { class: 'btn btn-primary', type: 'button' }, icon('check'), 'حفظ الإعدادات');

  const modal = el('div', { class: 'modal modal-wide', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'settings-title' },
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'settings-title' }, 'الإعدادات'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, 'تحكّم في متابعة الفصول وترجمتها وشكل النصوص ونسخ الاحتياط.')
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق', onclick: closeModal }, icon('x'))
    ),
    settingsSection('المتابعة والترجمة',
      settingRow('ترجمة الفصول الجديدة تلقائيًا', 'يسري هذا الخيار على المانغا التي تضيفها لاحقًا. لكل مانغا مفتاحها الخاص في صفحتها.',
        el('label', { class: 'switch' }, auto, el('span', { class: 'switch-track' }))),
      settingRow('فاصل فحص الفصول الجديدة', 'كم دقيقة ننتظر بين كل فحص وآخر لاكتشاف الفصول الجديدة (الحد الأدنى دقيقتان).',
        el('div', { class: 'field' }, poll)),
      settingRow('مزوّد الترجمة', 'إن فشل المزوّد الأساسي ننتقل تلقائيًا إلى البديل. تُرسل نصوص الحوار فقط إلى خدمة الترجمة.',
        el('div', { class: 'field' }, provider)),
      llmBox
    ),
    settingsSection('شكل النصوص العربية في الصفحات',
      settingRow('خط الترجمة', 'يُطبَّق على الفصول المترجمة لاحقًا، ويمكن إعادة رسم الفصول القديمة من زر «إعادة رسم المترجم» في صفحة المانغا.',
        el('div', { class: 'field' }, fontSelect)),
      settingRow('حجم النص', 'تكبير أو تصغير النص داخل الفقاعات نسبةً إلى حجم النص الأصلي.',
        el('div', { class: 'inline-row' }, scale, scaleOut)),
      settingRow('أصغر حجم خط مسموح', 'إن لم يتّسع النص داخل الفقاعة دون النزول عن هذا الحجم تُترك الفقاعة الأصلية كما هي بدل طمس الرسم.',
        el('div', { class: 'field' }, minFont)),
      settingRow('الكتابة فوق الرسم', 'تُمسح الحروف الأصلية من الفقاعات والمساحات السادة وتُكتب العربية مكانها مباشرة بلا مربعات. الشعارات والعناوين الفنية وحقوق فرق الترجمة تُترك كما هي، ولا تُرسم فوق رسم مزدحم.',
        el('div', { class: 'field' }, el('span', { class: 'chip chip-soft' }, 'مسح النص الأصلي ثم كتابة العربية')))
    ),
    settingsSection('الإشعارات والتشغيل',
      settingRow('إشعارات الجهاز', 'نُنبّهك عند نزول فصول جديدة أو اكتمال ترجمة أو فشلها. في تطبيق أندرويد تصل كإشعارات النظام، وفي المتصفح تظهر أثناء فتح التطبيق. جرّب الإشعارات من جرس الإشعارات أعلى الصفحة.', notifBox),
      settingRow('التشغيل التلقائي مع ويندوز', 'يشغّل حِبْر في الخلفية فور تسجيل الدخول دون فتح نافذة.', autoStartBox)
    ),
    settingsSection('القراءة دون اتصال على هذا الجهاز',
      settingRow('الفصول المحفوظة محليًا', 'تُحفظ صفحات الفصل داخل جهازك (IndexedDB) وتُستخدم تلقائيًا في القارئ حتى لو انقطع الاتصال بالخادم أو بالإنترنت.', el('span', { class: 'chip chip-soft' }, 'حفظ محلي')),
      offlineBox
    ),
    settingsSection('المساحة والتخزين',
      settingRow('المساحة المستخدمة', 'الصفحات العربية والأصلية تُحفظ داخل مجلد data. حذف الصفحات الأصلية القديمة لا يؤثر على القراءة بالعربية.',
        el('div', { class: 'inline-row wrap' }, keepSelect, cleanupBtn)),
      storageBox
    ),
    settingsSection('النسخ الاحتياطي والاستعادة',
      settingRow('نسخة كاملة من المكتبة', 'ملف ZIP واحد يحتوي قاعدة البيانات (المكتبة، التقدّم، القاموس، الإعدادات) وكل الأغلفة. صفحات الفصول لا تُضمَّن.',
        backupBox)
    ),
    settingsSection('سجل النشاط', activityBox),
    settingsSection('الخادم والخصوصية',
      settingRow('معلومات الخادم', 'عند تشغيل حِبْر على استضافة مثل Render نحتاج قاعدة PostgreSQL دائمة (HIBR_DATABASE_URL) ومزامنة مجدولة (HIBR_CRON_TOKEN) كي لا تضيع المكتبة عند إعادة التشغيل.', serverInfo),
      linksRow
    ),
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'بيانات المكتبة على الخادم الذي تستخدمه: محليًا داخل مجلد data، وعند الاستضافة في قاعدة البيانات التي تضبطها. راجع سياسة الخصوصية للمزيد.'),
      saveBtn
    )
  );

  saveBtn.addEventListener('click', async () => {
    const minutes = Number(poll.value);
    if (!Number.isFinite(minutes) || minutes < 2) {
      toast('فاصل الفحص يجب أن يكون دقيقتين على الأقل.', 'error');
      poll.focus();
      return;
    }
    if (provider.value === 'llm' && (!llmBase.value.trim() || !llmModel.value.trim())) {
      toast('لتشغيل مزوّد الذكاء الاصطناعي أدخل عنوان الخدمة واسم النموذج.', 'error');
      (llmBase.value.trim() ? llmModel : llmBase).focus();
      return;
    }
    saveBtn.disabled = true;
    saveBtn.replaceChildren(icon('sync', 'spin'), 'جارٍ الحفظ…');
    try {
      const payload = {
        auto_translate_new: auto.checked,
        translation_provider: provider.value,
        poll_minutes: Math.min(720, minutes),
        arabic_font: fontSelect.value,
        text_scale: Number(scale.value),
        min_font_size: Number(minFont.value),
        llm_base_url: llmBase.value.trim() || 'http://localhost:11434/v1',
        llm_model: llmModel.value.trim(),
      };
      if (llmKey.value.trim()) payload.llm_api_key = llmKey.value.trim();
      const updated = await api('/settings', { method: 'PUT', body: payload });
      state.settings = updated;
      toast('حُفظت الإعدادات.', 'success');
      closeModal();
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'حفظ الإعدادات');
    }
  });

  mountModal(modal);
  setTimeout(() => { try { modal.querySelector('.modal-close').focus(); } catch { /* */ } }, 30);
}

/* --------------------------------------------------------------------------
   Hero carousel (featured / most popular)
   -------------------------------------------------------------------------- */

function stopHeroCarousel() {
  if (state.carouselTimer) {
    clearInterval(state.carouselTimer);
    state.carouselTimer = null;
  }
}

function buildHeroCarousel(rawItems) {
  const items = (rawItems || []).map(normalizeManga).filter((m) => m.id !== '' && m.id != null).slice(0, 5);
  if (!items.length) return null;
  stopHeroCarousel();

  const slides = items.map((item, idx) => {
    const rating = ratingOf(item);
    const desc = String(item.description || '').replace(/\s+/g, ' ').trim();
    const slide = el('article', {
      class: 'carousel-slide hero-slide featured' + (idx === 0 ? ' active' : ''),
      style: { margin: '0', border: '0', borderRadius: '0', boxShadow: 'none' },
      'aria-hidden': idx === 0 ? 'false' : 'true',
      'aria-label': `${idx + 1} من ${items.length}: ${displayTitle(item)}`,
    },
      el('div', { class: 'featured-backdrop', 'aria-hidden': 'true',
        style: (item.cover_url || item.cover_remote)
          ? { backgroundImage: `url("${item.cover_url || item.cover_remote}")` } : {} }),
      el('div', { class: 'featured-inner' },
        el('div', { class: 'featured-cover' }, coverNode(item, { eager: idx === 0 })),
        el('div', { class: 'featured-info' },
          el('div', { class: 'hero-eyebrow' }, idx === 0 ? 'الأكثر شعبية الآن' : `في الصدارة · ${idx + 1}`),
          el('h2', { class: 'featured-title' }, displayTitle(item)),
          el('div', { class: 'detail-chips' },
            rating ? el('span', { class: 'badge badge-rating' }, `★ ${rating.toFixed(1)}`) : null,
            item.status ? el('span', { class: 'badge' }, MANGA_STATUS[item.status] || item.status) : null,
            item.year ? el('span', { class: 'badge' }, String(item.year)) : null,
            item.in_library ? el('span', { class: 'badge' }, icon('check'), 'في مكتبتي') : null),
          el('p', { class: 'featured-sub' },
            desc ? (desc.length > 180 ? desc.slice(0, 180) + '…' : desc)
              : 'ابدأ من هنا: أعمال عربية يقرأها الجميع، وفصول تفتح بسرعة صفحة صفحة.'),
          el('div', { class: 'detail-actions' },
            el('button', { class: 'btn btn-primary btn-lg', type: 'button',
              'aria-label': `${item.in_library ? 'تابع قراءة' : 'أضف وابدأ قراءة'} ${displayTitle(item)}`,
              onclick: () => (item.in_library ? openManga(item.id) : addManga(item, true)) },
              icon('play'), item.in_library ? 'تابع القراءة' : 'أضف وابدأ القراءة'),
            el('a', { class: 'btn btn-ghost btn-lg', href: '#/rankings' }, icon('trophy'), 'التصنيفات')))));
    if (idx !== 0) slide.inert = true;
    return slide;
  });

  const dots = items.map((item, idx) => el('button', {
    class: 'carousel-dot hero-dot' + (idx === 0 ? ' active' : ''),
    type: 'button',
    'aria-label': `عرض ${displayTitle(item)}`,
    'aria-current': idx === 0 ? 'true' : 'false',
    onclick: () => go(idx, true),
  }));
  const prevBtn = el('button', { class: 'carousel-btn prev', type: 'button',
    'aria-label': 'العمل السابق في العرض', onclick: () => go(current - 1, true) }, icon('chevron-right'));
  const nextBtn = el('button', { class: 'carousel-btn next', type: 'button',
    'aria-label': 'العمل التالي في العرض', onclick: () => go(current + 1, true) }, icon('chevron-left'));

  const track = el('div', { class: 'carousel-track' }, slides);
  const root = el('section', { class: 'hero-carousel', 'aria-roledescription': 'عرض دوّار',
    'aria-label': 'أعمال مميزة' },
    track,
    items.length > 1 ? prevBtn : null,
    items.length > 1 ? nextBtn : null,
    items.length > 1
      ? el('div', { class: 'carousel-dots hero-dots', role: 'tablist', 'aria-label': 'اختيار عمل مميز' }, dots)
      : null);

  let current = 0;
  let paused = false;
  const reduced = (() => {
    try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; }
  })();

  function go(next, manual = false) {
    const target = ((next % items.length) + items.length) % items.length;
    if (target === current && manual) return;
    slides[current].classList.remove('active');
    slides[current].inert = true;
    slides[current].setAttribute('aria-hidden', 'true');
    dots[current]?.classList.remove('active');
    dots[current]?.setAttribute('aria-current', 'false');
    current = target;
    slides[current].classList.add('active');
    slides[current].inert = false;
    slides[current].setAttribute('aria-hidden', 'false');
    // RTL track: later slides sit to the left, so shift the track right.
    track.style.transform = `translateX(${current * 100}%)`;
    dots[current]?.classList.add('active');
    dots[current]?.setAttribute('aria-current', 'true');
    state.carouselIndex = current;
    if (manual) restart();
  }

  function restart() {
    stopHeroCarousel();
    if (items.length < 2 || reduced) return;
    state.carouselTimer = setInterval(() => {
      if (!root.isConnected) { stopHeroCarousel(); return; }
      if (paused || document.visibilityState !== 'visible') return;
      go(current + 1);
    }, 5500);
  }

  if (reduced) track.style.transition = 'none';
  // Home re-renders on library polls; keep the reader's place in the carousel.
  const savedIndex = Math.min(Number(state.carouselIndex) || 0, items.length - 1);
  if (savedIndex > 0) go(savedIndex);
  root.addEventListener('mouseenter', () => { paused = true; });
  root.addEventListener('mouseleave', () => { paused = false; });
  root.addEventListener('focusin', () => { paused = true; });
  root.addEventListener('focusout', () => { paused = false; });
  root.addEventListener('touchstart', () => { paused = true; }, { passive: true });
  restart();
  return root;
}

function homeQuickLinks() {
  const links = [
    ['#/discover', 'compass', 'اكتشف'],
    ['#/rankings', 'trophy', 'التصنيفات'],
    ['#/latest', 'clock', 'أحدث الفصول'],
    ['#/history', 'history', 'سجل القراءة'],
  ];
  return el('nav', { class: 'quick-row home-quick-links', 'aria-label': 'أقسام سريعة' },
    links.map(([href, ico, label]) =>
      el('a', { class: 'chip quick-chip', href }, icon(ico), label)));
}

/* --------------------------------------------------------------------------
   Discover: genre / status / sort / year filters + pagination
   GET /api/discover?genre&status&sort&year&page
   -------------------------------------------------------------------------- */

const DISCOVER_GENRES = ['أكشن', 'مغامرات', 'كوميديا', 'دراما', 'فانتازيا', 'رومانسية',
  'رعب', 'خيال علمي', 'شونين', 'سينين', 'شوجو', 'غموض', 'رياضة', 'تاريخي', 'مدرسي', 'خارق للطبيعة'];
// Backend vocabulary: sort = popular|latest|az|rating.
const DISCOVER_SORTS = [
  ['popular', 'الأكثر شعبية'],
  ['latest', 'الأحدث تحديثًا'],
  ['rating', 'الأعلى تقييمًا'],
  ['az', 'أبجديًا'],
];

function renderDiscoverView() {
  document.title = 'اكتشف المانغا — حِبْر';
  const app = document.getElementById('app');
  const params = state.route.params || new URLSearchParams();
  const filters = {
    genre: params.get('genre') || '',
    status: params.get('status') || '',
    sort: params.get('sort') || 'popular',
    year: params.get('year') || '',
    page: Math.max(1, Number(params.get('page')) || 1),
  };
  let seq = 0;

  const resultsRegion = el('div', { id: 'discover-results' }, skeletonGrid(6));
  const genreSelect = el('select', { class: 'library-sort', 'aria-label': 'التصنيف' },
    el('option', { value: '' }, 'كل التصنيفات'));
  const knownGenres = Array.from(new Set([
    ...(((state.home && state.home.genres) || [])),
    ...DISCOVER_GENRES,
    ...(filters.genre ? [filters.genre] : []),
  ]));
  for (const g of knownGenres) {
    genreSelect.append(el('option', { value: g, selected: filters.genre === g }, g));
  }
  genreSelect.value = filters.genre;

  const statusSelect = el('select', { class: 'library-sort', 'aria-label': 'حالة العمل' },
    el('option', { value: '' }, 'كل الحالات'),
    [['ongoing', 'مستمرة'], ['completed', 'مكتملة'], ['hiatus', 'متوقفة مؤقتًا']]
      .map(([val, label]) =>
        el('option', { value: val, selected: filters.status === val }, label)));
  statusSelect.value = filters.status;

  const sortSelect = el('select', { class: 'library-sort', 'aria-label': 'الترتيب' },
    DISCOVER_SORTS.map(([val, label]) =>
      el('option', { value: val, selected: filters.sort === val }, label)));
  sortSelect.value = DISCOVER_SORTS.some(([v]) => v === filters.sort) ? filters.sort : 'popular';
  filters.sort = sortSelect.value;

  const thisYear = new Date().getFullYear();
  const yearSelect = el('select', { class: 'library-sort', 'aria-label': 'سنة الإصدار' },
    el('option', { value: '' }, 'كل السنوات'),
    Array.from({ length: thisYear - 1989 }, (_, i) => String(thisYear - i)).map((y) =>
      el('option', { value: y, selected: filters.year === y }, y)));
  yearSelect.value = filters.year;

  const genreChips = el('div', { class: 'genre-chips', role: 'group', 'aria-label': 'تصنيفات سريعة' },
    ['', ...DISCOVER_GENRES.slice(0, 10)].map((g) => el('button', {
      type: 'button',
      class: 'chip' + (filters.genre === g ? ' active' : ''),
      'aria-pressed': String(filters.genre === g),
      onclick: () => {
        filters.genre = g;
        genreSelect.value = g;
        filters.page = 1;
        syncChips();
        load();
      },
    }, g || 'الكل')));
  const syncChips = () => {
    genreChips.querySelectorAll('.chip').forEach((chip, i) => {
      const g = i === 0 ? '' : DISCOVER_GENRES[i - 1];
      chip.classList.toggle('active', filters.genre === g);
      chip.setAttribute('aria-pressed', String(filters.genre === g));
    });
  };

  const syncHash = () => {
    const q = new URLSearchParams();
    if (filters.genre) q.set('genre', filters.genre);
    if (filters.status) q.set('status', filters.status);
    if (filters.sort && filters.sort !== 'popular') q.set('sort', filters.sort);
    if (filters.year) q.set('year', filters.year);
    if (filters.page > 1) q.set('page', String(filters.page));
    const hash = '#/discover' + (q.toString() ? `?${q}` : '');
    try { history.replaceState(null, '', hash); } catch { /* */ }
  };

  const pagination = (totalPages) => {
    if (totalPages <= 1) return null;
    const pageBtn = (page, label, opts = {}) => el('button', {
      type: 'button',
      class: 'page-btn' + (page === filters.page && !opts.nav ? ' active' : ''),
      disabled: Boolean(opts.disabled),
      'aria-label': opts.aria || `الصفحة ${page}`,
      'aria-current': page === filters.page && !opts.nav ? 'page' : null,
      onclick: () => {
        if (page === filters.page) return;
        filters.page = page;
        load();
        window.scrollTo(0, 0);
      },
    }, label);
    const windowPages = [];
    for (let p = Math.max(1, filters.page - 2); p <= Math.min(totalPages, filters.page + 2); p++) {
      windowPages.push(p);
    }
    return el('nav', { class: 'pagination', 'aria-label': 'صفحات النتائج' },
      pageBtn(filters.page - 1, 'السابق', { nav: true, disabled: filters.page <= 1, aria: 'الصفحة السابقة' }),
      windowPages[0] > 1 ? pageBtn(1, '1') : null,
      windowPages[0] > 2 ? el('span', { class: 'page-ellipsis', 'aria-hidden': 'true' }, '…') : null,
      windowPages.map((p) => pageBtn(p, String(p))),
      windowPages[windowPages.length - 1] < totalPages - 1 ? el('span', { class: 'page-ellipsis', 'aria-hidden': 'true' }, '…') : null,
      windowPages[windowPages.length - 1] < totalPages ? pageBtn(totalPages, String(totalPages)) : null,
      pageBtn(filters.page + 1, 'التالي', { nav: true, disabled: filters.page >= totalPages, aria: 'الصفحة التالية' }));
  };

  let gridEl = null;
  let loadedIds = new Set();
  let hasNextPage = false;
  let loadingPage = false;
  const loadMoreWrap = el('div', { class: 'load-more-wrap' });
  const sentinel = el('div', { class: 'load-sentinel', 'aria-hidden': 'true' });
  const renderLoadMore = () => {
    loadMoreWrap.replaceChildren(hasNextPage
      ? el('button', {
          class: 'btn btn-ghost', type: 'button', disabled: loadingPage,
          onclick: () => { filters.page += 1; load(true); },
        }, loadingPage ? 'جارٍ التحميل…' : 'عرض المزيد من الأعمال')
      : null);
  };
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && hasNextPage && !loadingPage
          && state.route.name === 'discover') {
        filters.page += 1;
        load(true);
      }
    }, { rootMargin: '600px' });
    observer.observe(sentinel);
  }

  async function load(append = false) {
    const mine = ++seq;
    loadingPage = true;
    renderLoadMore();
    syncHash();
    if (!append || !gridEl) {
      loadedIds = new Set();
      gridEl = null;
      const q0 = new URLSearchParams();
      if (filters.genre) q0.set('genre', filters.genre);
      if (filters.status) q0.set('status', filters.status);
      if (filters.sort) q0.set('sort', filters.sort);
      if (filters.year) q0.set('year', filters.year);
      q0.set('page', String(filters.page));
      if (!hasCachedApi(`/discover?${q0}`)) resultsRegion.replaceChildren(skeletonGrid(6));
    }
    const q = new URLSearchParams();
    if (filters.genre) q.set('genre', filters.genre);
    if (filters.status) q.set('status', filters.status);
    if (filters.sort) q.set('sort', filters.sort);
    if (filters.year) q.set('year', filters.year);
    q.set('page', String(filters.page));
    const { data, error } = await apiSafe(`/discover?${q}`);
    if (mine !== seq || state.route.name !== 'discover') return;
    loadingPage = false;
    if (error) {
      hasNextPage = false;
      renderLoadMore();
      if (append && gridEl) {
        toast('تعذّر تحميل المزيد حاليًا، حاول مرة أخرى.', 'error');
        filters.page = Math.max(1, filters.page - 1);
        return;
      }
      resultsRegion.replaceChildren(emptyState(
        'الاكتشاف غير متاح بعد',
        'تعذّر جلب قائمة الأعمال حاليًا. جرّب البحث من الصفحة الرئيسية أو أعد المحاولة بعد قليل.',
        el('div', { class: 'detail-actions', style: { justifyContent: 'center' } },
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => load() },
            icon('sync'), 'إعادة المحاولة'),
          el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('search'), 'البحث في الرئيسية'))));
      return;
    }
    // The payload may carry the authoritative genre list; adopt it.
    const payloadGenres = data && (data.genres || data.tags);
    if (Array.isArray(payloadGenres) && payloadGenres.length) {
      const current = genreSelect.value;
      genreSelect.replaceChildren(el('option', { value: '' }, 'كل التصنيفات'),
        payloadGenres.map((g) => {
          const name = typeof g === 'string' ? g : (g.name || g.title || '');
          return name ? el('option', { value: name }, name) : null;
        }));
      genreSelect.value = current;
    }
    if (data && Array.isArray(data.years) && data.years.length) {
      const currentYear = yearSelect.value;
      yearSelect.replaceChildren(el('option', { value: '' }, 'كل السنوات'),
        data.years.map((y) => el('option', { value: String(y) }, String(y))));
      yearSelect.value = currentYear;
    }
    const items = asItems(data);
    if (!items.length && !append) {
      hasNextPage = false;
      renderLoadMore();
      resultsRegion.replaceChildren(emptyState(
        'لا توجد أعمال مطابقة',
        'جرّب تخفيف الفلاتر أو اختيار تصنيف آخر.',
        el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: resetFilters },
          'إلغاء كل الفلاتر')));
      return;
    }
    const total = asTotalCount(data, items);
    const totalPages = asTotalPages(data, items, filters.page);
    hasNextPage = Boolean(data.has_next) || filters.page < totalPages;
    if (!items.length) hasNextPage = false;
    if (!gridEl) gridEl = el('div', { class: 'manga-grid' });
    for (const raw of items) {
      const id = String(normalizeManga(raw).id);
      if (loadedIds.has(id)) continue;
      loadedIds.add(id);
      gridEl.append(mangaCardGeneric(raw));
    }
    const lower = data.total_is_lower_bound ? 'على الأقل ' : '';
    const catalogNote = Number(data.catalog_total) > 0
      ? ` · في الكتالوج ${data.catalog_total} عملًا` : '';
    resultsRegion.replaceChildren(
      el('p', { class: 'modal-note', role: 'status' },
        `${lower}${total} عملًا${filters.genre ? ` في تصنيف «${filters.genre}»` : ''} · الصفحة ${filters.page} من ${totalPages}${catalogNote}`),
      gridEl,
      pagination(totalPages));
    renderLoadMore();
  }

  function resetFilters() {
    filters.genre = '';
    filters.status = '';
    filters.sort = 'popular';
    filters.year = '';
    filters.page = 1;
    genreSelect.value = '';
    statusSelect.value = '';
    sortSelect.value = 'popular';
    yearSelect.value = '';
    syncChips();
    load();
  }

  const onFilterChange = () => {
    filters.genre = genreSelect.value;
    filters.status = statusSelect.value;
    filters.sort = sortSelect.value;
    filters.year = yearSelect.value;
    filters.page = 1;
    syncChips();
    load();
  };
  [genreSelect, statusSelect, sortSelect, yearSelect].forEach((s) =>
    s.addEventListener('change', onFilterChange));

  const view = el('div', { class: 'view' },
    el('div', { class: 'section-head' },
      el('h1', { class: 'section-title' }, icon('compass'), 'اكتشف المانغا'),
      el('a', { class: 'btn btn-ghost btn-sm', href: '#/rankings' }, icon('trophy'), 'التصنيفات')),
    el('div', { class: 'filter-bar', role: 'group', 'aria-label': 'فلاتر الاكتشاف' },
      el('label', { class: 'field' }, el('span', { class: 'field-label filter-label' }, 'التصنيف'), genreSelect),
      el('label', { class: 'field' }, el('span', { class: 'field-label filter-label' }, 'الحالة'), statusSelect),
      el('label', { class: 'field' }, el('span', { class: 'field-label filter-label' }, 'الترتيب'), sortSelect),
      el('label', { class: 'field' }, el('span', { class: 'field-label filter-label' }, 'السنة'), yearSelect),
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: resetFilters },
        icon('x'), 'إلغاء الفلاتر')),
    genreChips,
    resultsRegion,
    loadMoreWrap,
    sentinel);
  app.replaceChildren(view);
  load();
}

/* --------------------------------------------------------------------------
   Rankings: daily / weekly / all-time
   GET /api/rankings?period=daily|weekly|all
   -------------------------------------------------------------------------- */

function renderRankingsView() {
  document.title = 'تصنيفات المانغا — حِبْر';
  const app = document.getElementById('app');
  const params = state.route.params || new URLSearchParams();
  let period = ['daily', 'weekly', 'all'].includes(params.get('period'))
    ? params.get('period') : 'weekly';
  let seq = 0;

  const region = el('div', {}, skeletonRows(8));
  const tabs = el('div', { class: 'filter-bar', role: 'tablist', 'aria-label': 'فترة التصنيف' });
  const PERIODS = [['daily', 'اليوم'], ['weekly', 'هذا الأسبوع'], ['all', 'كل الأوقات']];
  const tabBtns = PERIODS.map(([key, label]) => el('button', {
    type: 'button',
    class: 'chip' + (period === key ? ' active' : ''),
    role: 'tab',
    'aria-selected': String(period === key),
    onclick: () => {
      if (period === key) return;
      period = key;
      tabBtns.forEach((b, i) => {
        b.classList.toggle('active', PERIODS[i][0] === period);
        b.setAttribute('aria-selected', String(PERIODS[i][0] === period));
      });
      try { history.replaceState(null, '', `#/rankings?period=${period}`); } catch { /* */ }
      load();
    },
  }, label));
  tabs.append(...tabBtns);

  async function load() {
    const mine = ++seq;
    if (!hasCachedApi(`/rankings?period=${encodeURIComponent(period)}&limit=50`)) region.replaceChildren(skeletonRows(8));
    const { data, error } = await apiSafe(`/rankings?period=${encodeURIComponent(period)}&limit=50`);
    if (mine !== seq || state.route.name !== 'rankings') return;
    const items = error ? [] : asItems(data);
    if (error || !items.length) {
      region.replaceChildren(emptyState(
        'لا توجد تصنيفات بعد',
        error
          ? 'خدمة التصنيفات غير متاحة حاليًا. عد بعد قليل أو تصفح الأعمال من صفحة الاكتشاف.'
          : 'لم تُحسب تصنيفات هذه الفترة بعد. جرّب فترة أخرى.',
        el('div', { class: 'detail-actions', style: { justifyContent: 'center' } },
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: load },
            icon('sync'), 'إعادة المحاولة'),
          el('a', { class: 'btn btn-ghost btn-sm', href: '#/discover' }, icon('compass'), 'اكتشف الأعمال'))));
      return;
    }
    const list = el('ol', { class: 'rank-list' });
    const renderRankItems = (slice, offset) => slice.forEach((raw, i) => { const idx = offset + i;
      const item = normalizeManga(raw);
      const rank = Number(raw.rank ?? raw.position) || idx + 1;
      const rating = ratingOf(item);
      const views = viewsOf(item);
      const meta = [];
      if (rating) meta.push(`★ ${rating.toFixed(1)}${ratingCountOf(item) ? ` (${fmtCompact(ratingCountOf(item))})` : ''}`);
      if (views) meta.push(`${fmtCompact(views)} قراءة`);
      if (item.chapters_count) meta.push(`${item.chapters_count} فصلًا`);
      if (item.status) meta.push(MANGA_STATUS[item.status] || item.status);
      const row = el('li', {
        class: 'rank-item',
        role: 'link',
        tabindex: '0',
        'aria-label': `المرتبة ${rank}: ${displayTitle(item)}`,
        onclick: () => (item.in_library || item.chapters_count ? openManga(item.id) : addManga(item)),
        onkeydown: (e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (item.in_library || item.chapters_count) openManga(item.id);
            else addManga(item);
          }
        },
      },
        el('span', { class: 'rank-num' + (rank <= 3 ? ' rank-top' : ''), 'aria-hidden': 'true' }, String(rank)),
        el('div', { class: 'continue-cover' }, coverNode(item)),
        el('div', { class: 'continue-info rank-info' },
          el('div', { class: 'continue-manga rank-title' }, displayTitle(item),
            item.in_library ? el('span', { class: 'badge' }, icon('check'), 'في مكتبتي') : null,
            item.favorite ? el('span', { class: 'badge badge-fav' }, '★ مفضلة') : null),
          meta.length ? el('div', { class: 'continue-meta rank-meta' }, meta.join(' · ')) : null,
          (item.tags || []).length
            ? el('div', { class: 'result-tags' }, (item.tags || []).slice(0, 3).map((t) =>
                el('span', { class: 'tag-mini chip' }, t)))
            : null),
        views ? el('span', { class: 'rank-score' }, `${fmtCompact(views)} قراءة`) : null,
        el('span', { class: 'btn btn-ghost btn-sm', 'aria-hidden': 'true' },
          item.in_library ? 'فتح' : 'أضف إلى مكتبتي', icon('chevron-left')));
      list.append(row);
    });
    renderRankItems(items.slice(0, 20), 0);
    const rankMore = items.length > 20 ? el('button', { class: 'btn btn-ghost', type: 'button', onclick: () => { renderRankItems(items.slice(20), 20); rankMore.remove(); } }, `عرض المزيد (${items.length - 20})`) : null;
    region.replaceChildren(
      data && data.fallback
        ? el('p', { class: 'modal-note', role: 'status' },
            'لا توجد مشاهدات كافية في هذه الفترة بعد — نعرض الأكثر شعبية من المصدر.')
        : null,
      list, rankMore);
  }

  app.replaceChildren(el('div', { class: 'view' },
    el('div', { class: 'section-head' },
      el('h1', { class: 'section-title' }, icon('trophy'), 'التصنيفات'),
      el('a', { class: 'btn btn-ghost btn-sm', href: '#/discover' }, icon('compass'), 'اكتشف')),
    tabs,
    region));
  load();
}

/* --------------------------------------------------------------------------
   Latest chapters feed
   GET /api/latest-chapters
   -------------------------------------------------------------------------- */

function renderLatestView() {
  document.title = 'أحدث الفصول — حِبْر';
  const app = document.getElementById('app');
  const region = el('div', {}, skeletonRows(8));
  const loadMoreWrap = el('div', { class: 'load-more-wrap' });
  const sentinel = el('div', { class: 'load-sentinel', 'aria-hidden': 'true' });
  let seq = 0;
  let offset = 0;
  let hasNext = false;
  let loading = false;
  let listEl = null;
  const PAGE = 40;

  const renderLoadMore = () => {
    loadMoreWrap.replaceChildren(hasNext
      ? el('button', {
          class: 'btn btn-ghost', type: 'button', disabled: loading,
          onclick: () => load(true),
        }, loading ? 'جارٍ التحميل…' : 'عرض فصول أقدم')
      : null);
  };
  if ('IntersectionObserver' in window) {
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && hasNext && !loading
          && state.route.name === 'latest') load(true);
    }, { rootMargin: '600px' });
    observer.observe(sentinel);
  }

  async function load(append = false) {
    const mine = ++seq;
    loading = true;
    renderLoadMore();
    if (!append) {
      offset = 0;
      listEl = null;
      region.replaceChildren(skeletonRows(8));
    }
    const { data, error } = await apiSafe(
      `/latest-chapters?limit=${PAGE}&offset=${offset}`);
    if (mine !== seq || state.route.name !== 'latest') return;
    loading = false;
    const items = error ? [] : asItems(data);
    if ((error || !items.length) && !append) {
      hasNext = false;
      renderLoadMore();
      region.replaceChildren(emptyState(
        'لا توجد فصول حديثة بعد',
        error
          ? 'قائمة أحدث الفصول غير متاحة حاليًا. جرّب تحديث الصفحة بعد قليل.'
          : 'لم تنزل فصول جديدة مؤخرًا. تابع أعمالك المفضلة لتصلك إشعاراتها.',
        el('div', { class: 'detail-actions', style: { justifyContent: 'center' } },
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => load() },
            icon('sync'), 'إعادة المحاولة'),
          el('a', { class: 'btn btn-ghost btn-sm', href: '#/discover' }, icon('compass'), 'اكتشف الأعمال'))));
      return;
    }
    if (error) {
      toast('تعذّر تحميل المزيد حاليًا، حاول مرة أخرى.', 'error');
      renderLoadMore();
      return;
    }
    hasNext = Boolean(data.has_next);
    offset += items.length;
    if (!listEl) listEl = el('div', { class: 'rank-list latest-list' });
    for (const raw of items) {
      const manga = normalizeManga(raw);
      const chapterId = raw.chapter_id ?? (raw.chapter && raw.chapter.id) ?? null;
      const number = raw.chapter_number ?? raw.number
        ?? (raw.chapter && raw.chapter.number) ?? raw.latest_chapter_number ?? '؟';
      const when = raw.timestamp || raw.publish_at || raw.created_at
        || raw.published_at || raw.updated_at || raw.released_at || '';
      const ago = raw.time_ago || timeAgo(when);
      const href = chapterId != null ? `#/read/${chapterId}`
        : (manga.id !== '' && manga.id != null ? `#/manga/${encodeURIComponent(manga.id)}` : '#/discover');
      listEl.append(el('a', { class: 'rank-item latest-item', href,
        'aria-label': `${displayTitle(manga)} — الفصل ${number}${ago ? `، ${ago}` : ''}` },
        el('div', { class: 'continue-cover' }, coverNode(manga)),
        el('div', { class: 'continue-info' },
          el('div', { class: 'continue-manga' }, displayTitle(manga),
            raw.is_new ? el('span', { class: 'badge' }, 'جديد') : null),
          el('div', { class: 'continue-chapter' }, `الفصل ${number}${manga.chapter_title ? ` — ${manga.chapter_title}` : ''}`),
          el('div', { class: 'continue-meta rank-meta' },
            ago ? el('span', { title: fmtDate(when) }, icon('clock'), ` ${ago}`) : null,
            raw.group_name ? el('span', {}, ` · ${raw.group_name}`) : null)),
        el('span', { class: 'btn btn-primary btn-sm', 'aria-hidden': 'true' },
          icon('book'), chapterId != null ? 'اقرأ' : 'افتح')));
    }
    const totalNote = Number(data.total) > 0
      ? el('p', { class: 'modal-note', role: 'status' },
          `${data.total_is_lower_bound ? 'على الأقل ' : ''}${data.total} تحديثًا في القائمة`)
      : null;
    region.replaceChildren(totalNote, listEl);
    renderLoadMore();
  }

  app.replaceChildren(el('div', { class: 'view' },
    el('div', { class: 'section-head' },
      el('h1', { class: 'section-title' }, icon('clock'), 'أحدث الفصول'),
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', 'aria-label': 'تحديث أحدث الفصول',
        onclick: () => load() }, icon('sync'), 'تحديث')),
    region,
    loadMoreWrap,
    sentinel));
  load();
}

/* --------------------------------------------------------------------------
   Reading history (#/history) — account history merged with on-device log
   -------------------------------------------------------------------------- */

async function renderHistoryView() {
  document.title = 'سجل القراءة — حِبْر';
  const app = document.getElementById('app');
  const region = el('div', {}, skeletonRows(6));
  app.replaceChildren(el('div', { class: 'view' },
    el('div', { class: 'section-head' },
      el('h1', { class: 'section-title' }, icon('history'), 'سجل القراءة'),
      el('a', { class: 'btn btn-ghost btn-sm', href: '#/discover' }, icon('compass'), 'اكتشف أعمالًا جديدة')),
    region));

  let serverItems = [];
  let continueByManga = {};
  if (state.user) {
    let { data, error } = await apiSafe('/me/history');
    if (error) {
      const fallback = await apiSafe('/library');
      data = fallback.data;
      error = fallback.error;
    }
    if (state.route.name !== 'history') return;
    if (!error && data) {
      serverItems = asItems(data).filter((i) =>
        i && (i.last_read || (i.chapters_read || 0) > 0 || i.chapter_id));
      for (const c of asItems({ items: data.continue || [] })) {
        if (c && c.manga_id != null) continueByManga[String(c.manga_id)] = c;
      }
      if (data.user) { state.user = data.user; updateAccountNav(); }
    }
  }

  const byId = new Map();
  for (const raw of serverItems) {
    const item = normalizeManga(raw);
    const last = raw.last_read || {};
    byId.set(String(item.id), {
      item,
      chapterId: last.chapter_id ?? raw.chapter_id ?? (continueByManga[String(item.id)] || {}).chapter_id ?? null,
      number: last.number ?? raw.number ?? (continueByManga[String(item.id)] || {}).number ?? null,
      when: last.last_read_at || raw.last_read_at || raw.updated_at || '',
      chaptersRead: raw.chapters_read || 0,
      chaptersCount: raw.chapters_count || 0,
    });
  }
  for (const local of getLocalHistory()) {
    const key = String(local.manga_id);
    if (byId.has(key)) continue;
    byId.set(key, {
      item: normalizeManga(local),
      chapterId: local.chapter_id ?? null,
      number: local.number ?? null,
      when: local.last_read_at || '',
      chaptersRead: 0,
      chaptersCount: 0,
    });
  }
  const rows = Array.from(byId.values())
    .sort((a, b) => String(b.when || '').localeCompare(String(a.when || '')));

  if (!rows.length) {
    region.replaceChildren(emptyState(
      state.user ? 'سجل قراءتك فارغ بعد' : 'سجّل الدخول لحفظ سجل قراءتك',
      state.user
        ? 'ابدأ قراءة أي مانغا وستظهر هنا لتكمل من حيث توقفت.'
        : 'بحساب مجاني نحفظ تقدمك وسجل قراءتك على كل أجهزتك.',
      el('div', { class: 'detail-actions', style: { justifyContent: 'center' } },
        state.user
          ? el('a', { class: 'btn btn-primary btn-sm', href: '#/discover' }, icon('compass'), 'اكتشف مانغا')
          : el('button', { class: 'btn btn-primary btn-sm', type: 'button',
              onclick: () => openAuthModal('login') }, 'تسجيل الدخول / إنشاء حساب'))));
    return;
  }

  const list = el('div', { class: 'rank-list history-list' });
  for (const row of rows) {
    const pct = row.chaptersCount
      ? Math.round(100 * (row.chaptersRead || 0) / row.chaptersCount) : null;
    list.append(el('article', { class: 'rank-item history-item' },
      el('a', { class: 'continue-cover', href: `#/manga/${encodeURIComponent(row.item.id)}`,
        'aria-label': `صفحة ${displayTitle(row.item)}` }, coverNode(row.item)),
      el('div', { class: 'continue-info' },
        el('div', { class: 'continue-manga' }, displayTitle(row.item)),
        el('div', { class: 'continue-meta' },
          row.number != null ? `آخر فصل قرأته: ${row.number}` : 'بدأت قراءتها',
          row.when ? ` · ${timeAgo(row.when)}` : '',
          row.chaptersCount ? ` · قُرئ ${row.chaptersRead} من ${row.chaptersCount} فصلًا` : ''),
        pct != null ? progressBar(pct) : null),
      el('div', { class: 'detail-actions' },
        row.chapterId != null
          ? el('a', { class: 'btn btn-primary btn-sm', href: `#/read/${row.chapterId}`,
              'aria-label': `متابعة قراءة ${displayTitle(row.item)}` }, icon('play'), 'متابعة')
          : null,
        el('a', { class: 'btn btn-ghost btn-sm', href: `#/manga/${encodeURIComponent(row.item.id)}` },
          icon('book'), 'الصفحة'))));
  }
  region.replaceChildren(
    state.user ? null : el('div', { class: 'error-box warn', style: { marginBottom: '12px' } },
      icon('info'),
      el('div', {}, 'هذا سجل هذا الجهاز فقط. ',
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
          onclick: () => openAuthModal('login') }, 'سجّل الدخول'),
        ' لحفظه في حسابك.')),
    list);
}

/* --------------------------------------------------------------------------
   Manga page extras: star rating, share row, similar manga
   GET/POST /api/manga/{id}/rating · GET /api/manga/{id}/similar
   -------------------------------------------------------------------------- */

function detailExtrasCache(id) {
  if (!state.detailExtras) state.detailExtras = {};
  if (!state.detailExtras[id]) state.detailExtras[id] = {};
  return state.detailExtras[id];
}

function parseRatingPayload(data, fallback = {}) {
  const src = (data && (data.rating && typeof data.rating === 'object' ? data.rating : data)) || {};
  const average = Number(src.average ?? src.avg ?? src.rating_average ?? src.average_rating
    ?? (typeof src.rating === 'number' ? src.rating : NaN));
  const count = Number(src.count ?? src.total ?? src.ratings_count ?? src.rating_count ?? NaN);
  const mine = Number(src.user_rating ?? src.my_rating ?? src.mine ?? src.your_rating ?? NaN);
  return {
    average: Number.isFinite(average) && average > 0 ? Math.min(5, average) : (fallback.average ?? null),
    count: Number.isFinite(count) && count >= 0 ? Math.floor(count) : (fallback.count ?? 0),
    mine: Number.isFinite(mine) && mine > 0 ? Math.min(5, Math.round(mine)) : (fallback.mine ?? null),
    available: true,
  };
}

function buildRatingWidget(d) {
  const cache = detailExtrasCache(d.id);
  const summary = el('span', { class: 'rating-summary modal-note', role: 'status' }, 'جارٍ تحميل التقييم…');
  const starsBox = el('div', { class: 'stars', role: 'group', 'aria-label': 'قيّم هذه المانغا من نجمة إلى خمس نجوم' });
  const wrap = el('div', { class: 'rating-widget',
    style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '10px' } },
    el('span', { class: 'rating-label' }, 'تقييم القراء'),
    starsBox,
    summary);

  let current = cache.rating || {
    average: ratingOf(d),
    count: ratingCountOf(d),
    mine: d.rating && typeof d.rating === 'object' && d.rating.my_rating
      ? Number(d.rating.my_rating) : null,
    available: null,
  };

  const paint = (upto) => {
    starsBox.querySelectorAll('.star').forEach((star, i) => {
      const filled = i < upto;
      star.classList.toggle('active', filled);
      star.classList.toggle('filled', filled);
      star.setAttribute('aria-pressed', String(current.mine != null && i + 1 === current.mine));
    });
  };
  const baseFill = () => (current.mine != null ? current.mine : Math.round(current.average || 0));
  const drawSummary = () => {
    if (current.available === false) {
      summary.textContent = 'التقييم غير متاح بعد';
      return;
    }
    const parts = [];
    if (current.average) parts.push(`★ ${Number(current.average).toFixed(1)}`);
    if (current.count) parts.push(`${current.count} تقييمًا`);
    if (current.mine) parts.push(`تقييمك: ${current.mine} ★`);
    summary.textContent = parts.length ? parts.join(' · ')
      : (state.user ? 'كن أول من يقيّمها' : 'سجّل الدخول لتقييمها');
  };

  const starBtns = [1, 2, 3, 4, 5].map((n) => {
    const btn = el('button', {
      class: 'star',
      type: 'button',
      'aria-label': `قيّم بـ${n} ${n === 1 ? 'نجمة' : 'نجوم'}`,
      title: `${n} من 5`,
      onclick: async () => {
        if (!requireLogin('سجّل الدخول أولًا لتقييم هذه المانغا.')) return;
        if (current.available === false) {
          toast('التقييم غير متاح بعد على هذا الخادم.', 'info');
          return;
        }
        starBtns.forEach((b) => { b.disabled = true; });
        try {
          const data = await api(`/manga/${encodeURIComponent(d.id)}/rating`,
            { method: 'POST', body: { rating: n } });
          current = parseRatingPayload(data, { ...current, mine: n });
          if (current.mine == null) current.mine = n;
          cache.rating = current;
          toast(`شكرًا! قيّمت «${displayTitle(d)}» بـ${n} ${n === 1 ? 'نجمة' : 'نجوم'}.`, 'success');
        } catch (e) {
          if (e.status === 404) {
            current = { ...current, available: false };
            cache.rating = current;
            toast('التقييم غير متاح بعد على هذا الخادم.', 'info');
          } else {
            toast(e.message, 'error');
          }
        }
        starBtns.forEach((b) => { b.disabled = current.available === false; });
        paint(baseFill());
        drawSummary();
      },
      onmouseenter: () => paint(n),
      onfocus: () => paint(n),
    }, icon('star'));
    return btn;
  });
  starsBox.append(...starBtns);
  starsBox.addEventListener('mouseleave', () => paint(baseFill()));
  starsBox.addEventListener('focusout', () => paint(baseFill()));
  paint(baseFill());
  drawSummary();
  if (current.available === false) starBtns.forEach((b) => { b.disabled = true; });

  if (!cache.rating) {
    apiSafe(`/manga/${encodeURIComponent(d.id)}/rating`).then(({ data, error }) => {
      if (error) {
        current = { ...current, available: false };
      } else {
        current = parseRatingPayload(data, current);
      }
      cache.rating = current;
      if (!wrap.isConnected) return;
      starBtns.forEach((b) => { b.disabled = current.available === false; });
      paint(baseFill());
      drawSummary();
    });
  }
  return wrap;
}

function buildShareRow(d) {
  const url = `${location.origin}${location.pathname}#/manga/${encodeURIComponent(d.id)}`;
  const text = `اقرأ «${displayTitle(d)}» مترجمة للعربية على حِبْر`;
  const enc = encodeURIComponent;
  const copyBtn = el('button', { class: 'btn btn-ghost btn-sm share-btn', type: 'button',
    'aria-label': 'نسخ رابط هذه المانغا',
    onclick: async () => {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(url);
        } else {
          const ta = el('textarea', { value: url, style: { position: 'fixed', opacity: '0' } });
          document.body.append(ta);
          ta.select();
          document.execCommand('copy');
          ta.remove();
        }
        toast('نُسخ رابط المانغا ✓', 'success');
      } catch {
        toast('تعذّر النسخ التلقائي — انسخ الرابط من شريط العنوان.', 'error');
      }
    } }, icon('share'), 'نسخ الرابط');
  const shareLink = (label, href) => el('a', {
    class: 'btn btn-ghost btn-sm share-btn',
    href,
    target: '_blank',
    rel: 'noopener noreferrer',
    'aria-label': `مشاركة عبر ${label}`,
  }, label);
  const row = el('div', { class: 'share-row detail-actions', 'aria-label': 'مشاركة هذه المانغا' },
    el('span', { class: 'rating-label' }, 'شاركها:'),
    copyBtn,
    shareLink('واتساب', `https://wa.me/?text=${enc(`${text}\n${url}`)}`),
    shareLink('X', `https://twitter.com/intent/tweet?text=${enc(text)}&url=${enc(url)}`),
    shareLink('تيليغرام', `https://t.me/share/url?url=${enc(url)}&text=${enc(text)}`));
  if (navigator.share) {
    row.append(el('button', { class: 'btn btn-ghost btn-sm share-btn', type: 'button',
      'aria-label': 'مشاركة عبر تطبيقات الجهاز',
      onclick: async () => {
        try { await navigator.share({ title: displayTitle(d), text, url }); } catch { /* cancelled */ }
      } }, icon('share'), 'مشاركة…'));
  }
  return row;
}

function buildSimilarSection(d) {
  const cache = detailExtrasCache(d.id);
  const body = el('div', { class: 'home-row', 'aria-hidden': 'true' },
    Array.from({ length: 5 }, () =>
      el('div', { class: 'home-card' },
        el('div', { class: 'skeleton skeleton-cover' }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '80%' } }))));
  const section = el('section', { class: 'home-section similar-section' },
    sectionHead('أعمال مشابهة', { link: { href: '#/discover', label: 'اكتشف المزيد' } }),
    body);

  const fill = (items) => {
    if (!items.length) { section.remove(); return; }
    body.removeAttribute('aria-hidden');
    body.replaceChildren(...items.slice(0, 12).map((raw) =>
      mangaCardGeneric(raw, { compact: true })));
  };
  if (cache.similar) {
    // Defer so the section is attached before we may remove it.
    queueMicrotask(() => fill(cache.similar));
  } else {
    lazyWhenVisible(section, () => apiSafe(`/manga/${encodeURIComponent(d.id)}/similar`).then(({ data, error }) => {
      const items = error ? [] : asItems(data)
        .filter((raw) => String(normalizeManga(raw).id) !== String(d.id));
      cache.similar = items;
      if (section.isConnected || state.route.name === 'manga') fill(items);
    }));
  }
  return section;
}

/* --------------------------------------------------------------------------
   Weekly challenge + achievement badges (profile)
   -------------------------------------------------------------------------- */

function buildChallengeSection(data) {
  const ch = data.challenge || {};
  const badges = Array.isArray(data.badges) ? data.badges : [];
  const earned = badges.filter((b) => b.earned).length;
  const section = el('section', { class: 'profile-card challenge-card' },
    el('h3', { class: 'profile-card-title' }, icon('flame'), 'تحدي الأسبوع'),
    el('p', { class: 'modal-note' }, ch.completed
      ? `أكملت تحدي هذا الأسبوع: ${ch.done} من ${ch.goal} فصول 🎯`
      : `اقرأ ${ch.goal || 10} فصول هذا الأسبوع — أنجزت ${ch.done || 0} وباقي ${ch.remaining ?? ''}.`),
    progressBar(ch.progress_pct || 0),
    el('h4', { class: 'profile-card-title badges-title' }, icon('trophy'),
      `شارات الإنجاز (${earned} من ${badges.length})`),
    el('div', { class: 'badges-grid' }, badges.map((b) =>
      el('div', { class: 'badge-card' + (b.earned ? ' earned' : ' locked'),
        title: b.description || '' },
        el('span', { class: 'badge-icon', 'aria-hidden': 'true' }, b.icon || '🏅'),
        el('b', {}, b.title),
        el('span', { class: 'modal-note' }, b.description || ''),
        el('span', { class: 'badge-state' }, b.earned ? 'محققة ✓' : 'لم تتحقق بعد')))));
  return section;
}

/* --------------------------------------------------------------------------
   Custom reading lists: mine (profile), add-to-list (detail), public view
   -------------------------------------------------------------------------- */

function listShareUrl(lst) {
  return `${location.origin}${location.pathname}#/list/${lst.share_token}`;
}

async function copyText(text, okMsg) {
  try {
    await navigator.clipboard.writeText(text);
    toast(okMsg || 'نُسخ الرابط ✓', 'success');
  } catch {
    window.prompt('انسخ الرابط:', text);
  }
}

function buildMyListsSection() {
  const box = el('div', { class: 'my-lists' },
    el('span', { class: 'setting-help' }, 'جارٍ تحميل قوائمك…'));
  const section = el('section', { class: 'profile-card my-lists-section' },
    el('h3', { class: 'profile-card-title' }, icon('list'), 'قوائم قراءتي'),
    el('p', { class: 'modal-note' },
      'أنشئ قوائمك الخاصة وشارك رابطها مع أصدقائك. القائمة العامة يراها كل من معه الرابط.'),
    box);

  const titleInput = el('input', { class: 'auth-input', type: 'text', maxlength: '80',
    placeholder: 'اسم قائمة جديدة… مثال: أفضل ما قرأت', 'aria-label': 'اسم القائمة الجديدة' });
  const createBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button' },
    icon('plus'), 'إنشاء قائمة');
  createBtn.addEventListener('click', async () => {
    const title = titleInput.value.trim();
    if (!title) { titleInput.focus(); return; }
    createBtn.disabled = true;
    try {
      await api('/me/lists', { method: 'POST', body: { title, is_public: true } });
      titleInput.value = '';
      toast('أُنشئت القائمة ✓ أضف أعمالًا من صفحة أي مانغا.', 'success');
      load();
    } catch (e) { toast(e.message, 'error'); }
    createBtn.disabled = false;
  });
  section.append(el('div', { class: 'profile-inline list-create' }, titleInput, createBtn));

  const listNode = (lst) => {
    const shareBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
      onclick: () => copyText(listShareUrl(lst), 'نُسخ رابط مشاركة القائمة ✓') },
      icon('share'), 'نسخ رابط المشاركة');
    const viewLink = el('a', { class: 'btn btn-ghost btn-sm',
      href: `#/list/${lst.share_token}` }, 'عرض القائمة');
    const publicToggle = el('input', { type: 'checkbox', checked: Boolean(lst.is_public),
      'aria-label': 'قائمة عامة' });
    publicToggle.addEventListener('change', async () => {
      try {
        await api(`/me/lists/${lst.id}`,
          { method: 'PATCH', body: { is_public: publicToggle.checked } });
        toast(publicToggle.checked
          ? 'القائمة عامة الآن: كل من معه الرابط يراها.'
          : 'القائمة خاصة الآن: أنت فقط تراها.', 'success');
      } catch (e) { publicToggle.checked = !publicToggle.checked; toast(e.message, 'error'); }
    });
    const delBtn = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button',
      onclick: async () => {
        if (!window.confirm(`حذف قائمة «${lst.title}» نهائيًا؟`)) return;
        try { await api(`/me/lists/${lst.id}`, { method: 'DELETE' }); load(); }
        catch (e) { toast(e.message, 'error'); }
      } }, icon('trash'), 'حذف');
    const items = (lst.items || []).map((item) =>
      el('div', { class: 'my-list-item' },
        el('button', { class: 'my-list-item-title', type: 'button',
          onclick: () => openManga(item.id) }, displayTitle(item)),
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
          'aria-label': `إزالة ${displayTitle(item)} من القائمة`,
          onclick: async () => {
            try {
              await api(`/me/lists/${lst.id}/items/${encodeURIComponent(item.id)}`,
                { method: 'DELETE' });
              load();
            } catch (e) { toast(e.message, 'error'); }
          } }, icon('x'))));
    return el('article', { class: 'my-list profile-card' },
      el('div', { class: 'my-list-head' },
        el('b', {}, lst.title),
        el('span', { class: 'section-count' }, `${lst.items_count || 0} عملًا`),
        el('label', { class: 'switch profile-switch' }, publicToggle,
          el('span', { class: 'switch-track' }), el('span', {}, 'عامة'))),
      lst.description ? el('p', { class: 'modal-note' }, lst.description) : null,
      items.length ? el('div', { class: 'my-list-items' }, items)
        : el('p', { class: 'modal-note' }, 'فارغة بعد — افتح صفحة أي مانغا واضغط «أضف إلى قائمة».'),
      el('div', { class: 'my-list-actions' }, shareBtn, viewLink, delBtn));
  };

  const load = async () => {
    try {
      const data = await api('/me/lists');
      const lists = data.items || [];
      box.replaceChildren(...(lists.length
        ? lists.map(listNode)
        : [el('p', { class: 'modal-note' }, 'لا قوائم بعد. أنشئ أول قائمة لك بالأعلى.')]));
    } catch (e) {
      box.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  lazyWhenVisible(section, load);
  return section;
}

function openAddToList(d) {
  if (!requireLogin('سجّل الدخول لإنشاء قوائم قراءة خاصة بك.')) return;
  const body = el('div', { class: 'add-to-list' },
    el('span', { class: 'setting-help' }, 'جارٍ تحميل قوائمك…'));
  const modal = el('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true' },
    modalHeader('أضف إلى قائمة', displayTitle(d)),
    el('div', { class: 'modal-body' }, body));
  mountModal(modal);

  const addTo = async (lst, btn) => {
    btn.disabled = true;
    try {
      await api(`/me/lists/${lst.id}/items`,
        { method: 'POST', body: { manga_id: d.id } });
      toast(`أُضيف العمل إلى «${lst.title}» ✓`, 'success');
      closeModal();
    } catch (e) { toast(e.message, 'error'); btn.disabled = false; }
  };

  const load = async () => {
    try {
      const data = await api('/me/lists');
      const lists = data.items || [];
      const titleInput = el('input', { class: 'auth-input', type: 'text',
        maxlength: '80', placeholder: 'أو أنشئ قائمة جديدة…',
        'aria-label': 'اسم قائمة جديدة' });
      const createBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button' },
        icon('plus'), 'إنشاء وإضافة');
      createBtn.addEventListener('click', async () => {
        const title = titleInput.value.trim();
        if (!title) { titleInput.focus(); return; }
        createBtn.disabled = true;
        try {
          const lst = await api('/me/lists',
            { method: 'POST', body: { title, is_public: true } });
          await addTo(lst, createBtn);
        } catch (e) { toast(e.message, 'error'); createBtn.disabled = false; }
      });
      body.replaceChildren(
        ...(lists.length ? lists.map((lst) => {
          const has = (lst.items || []).some((i) => String(i.id) === String(d.id));
          const btn = el('button', { class: 'btn btn-ghost add-to-list-row',
            type: 'button', disabled: has,
            onclick: () => addTo(lst, btn) },
            icon('list'), el('span', {}, lst.title),
            el('span', { class: 'section-count' },
              has ? 'موجود فيها ✓' : `${lst.items_count || 0} عملًا`));
          return btn;
        }) : [el('p', { class: 'modal-note' }, 'لا قوائم بعد. أنشئ أول قائمة:')]),
        el('div', { class: 'profile-inline list-create' }, titleInput, createBtn));
    } catch (e) {
      body.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  load();
}

async function renderPublicListView() {
  const token = state.route.token;
  document.title = 'قائمة قراءة — حِبْر';
  const app = document.getElementById('app');
  app.replaceChildren(el('div', { class: 'view' }, skeletonRows(4)));
  let lst;
  try {
    lst = await api(`/lists/${encodeURIComponent(token)}`);
  } catch (e) {
    if (state.route.name !== 'list') return;
    app.replaceChildren(el('div', { class: 'view' },
      emptyState('القائمة غير موجودة',
        'ربما حُذفت القائمة أو جعلها صاحبها خاصة.',
        el('a', { class: 'btn btn-primary btn-sm', href: '#/' }, 'العودة إلى الرئيسية'))));
    return;
  }
  if (state.route.name !== 'list' || state.route.token !== token) return;
  document.title = `${lst.title} — قائمة قراءة — حِبْر`;
  const items = lst.items || [];
  const shareBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
    onclick: () => copyText(listShareUrl(lst), 'نُسخ رابط القائمة ✓') },
    icon('share'), 'نسخ رابط القائمة');
  const view = el('div', { class: 'view public-list-view' },
    el('div', { class: 'detail-top' },
      el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'الرئيسية')),
    el('section', { class: 'profile-card public-list-head' },
      el('h1', { class: 'profile-card-title' }, icon('list'), lst.title),
      el('p', { class: 'modal-note' },
        `قائمة من ${lst.owner ? lst.owner.username : 'قارئ'} · ${lst.items_count || items.length} عملًا`
        + (lst.is_public ? '' : ' · خاصة (أنت صاحبها)')),
      lst.description ? el('p', {}, lst.description) : null,
      el('div', { class: 'my-list-actions' }, shareBtn,
        lst.is_owner
          ? el('a', { class: 'btn btn-ghost btn-sm', href: '#/profile' }, 'إدارة قوائمي')
          : null)),
    items.length
      ? el('div', { class: 'manga-grid' }, items.map((item) => mangaCardGeneric(item)))
      : emptyState('قائمة فارغة', 'لم يضف صاحبها أعمالًا بعد.'),
    animeXBanner());
  app.replaceChildren(view);
}

/* Chapter comments inside the reader (same moderation as manga comments). */
function openChapterComments(reader) {
  const ch = reader.ch || {};
  const manga = ch.manga || {};
  if (!manga.id) { toast('تعليقات الفصل غير متاحة لهذا العمل.', 'info'); return; }
  const section = renderCommentsSection(
    { id: manga.id }, { chapterId: ch.id, chapterNumber: ch.number });
  const modal = el('div', { class: 'modal modal-wide chapter-comments-modal', role: 'dialog',
    'aria-modal': 'true' },
    modalHeader(`تعليقات الفصل ${ch.number}`,
      `${displayTitle(manga)} — ناقش هذا الفصل مع القرّاء`),
    el('div', { class: 'modal-body' }, section));
  mountModal(modal);
}


/* --------------------------------------------------------------------------
   Admin stats (profile, admins only) — GET /api/admin/stats
   -------------------------------------------------------------------------- */

const ADMIN_STAT_LABELS = {
  users: 'المستخدمون', users_count: 'المستخدمون', total_users: 'المستخدمون',
  manga: 'الأعمال', manga_count: 'الأعمال', total_manga: 'الأعمال',
  chapters: 'الفصول', chapters_count: 'الفصول', total_chapters: 'الفصول',
  comments: 'التعليقات', comments_count: 'التعليقات', total_comments: 'التعليقات',
  ratings: 'التقييمات', ratings_count: 'التقييمات', total_ratings: 'التقييمات',
  views: 'المشاهدات', total_views: 'المشاهدات',
  reads: 'القراءات', chapters_read: 'فصول مقروءة', pages_read: 'صفحات مقروءة',
  library: 'عناصر المكتبات', library_count: 'عناصر المكتبات',
  favorites: 'المفضلة', favorites_count: 'المفضلة',
  reports: 'البلاغات', pending_reports: 'البلاغات المعلّقة', reports_count: 'البلاغات',
  reports_pending: 'بلاغات معلّقة', users_banned: 'مستخدمون محظورون',
  users_email_verified: 'لديهم بريد', library_entries: 'عناصر المكتبات',
  views_today: 'مشاهدات اليوم', views_week: 'مشاهدات الأسبوع',
  readers: 'القرّاء', active_readers_week: 'قرّاء نشطون هذا الأسبوع',
  chapters_read_total: 'فصول مقروءة إجمالًا',
  chapters_read_week: 'فصول مقروءة هذا الأسبوع',
  reading_lists: 'قوائم القراءة', chapter_comments: 'تعليقات الفصول',
  rating_average: 'متوسط التقييم',
  notifications: 'الإشعارات', notifications_count: 'الإشعارات',
  new_users_today: 'مستخدمون جدد اليوم', new_chapters_today: 'فصول جديدة اليوم',
  active_users: 'مستخدمون نشطون', banned_users: 'محظورون',
  jobs: 'مهام الترجمة', queued_jobs: 'مهام في الانتظار', failed_jobs: 'مهام فاشلة',
};

function buildAdminStatsSection() {
  const grid = el('div', { class: 'admin-stats' },
    Array.from({ length: 4 }, () =>
      el('div', { class: 'stat-card', 'aria-hidden': 'true' },
        el('div', { class: 'skeleton skeleton-line', style: { width: '45%' } }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '70%' } }))));
  const section = el('section', { class: 'profile-card admin-stats-section' },
    el('h3', { class: 'profile-card-title' }, icon('trophy'), 'إحصائيات الإدارة'),
    grid);

  apiSafe('/admin/stats').then(({ data, error }) => {
    if (!section.isConnected && state.route.name !== 'profile') return;
    if (error || !data) {
      grid.replaceChildren(el('p', { class: 'modal-note' },
        'إحصائيات الإدارة غير متاحة بعد على هذا الخادم.'));
      return;
    }
    const src = (data.stats && typeof data.stats === 'object') ? data.stats : data;
    const cards = [];
    for (const [key, value] of Object.entries(src)) {
      if (typeof value !== 'number' || !Number.isFinite(value)) continue;
      cards.push(el('div', { class: 'stat-card' },
        el('span', { class: 'stat-value' }, fmtCompact(value)),
        el('span', { class: 'stat-label' },
          ADMIN_STAT_LABELS[key] || key.replace(/_/g, ' '))));
    }
    if (!cards.length) {
      grid.replaceChildren(el('p', { class: 'modal-note' }, 'لا توجد إحصائيات لعرضها بعد.'));
      return;
    }
    grid.replaceChildren(...cards);
    const rankList = (title, rows, labelOf, scoreOf, onOpen) => {
      if (!rows.length) return;
      section.append(el('h4', { class: 'profile-card-title' }, title),
        el('ol', { class: 'rank-list' }, rows.map((m, i) =>
          el('li', { class: 'rank-item', onclick: () => onOpen(m),
            role: 'link', tabindex: '0',
            'aria-label': `المرتبة ${i + 1}: ${labelOf(m)}` },
            el('span', { class: 'rank-num', 'aria-hidden': 'true' }, String(i + 1)),
            el('div', { class: 'rank-info' },
              el('div', { class: 'rank-title' }, labelOf(m))),
            el('span', { class: 'rank-score' }, scoreOf(m))))));
    };
    rankList('أكثر الأعمال قراءة',
      Array.isArray(src.most_read_works) ? src.most_read_works : [],
      (m) => m.title_ar || m.title || 'بدون عنوان',
      (m) => `${fmtCompact(m.reads)} قراءة`, (m) => openManga(m.id));
    rankList('أكثر الفصول قراءة',
      Array.isArray(src.most_read_chapters) ? src.most_read_chapters : [],
      (m) => `${m.title_ar || m.title || 'عمل'} — الفصل ${m.number}`,
      (m) => `${fmtCompact(m.reads)} قراءة`,
      (m) => { location.hash = `#/read/${m.chapter_id}`; });
    const top = Array.isArray(src.top_manga) ? src.top_manga : [];
    if (top.length) {
      section.append(el('h4', { class: 'profile-card-title' }, 'الأكثر مشاهدة'),
        el('ol', { class: 'rank-list' }, top.map((m, i) =>
          el('li', { class: 'rank-item',
            onclick: () => openManga(m.id),
            role: 'link', tabindex: '0',
            'aria-label': `المرتبة ${i + 1}: ${m.title_ar || m.title || ''}` },
            el('span', { class: 'rank-num', 'aria-hidden': 'true' }, String(i + 1)),
            el('div', { class: 'rank-info' },
              el('div', { class: 'rank-title' }, m.title_ar || m.title || 'بدون عنوان')),
            el('span', { class: 'rank-score' }, `${fmtCompact(m.views)} مشاهدة`)))));
    }
  });
  return section;
}

/* --------------------------------------------------------------------------
   Reader settings panel: fit / brightness / direction / page mode
   -------------------------------------------------------------------------- */

function readerFit(reader) {
  return reader.fit || (reader.zoom === 'width' ? 'width' : 'page');
}

function applyReaderFit(reader) {
  const stage = reader.dom && reader.dom.stage;
  if (!stage) return;
  const fit = readerFit(reader);
  stage.classList.toggle('zoom-width', fit === 'width' && reader.mode === 'paged');
  stage.classList.toggle('zoom-original', fit === 'original');
  stage.style.overflow = fit === 'original' ? 'auto' : '';
  const imgs = stage.querySelectorAll('img.page-img, .webtoon-page img');
  imgs.forEach((img) => {
    if (fit === 'original') {
      img.style.width = 'auto';
      img.style.height = 'auto';
      img.style.maxWidth = 'none';
      img.style.maxHeight = 'none';
    } else {
      img.style.width = '';
      img.style.height = '';
      img.style.maxWidth = '';
      img.style.maxHeight = '';
    }
  });
  const brightness = Math.max(40, Math.min(130, Number(reader.brightness) || 100));
  const filters = [];
  if (brightness !== 100) filters.push(`brightness(${brightness}%)`);
  if (reader.night) filters.push('sepia(0.38) saturate(0.82) brightness(0.92)');
  stage.style.filter = filters.join(' ');
  stage.classList.toggle('reader-night', Boolean(reader.night));
  const widths = { small: '640px', medium: '860px', large: '1080px', full: '100%' };
  stage.style.setProperty('--reader-page-w', widths[reader.pageSize] || widths.medium);
  stage.dataset.pageSize = reader.pageSize || 'medium';
}

function setReaderFit(reader, fit) {
  reader.fit = ['width', 'page', 'original'].includes(fit) ? fit : 'page';
  reader.zoom = reader.fit === 'width' ? 'width' : 'page';
  storageSet('hibr.fit', reader.fit);
  storageSet('hibr.zoom', reader.zoom);
  applyReaderFit(reader);
  renderReaderControls(reader);
}

function setReaderDir(reader, dir) {
  const next = dir === 'ltr' ? 'ltr' : 'rtl';
  if (reader.dir === next) return;
  reader.dir = next;
  storageSet('hibr.dir', next);
  if (reader.mode === 'paged') applyReaderMode(reader);
  renderReaderControls(reader);
}

function toggleReaderSettings(reader, force) {
  const panel = reader.dom.settingsPanel;
  if (!panel) return;
  const open = typeof force === 'boolean' ? force : panel.classList.contains('hidden');
  panel.classList.toggle('hidden', !open);
  reader.settingsOpen = open;
  if (reader.dom.settingsBtn) {
    reader.dom.settingsBtn.setAttribute('aria-expanded', String(open));
    reader.dom.settingsBtn.classList.toggle('active', open);
  }
  if (open && panel._refresh) panel._refresh();
}

function buildReaderSettingsPanel(reader) {
  const panel = el('div', {
    class: 'settings-panel hidden',
    role: 'dialog',
    'aria-label': 'إعدادات القراءة',
    style: {
      position: 'absolute', top: '68px', insetInlineEnd: '14px', zIndex: '40',
      width: 'min(370px, calc(100vw - 28px))',
      maxHeight: 'calc(100dvh - 170px)', overflowY: 'auto',
    },
  });

  const chipGroup = (label, options, current, onPick) => el('div', { class: 'settings-group' },
    el('div', { class: 'setting-label' }, label),
    el('div', { class: 'genre-chips', role: 'group', 'aria-label': label },
      options.map(([value, text]) => el('button', {
        type: 'button',
        class: 'chip' + (current === value ? ' active' : ''),
        'aria-pressed': String(current === value),
        onclick: () => { onPick(value); panel._refresh(); },
      }, text))));

  panel._refresh = () => {
    const brightnessValue = el('span', { class: 'range-out', dir: 'ltr' },
      `${Math.round(Number(reader.brightness) || 100)}%`);
    const brightness = el('input', {
      type: 'range', min: '40', max: '130', step: '5',
      value: String(Math.round(Number(reader.brightness) || 100)),
      'aria-label': 'سطوع الصفحات',
      oninput: (e) => {
        reader.brightness = Number(e.target.value) || 100;
        brightnessValue.textContent = `${reader.brightness}%`;
        storageSet('hibr.brightness', String(reader.brightness));
        applyReaderFit(reader);
      },
    });
    panel.replaceChildren(
      el('div', { class: 'section-head' },
        el('h3', { class: 'section-title' }, icon('settings'), 'إعدادات القراءة'),
        el('button', { class: 'modal-close', type: 'button', 'aria-label': 'إغلاق إعدادات القراءة',
          onclick: () => toggleReaderSettings(reader, false) }, icon('x'))),
      chipGroup('ملاءمة الصفحة', [
        ['width', 'ملء العرض'],
        ['page', 'ملء الارتفاع'],
        ['original', 'الحجم الأصلي'],
      ], readerFit(reader), (v) => setReaderFit(reader, v)),
      el('div', { class: 'settings-group' },
        el('div', { class: 'setting-label' }, 'السطوع'),
        el('div', { class: 'inline-row' }, brightness, brightnessValue)),
      chipGroup('الوضع الليلي المريح', [
        ['on', 'تشغيل'],
        ['off', 'إيقاف'],
      ], reader.night ? 'on' : 'off', (v) => {
        reader.night = v === 'on';
        storageSet('hibr.night', reader.night ? '1' : '0');
        applyReaderFit(reader);
      }),
      chipGroup('حجم الصفحة', [
        ['small', 'صغير'],
        ['medium', 'متوسط'],
        ['large', 'كبير'],
        ['full', 'كامل العرض'],
      ], reader.pageSize || 'medium', (v) => {
        reader.pageSize = v;
        storageSet('hibr.pageSize', v);
        applyReaderFit(reader);
      }),
      chipGroup('وضع القراءة', [
        ['paged', 'صفحة واحدة'],
        ['webtoon', 'تمرير عمودي'],
      ], reader.mode, (v) => setReaderMode(reader, v)),
      chipGroup('اتجاه تقليب الصفحات', [
        ['rtl', 'يمين ← يسار'],
        ['ltr', 'يسار ← يمين'],
      ], reader.dir, (v) => setReaderDir(reader, v)),
      reader.mode === 'paged'
        ? chipGroup('الصفحات المتجاورة', [
            ['single', 'صفحة مفردة'],
            ['spread', 'صفحتان'],
          ], reader.spread ? 'spread' : 'single',
          (v) => { if ((v === 'spread') !== reader.spread) toggleReaderSpread(reader); })
        : null,
      el('p', { class: 'modal-note' },
        'الأسهم على لوحة المفاتيح تقلّب الصفحات بحسب الاتجاه، ومسافة للصفحة التالية.'));
  };
  panel._refresh();
  return panel;
}

/* --------------------------------------------------------------------------
   App chrome injected from JS (index.html is owned elsewhere): extra icons,
   header links + theme toggle, mobile bottom nav, footer
   -------------------------------------------------------------------------- */

function initChrome() {
  if (document.getElementById('hibr-chrome')) return;
  const marker = el('span', { id: 'hibr-chrome', class: 'hidden', 'aria-hidden': 'true' });
  document.body.append(marker);

  // Extra icons only for symbols index.html does not already provide.
  const missing = ['compass', 'share', 'history']
    .filter((name) => !document.getElementById(`i-${name}`));
  if (missing.length) {
    const paths = {
      compass: '<circle cx="12" cy="12" r="8.5"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
      share: '<circle cx="6" cy="12" r="2.6"/><circle cx="17.5" cy="5.5" r="2.6"/><circle cx="17.5" cy="18.5" r="2.6"/><path d="M8.4 10.8l6.8-4M8.4 13.2l6.8 4"/>',
      history: '<path d="M4.5 12a7.5 7.5 0 1 1 2.2 5.3"/><path d="M4 17.5v-4h4"/><path d="M12 8v4.5l3 1.8"/>',
    };
    const spriteHolder = el('div', { 'aria-hidden': 'true' });
    spriteHolder.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" style="display:none" aria-hidden="true">'
      + missing.map((name) => `<symbol id="i-${name}" viewBox="0 0 24 24">${paths[name]}</symbol>`).join('')
      + '</svg>';
    document.body.prepend(spriteHolder.firstElementChild);
  }

  // Header: discover / rankings / latest links (if absent) + theme toggle.
  const nav = document.querySelector('.topnav');
  if (nav) {
    const libraryLink = document.getElementById('nav-library');
    const links = [
      ['#/discover', 'compass', 'اكتشف', 'discover'],
      ['#/rankings', 'trophy', 'التصنيفات', 'rankings'],
      ['#/latest', 'clock', 'أحدث الفصول', 'latest'],
    ].filter(([href]) => !nav.querySelector(`a[href="${href}"]`))
      .map(([href, ico, label, route]) => el('a', {
        class: 'nav-link', href, dataset: { route },
        'aria-label': label,
      }, icon(ico), el('span', {}, label)));
    for (const link of links) {
      if (libraryLink) nav.insertBefore(link, libraryLink);
      else nav.append(link);
    }
    let themeBtn = document.getElementById('nav-theme');
    if (!themeBtn) {
      themeBtn = el('button', {
        class: 'nav-link', type: 'button', id: 'nav-theme',
        'aria-label': 'التبديل إلى الوضع الفاتح',
      }, icon('sun'), el('span', {}, 'المظهر'));
      nav.append(themeBtn);
    }
    themeBtn.addEventListener('click', toggleTheme);
    applyTheme(getTheme());
  }

  // Mobile bottom navigation (not in index.html).
  if (!document.querySelector('.bottom-nav')) {
    const bottomNav = el('nav', { class: 'bottom-nav', 'aria-label': 'التنقل الرئيسي' },
      [
        ['#/', 'home', 'الرئيسية', 'home'],
        ['#/discover', 'search', 'اكتشف', 'discover'],
        ['#/library', 'book', 'مكتبتي', 'library'],
        ['#/profile', 'user', 'حسابي', 'profile'],
      ].map(([href, ico, label, route]) => el('a', {
        class: 'bottom-nav-item', href, dataset: { route },
        'aria-label': label,
      }, icon(ico), el('span', {}, label))));
    document.body.append(bottomNav);
  }

  // Footer: index.html provides it; augment its links with the new sections
  // and the static pages. Build one only if it is missing entirely.
  const base = window.HIBR_API_BASE || '';
  const footerLinks = [
    ['#/discover', 'اكتشف'],
    ['#/rankings', 'التصنيفات'],
    ['#/latest', 'أحدث الفصول'],
    ['#/history', 'سجل القراءة'],
    [`${base}/about`, 'عن حِبْر'],
    [`${base}/privacy`, 'سياسة الخصوصية'],
    [`${base}/dmca`, 'حقوق النشر (DMCA)'],
    [`${base}/contact`, 'تواصل معنا'],
    [ANIME_X_URL, 'تابع ANIME X على فيسبوك'],
  ];
  let footer = document.querySelector('.footer');
  if (!footer) {
    footer = el('footer', { class: 'footer' },
      el('div', { class: 'footer-inner' },
        el('div', {},
          el('a', { class: 'footer-brand', href: '#/', 'aria-label': 'حِبْر — الصفحة الرئيسية' },
            el('span', { class: 'brand-mark', 'aria-hidden': 'true' }, 'ح'),
            el('span', { class: 'brand-text' },
              el('span', { class: 'brand-name' }, 'حِبْر'),
              el('span', { class: 'brand-tagline' }, 'مكتبتك من المانغا'))),
          el('p', { class: 'footer-tagline' },
            'مانغا عربية خفيفة وسريعة. كل الأعمال والترجمات مملوكة لأصحابها وفرق ترجمتها، وتُعرض هنا للقراءة الشخصية فقط.')),
        el('nav', { class: 'footer-links', 'aria-label': 'روابط التذييل' })),
      el('div', { class: 'footer-bottom' },
        `© ${new Date().getFullYear()} حِبْر — مكتبتك من المانغا`));
    const app = document.getElementById('app');
    if (app && app.parentNode) app.parentNode.insertBefore(footer, app.nextSibling);
    else document.body.append(footer);
  }
  const linksBox = footer.querySelector('.footer-links');
  if (linksBox) {
    for (const [href, label] of footerLinks) {
      if (!linksBox.querySelector(`a[href="${href}"]`)) {
        linksBox.append(el('a', { href }, label));
      }
    }
  }
}

/* --------------------------------------------------------------------------
   Boot
   -------------------------------------------------------------------------- */

document.getElementById('nav-settings').addEventListener('click', openSettings);
document.getElementById('nav-account')?.addEventListener('click', () => { if (state.user) location.hash = '#/profile'; else openAuthModal('login'); });
document.getElementById('nav-logout')?.addEventListener('click', performLogout);
loadMe();
document.getElementById('nav-notifications')?.addEventListener('click', openNotifications);

// ---- notifications polling (server-side events + native/browser push) ----
setInterval(() => {
  if (document.visibilityState === 'visible') pollNotifications();
}, 20000);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') pollNotifications();
});
pollNotifications();
document.getElementById('nav-library').addEventListener('click', () => {
  // Returning to "library" via nav resets any active search.
  if (state.search.results !== null || state.search.loading || state.search.error) {
    state.search.seq += 1;
    state.search.q = '';
    state.search.loading = false;
    state.search.results = null;
    state.search.error = null;
    state.search.resultsQuery = '';
    const input = document.getElementById('search-input');
    if (input) input.value = '';
  }
});
window.addEventListener('hashchange', onRouteChange);

// ---- push notification click routed from the service worker ----
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', (event) => {
    const data = event.data || {};
    if (data.type !== 'hibr:navigate' || typeof data.url !== 'string') return;
    const hash = data.url.startsWith('#') ? data.url : '#/';
    if (location.hash === hash) {
      state.route = parseRoute();
      render();
    } else {
      location.hash = hash;
    }
  });
}

// ---- connectivity: toast + reader offline notice ----
window.addEventListener('offline', () => {
  toast('انقطع الاتصال بالإنترنت — الصفحات المحفوظة على جهازك ما تزال تعمل.', 'info');
  if (state.reader) updateReaderOfflineNotice(state.reader);
});
window.addEventListener('online', () => {
  toast('عاد الاتصال بالإنترنت ✓', 'success');
  if (state.reader) {
    state.reader.offlineOnly = false;
    updateReaderOfflineNotice(state.reader);
  }
  pollNotifications();
  syncPushSubscription();
});

// ---- PWA: service worker + install prompt ----
if ('serviceWorker' in navigator && !window.HIBR_NO_SW
    && (location.protocol === 'https:' || ['localhost', '127.0.0.1'].includes(location.hostname))) {
  window.addEventListener('load', () => {
    // Guarded: if /sw.js is absent (404) registration rejects and we carry on.
    navigator.serviceWorker.register('/sw.js', { scope: '/' })
      .catch(() => { /* offline shell is optional */ });
  });
}
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  state.installPrompt = e;
  document.getElementById('nav-install')?.classList.remove('hidden');
});
document.getElementById('nav-install')?.addEventListener('click', async () => {
  const evt = state.installPrompt;
  if (!evt) return;
  try { evt.prompt(); await evt.userChoice; } catch { /* */ }
  state.installPrompt = null;
  document.getElementById('nav-install')?.classList.add('hidden');
});
window.addEventListener('appinstalled', () => {
  document.getElementById('nav-install')?.classList.add('hidden');
  toast('ثُبّت حِبْر كتطبيق على جهازك.', 'success');
});

/* Prefetch section data on nav intent (touch/hover) so the tap feels instant. */
(function prefetchNav(){
  const map = { '#/discover': '/discover?page=1', '#/latest': '/latest-chapters?limit=40&offset=0', '#/rankings': '/rankings?period=weekly&limit=50', '#/': '/home' };
  document.addEventListener('pointerover', (e) => { const a = e.target.closest && e.target.closest('a[href^="#/"]'); const p = a && map[a.getAttribute('href')]; if (p && !hasCachedApi(p)) api(p).catch(() => {}); }, { passive: true });
  document.addEventListener('touchstart', (e) => { const a = e.target.closest && e.target.closest('a[href^="#/"]'); const p = a && map[a.getAttribute('href')]; if (p && !hasCachedApi(p)) api(p).catch(() => {}); }, { passive: true });
})();
initChrome();
state.route = parseRoute();
render();
