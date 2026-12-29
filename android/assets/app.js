'use strict';

/* ==========================================================================
   ط­ظگط¨ظ’ط± â€” Hibr frontend (vanilla SPA, RTL)
   ========================================================================== */

const API = (window.HIBR_API_BASE || '') + '/api';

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
  const ico = type === 'success' ? 'check' : type === 'error' ? 'alert' : 'info';
  const node = el('div', { class: `toast ${type}` }, icon(ico), el('span', {}, message));
  root.append(node);
  setTimeout(() => {
    node.classList.add('out');
    setTimeout(() => node.remove(), 280);
  }, type === 'error' ? 5600 : 3800);
}

async function api(path, { method = 'GET', body } = {}) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  let resp;
  try {
    resp = await fetch(API + path, init);
  } catch {
    throw new Error('طھط¹ط°ظ‘ط± ط§ظ„ط§طھطµط§ظ„ ط¨ط§ظ„ط®ط§ط¯ظ…. طھط£ظƒط¯ ظ…ظ† ط£ظ† طھط·ط¨ظٹظ‚ ط­ظگط¨ظ’ط± ظٹط¹ظ…ظ„.');
  }
  let data = null;
  try {
    data = await resp.json();
  } catch {
    /* non-json */
  }
  if (!resp.ok) {
    let msg = data && (data.detail || data.message);
    if (msg && typeof msg !== 'string') msg = JSON.stringify(msg);
    const err = new Error(msg || `ط®ط·ط£ ط؛ظٹط± ظ…طھظˆظ‚ط¹ (${resp.status})`);
    err.status = resp.status;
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

function displayTitle(m) {
  if (!m) return 'ط¨ط¯ظˆظ† ط¹ظ†ظˆط§ظ†';
  return (m.title && m.title.trim()) || m.title_ar || 'ط¨ط¯ظˆظ† ط¹ظ†ظˆط§ظ†';
}

function firstLetter(s) {
  const t = String(s || '').trim();
  return t ? Array.from(t)[0] : 'ط­';
}

const MANGA_STATUS = {
  ongoing: 'ظ…ط³طھظ…ط±ط©',
  completed: 'ظ…ظƒطھظ…ظ„ط©',
  hiatus: 'ظ…طھظˆظ‚ظپط© ظ…ط¤ظ‚طھظ‹ط§',
  cancelled: 'ظ…ظ„ط؛ط§ط©',
};

const LANG_LABEL = {
  ar: 'ط§ظ„ط¹ط±ط¨ظٹط©',
  en: 'ط§ظ„ط¥ظ†ط¬ظ„ظٹط²ظٹط©',
  ja: 'ط§ظ„ظٹط§ط¨ط§ظ†ظٹط©',
  ko: 'ط§ظ„ظƒظˆط±ظٹط©',
  zh: 'ط§ظ„طµظٹظ†ظٹط©',
};

function langLabel(code) {
  return LANG_LABEL[code] || (code ? String(code).toUpperCase() : 'â€”');
}

function coverNode(manga) {
  const title = displayTitle(manga);
  const fallback = () => el('div', { class: 'cover-fallback', 'aria-hidden': 'true' }, firstLetter(manga.title_ar || title));
  const src = manga.cover_url || manga.cover_remote;
  if (!src) return fallback();
  const img = el('img', {
    src,
    alt: `ط؛ظ„ط§ظپ ${title}`,
    loading: 'lazy',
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
  if (v < 1024) return `${v} ط¨ط§ظٹطھ`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} ظƒ.ط¨`;
  if (v < 1024 * 1024 * 1024) return `${(v / (1024 * 1024)).toFixed(1)} ظ….ط¨`;
  return `${(v / (1024 * 1024 * 1024)).toFixed(2)} ط؛.ط¨`;
}

function notifyUser(title, body) {
  try {
    if ('Notification' in window && Notification.permission === 'granted') {
      new Notification(title, { body, icon: '/icon-192.png', lang: 'ar', dir: 'rtl' });
    }
  } catch {
    /* notifications are best-effort */
  }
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
  queued: 'ظپظٹ ط§ظ„ط§ظ†طھط¸ط§ط±',
  running: 'ظ‚ظٹط¯ ط§ظ„طھظ†ظپظٹط°',
  done: 'ط§ظƒطھظ…ظ„',
  failed: 'ظپط´ظ„',
  cancelled: 'ط£ظڈظ„ط؛ظٹ',
  paused: 'ظ…ظˆظ‚ظˆظپ ظ…ط¤ظ‚طھظ‹ط§',
};

function modalHeader(title, subtitle) {
  return el('div', { class: 'modal-head' },
    el('div', {},
      el('h2', { class: 'modal-title' }, title),
      subtitle ? el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, subtitle) : null
    ),
    el('button', { class: 'modal-close', type: 'button', 'aria-label': 'ط¥ط؛ظ„ط§ظ‚', onclick: closeModal }, icon('x'))
  );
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
  search: { q: '', loading: false, results: null, error: null, adding: {}, seq: 0 },
  detail: null,
  detailPollTimer: null,
  reader: null,
  settings: null,
  modalKeyHandler: null,
  installPrompt: null,
};

function parseRoute() {
  const raw = (location.hash || '').replace(/^#/, '') || '/';
  const path = raw.split('?')[0];
  const parts = path.split('/').filter(Boolean);
  if (parts[0] === 'manga' && parts[1]) return { name: 'manga', id: decodeURIComponent(parts[1]) };
  if (parts[0] === 'read' && parts[1]) return { name: 'read', chapterId: Number(parts[1]) };
  return { name: 'library' };
}

function updateNav() {
  const lib = document.getElementById('nav-library');
  if (lib) lib.classList.toggle('active', state.route.name === 'library');
}

async function onRouteChange() {
  state.route = parseRoute();
  window.scrollTo(0, 0);
  closeModal();
  render();
}

function render() {
  clearTimeout(state.library.pollTimer);
  clearTimeout(state.detailPollTimer);
  if (state.reader) teardownReader();
  document.querySelectorAll('.reader-root').forEach((n) => n.remove());
  document.body.style.overflow = '';
  const app = document.getElementById('app');
  app.replaceChildren();
  updateNav();
  const { name } = state.route;
  if (name === 'manga') renderDetailView();
  else if (name === 'read') renderReaderView();
  else renderLibraryView();
}

/* --------------------------------------------------------------------------
   Library view
   -------------------------------------------------------------------------- */

function renderLibraryView() {
  document.title = 'ط­ظگط¨ظ’ط± â€” ظ…ظƒطھط¨طھظƒ ظ…ظ† ط§ظ„ظ…ط§ظ†ط؛ط§';
  const app = document.getElementById('app');
  const region = el('div', { id: 'library-region' });
  const view = el('div', { class: 'view' }, renderHero(), region);
  app.append(view);
  renderLibraryRegion();
  loadLibrary();
}

function renderHero() {
  const input = el('input', {
    type: 'search',
    id: 'search-input',
    placeholder: 'ط§ط¨ط­ط« ط¹ظ† ظ…ط§ظ†ط؛ط§ ط¨ط§ظ„ط¹ظ†ظˆط§ظ†â€¦ (ظ…ط«ط§ظ„: One Piece)',
    autocomplete: 'off',
    'aria-label': 'ط¨ط­ط« ط¹ظ† ظ…ط§ظ†ط؛ط§',
    value: state.search.q || '',
    onkeydown: (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        doSearch(input.value);
      }
    },
  });
  const searchBtn = el('button', { class: 'btn btn-primary btn-lg', type: 'button', 'aria-label': 'ط§ط¨ط­ط«', onclick: () => doSearch(input.value) }, icon('search'), el('span', {}, 'ط§ط¨ط­ط«'));
  const quick = ['One Piece', 'Solo Leveling', 'Berserk', 'Jujutsu Kaisen', 'Fullmetal Alchemist'].map((q) =>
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
    el('div', { class: 'hero-eyebrow' }, 'ظ‚ط§ط±ط¦ ظ…ط§ظ†ط؛ط§ ط¹ط±ط¨ظٹ آ· ظٹط¹ظ…ظ„ ظ…ط­ظ„ظٹظ‹ط§'),
    el('h1', { class: 'hero-title' }, 'ظ…ظƒطھط¨طھظƒ ظ…ظ† ط§ظ„ظ…ط§ظ†ط؛ط§طŒ ', el('em', {}, 'طھظڈطھط±ط¬ظ… ط¥ظ„ظٹظƒ'), ' طھظ„ظ‚ط§ط¦ظٹظ‹ط§.'),
    el('p', { class: 'hero-sub' }, 'ط£ط¶ظپ ط£ظٹ ظ…ط§ظ†ط؛ط§ ظ…ظ† MangaDex ظˆط§طھط±ظƒ ط§ظ„ط¨ط§ظ‚ظٹ ط¹ظ„ظٹظ†ط§: ظ†ط±ط§ظ‚ط¨ ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط©طŒ ظ†طھط±ط¬ظ… ط§ظ„ط­ظˆط§ط± ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط© ط¯ط§ط®ظ„ ط§ظ„ظپظ‚ط§ط¹ط§طھطŒ ظˆظ†ط¶ط¹ظ‡ط§ ط¬ط§ظ‡ط²ط© ظ„ظ„ظ‚ط±ط§ط،ط©.'),
    el('div', { class: 'searchbox' }, icon('search', 'search-ico'), input, searchBtn),
    el('div', { class: 'quick-row' }, el('span', {}, 'ط¬ط±ظ‘ط¨:'), quick),
    el('div', { class: 'hero-seal', 'aria-hidden': 'true' }, 'ط­ظگط¨ظ’ط±')
  );
}

async function doSearch(q) {
  const seq = ++state.search.seq;
  state.search.q = String(q || '').trim();
  state.search.loading = true;
  state.search.error = null;
  state.search.results = null;
  state.search.resultsQuery = state.search.q;
  renderLibraryRegion();
  try {
    const d = await api('/search?q=' + encodeURIComponent(state.search.q));
    if (seq !== state.search.seq) return;
    state.search.results = d.results || [];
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
        notifyUser(`ظپطµظˆظ„ ط¬ط¯ظٹط¯ط© ظپظٹ آ«${label}آ»`, `ظ†ط²ظ„ ${item.new_count - old.new_count} ظپطµظ„ظ‹ط§ ط¬ط¯ظٹط¯ظ‹ط§.`);
      }
      if ((old.translating_count || 0) > 0 && (item.translating_count || 0) === 0) {
        if ((item.failed_count || 0) > (old.failed_count || 0)) {
          notifyUser(`طھط¹ط°ظ‘ط±طھ ط§ظ„طھط±ط¬ظ…ط© ظپظٹ آ«${label}آ»`, 'ط§ظپطھط­ طµظپط­ط© ط§ظ„ظ…ط§ظ†ط؛ط§ ظ„ظ…ط±ط§ط¬ط¹ط© ط§ظ„ظپطµظ„ ظˆط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©.');
        } else {
          notifyUser(`ط§ظƒطھظ…ظ„طھ ط§ظ„طھط±ط¬ظ…ط© ظپظٹ آ«${label}آ»`, old.translating_number ? `ط§ظ„ظپطµظ„ ${old.translating_number} ط¬ط§ظ‡ط² ظ„ظ„ظ‚ط±ط§ط،ط©.` : 'ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© ط¬ط§ظ‡ط²ط© ظ„ظ„ظ‚ط±ط§ط،ط©.');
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

function renderLibraryRegion() {
  const region = document.getElementById('library-region');
  if (!region) return;
  region.replaceChildren();
  const s = state.search;
  if (s.loading || s.results !== null || s.error) {
    region.append(renderSearchSection());
    return;
  }
  region.append(renderLibrarySection());
}

function renderSearchSection() {
  const s = state.search;
  const wrap = el('section', {});
  const head = el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, s.loading ? 'ط¬ط§ط±ظچ ط§ظ„ط¨ط­ط«â€¦' : `ظ†طھط§ط¦ط¬ ط§ظ„ط¨ط­ط«${s.resultsQuery ? ` ط¹ظ† آ«${s.resultsQuery}آ»` : ''}`,
      !s.loading && s.results ? el('span', { class: 'section-count' }, `${s.results.length} ظ†طھظٹط¬ط©`) : null),
    el('div', { class: 'section-actions' },
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: clearSearch }, icon('arrow-right'), 'ط§ظ„ط¹ظˆط¯ط© ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط©'))
  );
  wrap.append(head);

  if (s.loading) {
    wrap.append(el('div', { class: 'manga-grid' }, Array.from({ length: 6 }, () =>
      el('div', {}, el('div', { class: 'skeleton skeleton-cover' }), el('div', { class: 'skeleton skeleton-line', style: { width: '82%' } }), el('div', { class: 'skeleton skeleton-line', style: { width: '52%' } }))
    )));
    return wrap;
  }
  if (s.error) {
    wrap.append(el('div', { class: 'error-box' }, icon('alert'), el('div', {}, `ظپط´ظ„ ط§ظ„ط¨ط­ط«: ${s.error}`),
      el('button', { class: 'btn btn-sm', type: 'button', style: { marginInlineStart: 'auto' }, onclick: () => doSearch(s.q) }, icon('sync'), 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©')));
    return wrap;
  }
  const results = s.results || [];
  if (!results.length) {
    wrap.append(el('div', { class: 'empty' }, el('div', { class: 'empty-art' }, 'طں'), el('h3', {}, 'ظ„ط§ طھظˆط¬ط¯ ظ†طھط§ط¦ط¬'), el('p', {}, 'ط¬ط±ظ‘ط¨ ظƒطھط§ط¨ط© ط¬ط²ط، ظ…ظ† ط§ظ„ط¹ظ†ظˆط§ظ† ط£ظˆ ط§ظ„ط§ط³ظ… ط¨ط§ظ„ط¥ظ†ط¬ظ„ظٹط²ظٹط©.')));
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
  const cover = el('div', { class: 'cover-wrap' }, coverNode(item),
    inLib ? el('span', { class: 'badge' }, icon('check'), 'ظپظٹ ط§ظ„ظ…ظƒطھط¨ط©') : null);

  let action;
  if (inLib) {
    action = el('a', { class: 'btn btn-dark btn-sm', href: `#/manga/${encodeURIComponent(item.id)}`, onclick: (e) => e.stopPropagation() }, icon('book'), 'ظپطھط­ ط§ظ„طµظپط­ط©');
  } else {
    action = el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      disabled: adding,
      onclick: (e) => {
        e.stopPropagation();
        addManga(item);
      },
    }, adding ? el('div', { class: 'spinner', style: { width: '15px', height: '15px', borderWidth: '2px' } }) : icon('plus'), adding ? 'ط¬ط§ط±ظچ ط§ظ„ط¥ط¶ط§ظپط©â€¦' : 'ط£ط¶ظپ ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط©');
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
    el('p', { class: 'result-desc' }, (item.description || '').replace(/\s+/g, ' ').trim() || 'ظ„ط§ ظٹظˆط¬ط¯ ظˆطµظپ ظ…طھط§ط­.'),
    el('div', { class: 'result-actions' }, action)
  );
  return card;
}

async function addManga(item) {
  if (state.search.adding[item.id]) return;
  state.search.adding[item.id] = true;
  renderLibraryRegion();
  try {
    const detail = await api('/library', { method: 'POST', body: { manga_id: item.id } });
    item.in_library = true;
    const added = detail.sync_result && detail.sync_result.added;
    toast(added ? `ط£ظڈط¶ظٹظپطھ آ«${displayTitle(detail)}آ» ظ…ط¹ ${added} ظپطµظ„ظ‹ط§ ط¥ظ„ظ‰ ظ…ظƒطھط¨طھظƒ.` : `ط£ظڈط¶ظٹظپطھ آ«${displayTitle(detail)}آ» ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط©.`, 'success');
    delete state.search.adding[item.id];
    loadLibrary();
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
      title: `ظ…طھط§ط¨ط¹ط© ظ‚ط±ط§ط،ط© ${displayTitle(it)}`,
    },
      el('div', { class: 'continue-cover' }, coverNode(it)),
      el('div', { class: 'continue-info' },
        el('div', { class: 'continue-manga' }, displayTitle(it)),
        el('div', { class: 'continue-chapter' }, `ط§ظ„ظپطµظ„ ${it.number}${it.read ? ' آ· ط£ظڈظƒظ…ظ„ ط§ظ„ظ‚ط±ط§ط،ط©' : ''}`),
        progressBar(pct),
        el('div', { class: 'continue-meta' }, it.read ? 'ط£ط¹ط¯ ط§ظ„ظ‚ط±ط§ط،ط© ظ…ظ† ط§ظ„ط¨ط¯ط§ظٹط©' : `طھط§ط¨ط¹ ظ…ظ† ط§ظ„طµظپط­ط© ${current} ظ…ظ† ${total}`)
      )
    ));
  }
  return el('div', { class: 'continue-section' },
    el('h3', { class: 'subhead' }, icon('book'), 'ظ…طھط§ط¨ط¹ط© ط§ظ„ظ‚ط±ط§ط،ط©'),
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
      el('div', { class: 'empty-art' }, 'طں'),
      el('h3', {}, 'ظ„ط§ طھظˆط¬ط¯ ظ†طھط§ط¦ط¬ ط¯ط§ط®ظ„ ط§ظ„ظ…ظƒطھط¨ط©'),
      el('p', {}, 'ط¬ط±ظ‘ط¨ طھط¹ط¯ظٹظ„ ظƒظ„ظ…ط© ط§ظ„طھطµظپظٹط© ط£ظˆ ط¥ظ„ط؛ط§ط، ط§ظ„ظپظ„ط§طھط±.')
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
    if (item.new_count > 0) cover.append(el('span', { class: 'badge' }, `+${item.new_count} ط¬ط¯ظٹط¯`));
    if (item.translating) {
      cover.append(el('div', { class: 'cover-progress' },
        el('span', {}, item.translating.status === 'queued' ? `ط§ظ„ظپطµظ„ ${item.translating.number} ظپظٹ ط§ظ„ط§ظ†طھط¸ط§ط±` : `ط¬ط§ط±ظچ طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„ ${item.translating.number}â€¦ ${item.translating.progress || 0}%`),
        progressBar(item.translating.progress)
      ));
    }
    cover.append(el('button', {
      class: 'card-del',
      type: 'button',
      title: 'ط¥ط²ط§ظ„ط© ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©',
      'aria-label': `ط¥ط²ط§ظ„ط© ${displayTitle(item)} ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©`,
      onclick: (e) => {
        e.stopPropagation();
        removeManga(item);
      },
    }, icon('trash')));

    const latest = item.latest_chapter;
    const meta = [];
    if (latest) meta.push(`ط¢ط®ط± ظپطµظ„ ${latest.number}`);
    if (item.chapters_count) meta.push(`${item.chapters_count} ظپطµظ„ظ‹ط§`);
    if (item.failed_count > 0) meta.push(`${item.failed_count} ظپط´ظ„`);
    card.append(cover,
      el('div', { class: 'manga-title', title: displayTitle(item) }, displayTitle(item)),
      el('div', { class: 'manga-meta' }, meta.flatMap((m, i) => (i ? [el('span', { class: 'dot' }), m] : [m])))
    );
    if (item.chapters_count) {
      const pct = Math.round(100 * (item.chapters_read || 0) / item.chapters_count);
      card.append(el('div', { class: 'card-progress' },
        progressBar(pct),
        el('span', {}, `ظ‚ظڈط±ط¦ ${item.chapters_read || 0} ظ…ظ† ${item.chapters_count}`)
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

  const head = el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, 'ظ…ظƒطھط¨طھظƒ', items.length ? el('span', { class: 'section-count' }, `${items.length} ط¹ظ…ظ„`) : null),
    el('div', { class: 'section-actions' },
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => { state.library.items = state.library.items || []; loadLibrary(); } }, icon('sync'), 'طھط­ط¯ظٹط«')));
  section.append(head);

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
      el('div', { class: 'empty-art' }, 'ط­'),
      el('h3', {}, 'ظ…ظƒطھط¨طھظƒ ظپط§ط±ط؛ط© ط¨ط¹ط¯'),
      el('p', {}, 'ط§ط¨ط­ط« ظپظٹ ط§ظ„ط£ط¹ظ„ظ‰ ط¹ظ† ظ…ط§ظ†ط؛ط§ ظˆط£ط¶ظپظ‡ط§طŒ ظˆط³ظ†طھظˆظ„ظ‰ ظ†ط­ظ† ظ…طھط§ط¨ط¹ط© ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© ظˆطھط±ط¬ظ…طھظ‡ط§ ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط© طھظ„ظ‚ط§ط¦ظٹظ‹ط§.')
    ));
    return section;
  }

  const active = items.find((i) => i.translating);
  if (active) {
    const percent = Math.max(0, Math.min(100, Number(active.translating.progress) || 0));
    section.append(el('div', { class: 'activity-strip' },
      el('span', { class: 'pulse' }),
      el('span', {}, `ط¬ط§ط±ظچ طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„ ${active.translating.number} ظ…ظ† آ«${displayTitle(active)}آ»`),
      progressBar(percent),
      el('span', { style: { fontWeight: 700, direction: 'ltr' } }, `${percent}%`)
    ));
  }

  const continueSection = renderContinueSection(state.library.continueItems);
  if (continueSection) section.append(continueSection);

  // ---- folder toolbar: search, filters, sort ----
  const wrap = el('div', { id: 'library-grid-wrap' }, renderLibraryGrid(items));
  const refreshGrid = () => {
    const node = document.getElementById('library-grid-wrap');
    if (node) node.replaceChildren(renderLibraryGrid(state.library.items || []));
  };
  const queryInput = el('input', {
    type: 'search',
    class: 'library-search',
    placeholder: 'ط§ط¨ط­ط« ط¯ط§ط®ظ„ ظ…ظƒطھط¨طھظƒâ€¦',
    'aria-label': 'ط¨ط­ط« ط¯ط§ط®ظ„ ط§ظ„ظ…ظƒطھط¨ط©',
    value: state.library.query || '',
    oninput: (e) => {
      state.library.query = e.target.value;
      refreshGrid();
    },
  });
  const sortSelect = el('select', {
    class: 'library-sort',
    'aria-label': 'طھط±طھظٹط¨ ط§ظ„ظ…ظƒطھط¨ط©',
    onchange: (e) => {
      state.library.sortBy = e.target.value;
      try { localStorage.setItem('hibr.sort', state.library.sortBy); } catch { /* */ }
      refreshGrid();
    },
  }, [
    ['recent', 'ط§ظ„ط£ط­ط¯ط« ط¥ط¶ط§ظپط©'],
    ['title', 'ط£ط¨ط¬ط¯ظٹظ‹ط§'],
    ['progress', 'ط§ظ„ط£ظƒط«ط± ظ‚ط±ط§ط،ط©'],
    ['chapters', 'ط§ظ„ط£ظƒط«ط± ظپطµظˆظ„ظ‹ط§'],
    ['new', 'ط§ظ„ط£ظƒط«ط± ط¬ط¯ظٹط¯ظ‹ط§'],
  ].map(([val, label]) => el('option', { value: val, selected: state.library.sortBy === val }, label)));
  const filters = [
    ['all', 'ط§ظ„ظƒظ„'],
    ['unread', 'ط؛ظٹط± ظ…ظ‚ط±ظˆط،ط©'],
    ['new', 'ط¨ظ‡ط§ ط¬ط¯ظٹط¯'],
    ['translating', 'ظ‚ظٹط¯ ط§ظ„طھط±ط¬ظ…ط©'],
    ['failed', 'ط¨ظ‡ط§ ظپط´ظ„'],
  ];
  const chipRow = el('div', { class: 'filter-chips' }, filters.map(([key, label]) =>
    el('button', {
      type: 'button',
      class: 'filter-chip' + (state.library.filter === key ? ' active' : ''),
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
  const ok = window.confirm(`ط¥ط²ط§ظ„ط© آ«${displayTitle(item)}آ» ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©طں\nط³طھظڈط­ط°ظپ ط§ظ„ظپطµظˆظ„ ط§ظ„ظ…ط­ظ…ظ‘ظ„ط© ظˆط§ظ„طھط±ط¬ظ…ط§طھ ط§ظ„ظ…ط®ط²ظ†ط© ظ„ظ‡ط§.`);
  if (!ok) return;
  try {
    await api('/library/' + encodeURIComponent(item.id), { method: 'DELETE' });
    toast('ط£ظڈط²ظٹظ„طھ ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©.', 'success');
    state.library.items = (state.library.items || []).filter((i) => i.id !== item.id);
    renderLibraryRegion();
    loadLibrary();
  } catch (e) {
    toast(e.message, 'error');
  }
}

/* --------------------------------------------------------------------------
   Manga detail view
   -------------------------------------------------------------------------- */

async function renderDetailView() {
  document.title = 'ط­ظگط¨ظ’ط± â€” طھظپط§طµظٹظ„ ط§ظ„ظ…ط§ظ†ط؛ط§';
  const app = document.getElementById('app');
  const id = state.route.id;
  const back = el('div', { class: 'detail-top' }, el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'ط§ظ„ظ…ظƒطھط¨ط©'));
  app.replaceChildren(el('div', { class: 'view' }, back, el('div', { class: 'loading-block' }, el('div', { class: 'spinner' }), 'ط¬ط§ط±ظچ طھط­ظ…ظٹظ„ ط§ظ„ظ…ط§ظ†ط؛ط§â€¦')));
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
  document.title = `${displayTitle(d)} â€” ط­ظگط¨ظ’ط±`;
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
    el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'ط§ظ„ظ…ظƒطھط¨ط©'),
    el('span', { class: 'chip chip-soft' }, d.last_checked_at ? `ط¢ط®ط± ظپط­طµ: ${fmtDate(d.last_checked_at)}` : 'ظ„ظ… ظٹظڈظپط­طµ ط¨ط¹ط¯')
  ));

  // ---- hero ----
  const chips = [];
  if (d.year) chips.push(el('span', { class: 'chip chip-lang' }, d.year));
  if (d.status) chips.push(el('span', { class: 'chip chip-lang' }, MANGA_STATUS[d.status] || d.status));
  (d.tags || []).slice(0, 6).forEach((t) => chips.push(el('span', { class: 'chip chip-soft' }, t)));

  const desc = d.description ? String(d.description).trim() : '';
  let descNode = null;
  if (desc) {
    descNode = el('p', { class: 'detail-desc clamped' }, desc);
    if (desc.length > 260) {
      const toggle = el('button', { class: 'btn btn-ghost btn-sm', type: 'button', style: { padding: '2px 8px', marginTop: '4px' } }, 'ظ‚ط±ط§ط،ط© ط§ظ„ظ…ط²ظٹط¯');
      toggle.addEventListener('click', () => {
        const clamped = descNode.classList.toggle('clamped');
        toggle.textContent = clamped ? 'ظ‚ط±ط§ط،ط© ط§ظ„ظ…ط²ظٹط¯' : 'ط£ظ‚ظ„';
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
      toast(autoSwitch.checked ? 'ط³طھظڈطھط±ط¬ظ… ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© طھظ„ظ‚ط§ط¦ظٹظ‹ط§.' : 'ط£ظڈظˆظ‚ظپطھ ط§ظ„طھط±ط¬ظ…ط© ط§ظ„طھظ„ظ‚ط§ط¦ظٹط© ظ„ظ‡ط°ظ‡ ط§ظ„ظ…ط§ظ†ط؛ط§.', 'success');
    } catch (e) {
      autoSwitch.checked = !autoSwitch.checked;
      toast(e.message, 'error');
    }
    autoSwitch.disabled = false;
  });

  const syncBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => syncNow(syncBtn) }, icon('sync'), 'ظ…ط²ط§ظ…ظ†ط© ط§ظ„ط¢ظ†');
  const delBtn = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button', onclick: () => removeFromDetail(d) }, icon('trash'), 'ط¥ط²ط§ظ„ط©');
  const untranslated = Number(d.stats.untranslated) || 0;
  const bulkBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'ط¥ط¶ط§ظپط© ظƒظ„ ط§ظ„ظپطµظˆظ„ ط؛ظٹط± ط§ظ„ظ…طھط±ط¬ظ…ط© ط¥ظ„ظ‰ ظ‚ط§ط¦ظ…ط© ط§ظ„طھط±ط¬ظ…ط© (ط¨ط£ظˆظ„ظˆظٹط© ط®ظ„ظپظٹط©)',
    disabled: untranslated === 0,
    onclick: () => bulkTranslate(d),
  }, icon('translate'), untranslated ? `طھط±ط¬ظ…ط© ط؛ظٹط± ط§ظ„ظ…طھط±ط¬ظ… (${untranslated})` : 'ظƒظ„ ط§ظ„ظپطµظˆظ„ ظ…طھط±ط¬ظ…ط©');
  const moreBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'ط¬ظ„ط¨ ظپطµظˆظ„ ط£ظ‚ط¯ظ… ظ…ظ† ط®ط§ط±ط¬ ط¢ط®ط± 100 ظپطµظ„ ط¹ظ„ظ‰ MangaDex (ط¨ظ„ط§ طھط±ط¬ظ…ط© طھظ„ظ‚ط§ط¦ظٹط©)',
    onclick: () => loadMoreChapters(d, moreBtn),
  }, icon('download'), 'ط¬ظ„ط¨ ظپطµظˆظ„ ط£ظ‚ط¯ظ…');
  const glossaryBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'ظ‚ط§ظ…ظˆط³ ط§ظ„ط£ط³ظ…ط§ط، ظˆط§ظ„ظ…طµط·ظ„ط­ط§طھ ط§ظ„ط®ط§طµ ط¨ظ‡ط°ظ‡ ط§ظ„ظ…ط§ظ†ط؛ط§',
    onclick: () => openGlossary(d),
  }, icon('glossary'), 'ظ‚ط§ظ…ظˆط³ ط§ظ„طھط±ط¬ظ…ط©');
  const rerenderBtn = el('button', {
    class: 'btn btn-ghost btn-sm',
    type: 'button',
    title: 'ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„طµظپط­ط§طھ ط§ظ„ظ…طھط±ط¬ظ…ط© ط¨ط§ظ„ط®ط· ظˆط¥ط¹ط¯ط§ط¯ط§طھ ط§ظ„ط·ط¨ط§ط¹ط© ط§ظ„ط­ط§ظ„ظٹط© ط¯ظˆظ† ط¥ط¹ط§ط¯ط© طھط±ط¬ظ…ط©',
    onclick: () => rerenderManga(d, rerenderBtn),
  }, icon('palette'), 'ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„ظ…طھط±ط¬ظ…');

  const hero = el('section', { class: 'detail-hero' },
    el('div', { class: 'detail-backdrop', style: d.cover_url ? { backgroundImage: `url("${d.cover_url}")` } : {} }),
    el('div', { class: 'detail-hero-inner' },
      el('div', { class: 'detail-cover' }, coverNode(d)),
      el('div', { class: 'detail-info' },
        el('h1', { class: 'detail-title' }, displayTitle(d)),
        d.title_ar && d.title_ar !== d.title ? el('p', { class: 'detail-alt' }, d.title_ar) : null,
        chips.length ? el('div', { class: 'detail-chips' }, chips) : null,
        descNode,
        el('div', { class: 'detail-stats' },
          el('span', { class: 'stat' }, el('b', {}, String(d.stats.total)), 'ظپطµظ„ظ‹ط§'),
          el('span', { class: 'stat' }, el('b', {}, String(d.stats.translated)), 'ط¬ط§ظ‡ط² ظ„ظ„ظ‚ط±ط§ط،ط©'),
          d.stats.new > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.new)), 'ط¬ط¯ظٹط¯') : null,
          d.stats.translating > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.translating)), 'ظ‚ظٹط¯ ط§ظ„طھط±ط¬ظ…ط©') : null
        ),
        el('div', { class: 'detail-actions' },
          syncBtn,
          bulkBtn,
          moreBtn,
          glossaryBtn,
          rerenderBtn,
          el('label', { class: 'switch', title: 'طھط±ط¬ظ…ط© ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ط¹ظ†ط¯ ظ†ط²ظˆظ„ظ‡ط§' }, autoSwitch, el('span', { class: 'switch-track' }), el('span', {}, 'طھط±ط¬ظ…ط© طھظ„ظ‚ط§ط¦ظٹط© ظ„ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط©')),
          delBtn
        ),
        d.last_error ? el('div', { class: 'detail-errors' }, el('div', { class: 'error-box warn' }, icon('alert'), el('div', {}, `طھط¹ط°ظ‘ط± ط¢ط®ط± ظپط­طµ: ${d.last_error}`))) : null
      )
    )
  );
  view.append(hero);

  // ---- chapters ----
  const chapters = d.chapters || [];
  const head = el('div', { class: 'section-head' },
    el('h2', { class: 'section-title' }, 'ط§ظ„ظپطµظˆظ„', el('span', { class: 'section-count' }, `${chapters.length} ظپطµظ„ظ‹ط§`)),
    el('div', { class: 'section-actions' }, el('span', { class: 'chip chip-soft' }, icon('clock'), 'ظ†ظپط­طµ ط§ظ„ظ…طµط¯ط± طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ظƒظ„ ط¨ط¶ط¹ ط¯ظ‚ط§ط¦ظ‚'))
  );
  view.append(head);

  if (!chapters.length) {
    view.append(el('div', { class: 'empty' },
      el('div', { class: 'empty-art' }, 'â€¦'),
      el('h3', {}, 'ظ„ط§ طھظˆط¬ط¯ ظپطµظˆظ„ ظ…طھط§ط­ط© ط¨ط¹ط¯'),
      el('p', {}, 'ظ„ظ… ظ†ط¬ط¯ ظپطµظˆظ„ظ‹ط§ ظ…طھط±ط¬ظ…ط© ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط© ط£ظˆ ط§ظ„ط¥ظ†ط¬ظ„ظٹط²ظٹط© ظ„ظ‡ط°ط§ ط§ظ„ط¹ظ…ظ„ ط¹ظ„ظ‰ MangaDex. ط§ط¶ط؛ط· آ«ظ…ط²ط§ظ…ظ†ط© ط§ظ„ط¢ظ†آ» ظ„ط§ط­ظ‚ظ‹ط§ ظ„ظ„طھط­ظ‚ظ‚ ظ…ط¬ط¯ط¯ظ‹ط§.')
    ));
    return view;
  }

  const list = el('div', { class: 'chapter-list' });
  for (const ch of chapters) list.append(buildChapterRow(ch, d));
  view.append(list);

  view.append(el('p', { class: 'modal-note', style: { marginTop: '18px', textAlign: 'center' } },
    'طھظڈط¬ظ„ط¨ ط§ظ„ظپطµظˆظ„ ظ…ظ† MangaDex ظˆطھظڈطھط±ط¬ظ… ط¢ظ„ظٹظ‹ط§ط› ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط¢ظ„ظٹط© ظ‚ط¯ طھط®ط·ط¦ ظپظٹ ط¨ط¹ط¶ ط§ظ„ط¬ظ…ظ„. ط§ط¶ط؛ط· ط¹ظ„ظ‰ ط£ظٹ ظپطµظ„ ظ„ظ‚ط±ط§ط،طھظ‡.'));
  return view;
}

function chapterStatusChip(ch) {
  if (ch.status === 'queued' || ch.status === 'translating') {
    const pct = ch.job ? ch.job.progress || 0 : 0;
    return el('div', { class: 'ch-progress' },
      ch.job && ch.job.status === 'running' ? el('div', { class: 'spinner', style: { width: '15px', height: '15px', borderWidth: '2px' } }) : icon('clock'),
      el('span', {}, ch.job && ch.job.status === 'running' ? `ط¬ط§ط±ظچ ط§ظ„طھط±ط¬ظ…ط© ${pct}%` : 'ظپظٹ ط§ظ„ط§ظ†طھط¸ط§ط±â€¦'),
      progressBar(pct)
    );
  }
  if (ch.status === 'paused') return el('span', { class: 'chip chip-soft' }, icon('pause'), 'ظ…ظˆظ‚ظˆظپ ظ…ط¤ظ‚طھظ‹ط§');
  if (ch.status === 'ignored') return el('span', { class: 'chip chip-soft' }, 'طھظ… طھط¬ط§ظ‡ظ„ظ‡');
  if (ch.status === 'failed') return el('span', { class: 'chip chip-failed' }, icon('alert'), 'ظپط´ظ„طھ ط§ظ„طھط±ط¬ظ…ط©');
  if (ch.is_translated) return el('span', { class: 'chip chip-ready' }, icon('check'), ch.language === 'ar' ? 'ط¹ط±ط¨ظٹ ط¬ط§ظ‡ط²' : 'ظ…طھط±ط¬ظ… ظˆط¬ط§ظ‡ط²');
  return el('span', { class: 'chip chip-soft' }, 'ط؛ظٹط± ظ…طھط±ط¬ظ…');
}

function buildChapterRow(ch, d) {
  const busy = ch.status === 'queued' || ch.status === 'translating';
  const row = el('div', {
    class: 'chapter-row' + (ch.read ? ' is-read' : ''),
    role: 'link',
    tabindex: '0',
    'aria-label': `ط§ظ„ظپطµظ„ ${ch.number}`,
    onclick: () => openReader(ch.id),
    onkeydown: (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openReader(ch.id);
      }
    },
  });

  const meta = [el('span', {}, `${ch.pages_count} طµظپط­ط©`), el('span', {}, langLabel(ch.language))];
  if (ch.group_name) meta.push(el('span', {}, ch.group_name));
  if (ch.publish_at) meta.push(el('span', {}, fmtDate(ch.publish_at)));
  if (ch.downloaded) meta.push(el('span', { style: { color: 'var(--teal)', fontWeight: 600 } }, 'ظ…ط­ظپظˆط¸ ط¯ظˆظ† ط§طھطµط§ظ„'));
  if (ch.read) meta.push(el('span', { style: { color: 'var(--teal)', fontWeight: 600 } }, 'ظ…ظ‚ط±ظˆط،'));

  const titleRow = el('div', { class: 'ch-title' },
    ch.is_new ? el('span', { class: 'ch-new-dot', title: 'ط¬ط¯ظٹط¯' }) : null,
    ch.title ? `${ch.title}` : 'ط¨ط¯ظˆظ† ط¹ظ†ظˆط§ظ†'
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
  }, icon('book'), ch.read ? 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ‚ط±ط§ط،ط©' : 'ط§ظ‚ط±ط£');
  actions.append(readBtn);

  const stop = (e) => e.stopPropagation();
  if (busy) {
    actions.append(el('button', {
      class: 'btn btn-ghost btn-sm',
      type: 'button',
      title: 'ط¥ظٹظ‚ط§ظپ ط§ظ„طھط±ط¬ظ…ط© ظ…ط¤ظ‚طھظ‹ط§',
      'aria-label': 'ط¥ظٹظ‚ط§ظپ ظ…ط¤ظ‚طھ',
      onclick: (e) => { stop(e); chapterAction(ch, 'pause', 'ط£ظڈظˆظ‚ظپطھ ط§ظ„طھط±ط¬ظ…ط© ظ…ط¤ظ‚طھظ‹ط§.'); },
    }, icon('pause')));
    actions.append(el('button', {
      class: 'btn btn-danger-ghost btn-sm',
      type: 'button',
      title: 'ط¥ظ„ط؛ط§ط، ط§ظ„طھط±ط¬ظ…ط©',
      'aria-label': 'ط¥ظ„ط؛ط§ط، ط§ظ„طھط±ط¬ظ…ط©',
      onclick: (e) => { stop(e); chapterAction(ch, 'cancel', 'ط£ظڈظ„ط؛ظٹطھ ط§ظ„طھط±ط¬ظ…ط©.'); },
    }, icon('stop')));
  } else if (ch.status === 'paused') {
    actions.append(el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      title: 'ط§ط³طھط¦ظ†ط§ظپ ط§ظ„طھط±ط¬ظ…ط©',
      onclick: (e) => { stop(e); chapterAction(ch, 'resume', 'ط§ط³طھظڈط¦ظ†ظپطھ ط§ظ„طھط±ط¬ظ…ط©.'); },
    }, icon('play'), 'ط§ط³طھط¦ظ†ط§ظپ'));
    actions.append(el('button', {
      class: 'btn btn-danger-ghost btn-sm',
      type: 'button',
      title: 'ط¥ظ„ط؛ط§ط، ط§ظ„طھط±ط¬ظ…ط©',
      'aria-label': 'ط¥ظ„ط؛ط§ط، ط§ظ„طھط±ط¬ظ…ط©',
      onclick: (e) => { stop(e); chapterAction(ch, 'cancel', 'ط£ظڈظ„ط؛ظٹطھ ط§ظ„طھط±ط¬ظ…ط©.'); },
    }, icon('stop')));
  } else if (!ch.is_translated) {
    const retry = ch.status === 'failed';
    actions.append(el('button', {
      class: 'btn btn-primary btn-sm',
      type: 'button',
      title: retry ? 'ط¥ط¹ط§ط¯ط© ظ…ط­ط§ظˆظ„ط© طھط±ط¬ظ…ط© ط§ظ„طµظپط­ط§طھ ط§ظ„ظ†ط§ظ‚طµط©' : 'طھط±ط¬ظ…ط© ظ‡ط°ط§ ط§ظ„ظپطµظ„ ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط©',
      onclick: (e) => {
        e.stopPropagation();
        translateChapter(ch.id);
      },
    }, icon(retry ? 'sync' : 'translate'), retry ? 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©' : 'طھط±ط¬ظ…ط©'));
    if (retry) {
      actions.append(el('button', {
        class: 'btn btn-ghost btn-sm',
        type: 'button',
        title: 'طھط¬ط§ظ‡ظ„ ظ‡ط°ط§ ط§ظ„ظپطµظ„ ظˆط¥ط®ظپط§ط، ط§ظ„ط®ط·ط£',
        onclick: (e) => { stop(e); chapterAction(ch, 'ignore', 'طھظ… طھط¬ط§ظ‡ظ„ ط§ظ„ظپطµظ„.'); },
      }, 'طھط¬ط§ظ‡ظ„'));
    }
  }

  row.append(
    el('div', { class: 'ch-num' }, el('small', {}, 'ظپطµظ„'), el('strong', {}, ch.number || 'طں')),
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
  btn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط§ظ„ظپط­طµâ€¦');
  try {
    const res = await api('/library/' + encodeURIComponent(state.detail.id) + '/sync', { method: 'POST' });
    state.detail = res;
    const sr = res.sync_result || {};
    if (sr.added > 0) {
      toast(sr.queued > 0 ? `ظˆظڈط¬ط¯ ${sr.added} ظپطµظ„ظ‹ط§ ط¬ط¯ظٹط¯ظ‹ط§طŒ ظˆط¬ط§ط±ظچ طھط±ط¬ظ…ط© ${sr.queued} ظ…ظ†ظ‡ط§ طھظ„ظ‚ط§ط¦ظٹظ‹ط§.` : `ظˆظڈط¬ط¯ ${sr.added} ظپطµظ„ظ‹ط§ ط¬ط¯ظٹط¯ظ‹ط§ ظˆط£ظڈط¶ظٹظپ ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط©.`, 'success');
    } else {
      toast('ظ„ط§ طھظˆط¬ط¯ ظپطµظˆظ„ ط¬ط¯ظٹط¯ط© ط­طھظ‰ ط§ظ„ط¢ظ†.', 'info');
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
    toast('ط£ظڈط¶ظٹظپ ط§ظ„ظپطµظ„ ط¥ظ„ظ‰ ظ‚ط§ط¦ظ…ط© ط§ظ„طھط±ط¬ظ…ط© â€” ط³ظ†ظڈط¹ظ„ظ…ظƒ ط­ظٹظ† ظٹظƒطھظ…ظ„.', 'info');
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
    if (res.queued > 0) toast(`ط£ظڈط¶ظٹظپ ${res.queued} ظپطµظ„ظ‹ط§ ط¥ظ„ظ‰ ظ‚ط§ط¦ظ…ط© ط§ظ„طھط±ط¬ظ…ط© ط¨ط£ظˆظ„ظˆظٹط© ط®ظ„ظپظٹط©.`, 'success');
    else toast('ظ„ط§ طھظˆط¬ط¯ ظپطµظˆظ„ ط¬ط¯ظٹط¯ط© ظ‚ط§ط¨ظ„ط© ظ„ظ„ط¥ط¶ط§ظپط© ظ„ظ„طھط±ط¬ظ…ط©.', 'info');
    refreshDetailQuiet();
  } catch (e) {
    toast(e.message, 'error');
  }
}

async function loadMoreChapters(d, btn) {
  const original = Array.from(btn.childNodes);
  btn.disabled = true;
  btn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط¬ظ„ط¨ ط§ظ„ظپطµظˆظ„ ط§ظ„ط£ظ‚ط¯ظ…â€¦');
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/more', { method: 'POST', body: { count: 50 } });
    state.detail = res;
    const sr = res.sync_result || {};
    if (sr.added > 0) toast(`ط£ظڈط¶ظٹظپ ${sr.added} ظپطµظ„ظ‹ط§ ط£ظ‚ط¯ظ… ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط© (ط¯ظˆظ† طھط±ط¬ظ…ط© طھظ„ظ‚ط§ط¦ظٹط©).`, 'success');
    else toast('ظ„ط§ طھظˆط¬ط¯ ظپطµظˆظ„ ط£ظ‚ط¯ظ… ط¥ط¶ط§ظپظٹط© ط¹ظ„ظ‰ MangaDex.', 'info');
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
  btn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط¥ط¹ط§ط¯ط© ط§ظ„ط±ط³ظ…â€¦');
  try {
    const res = await api('/library/' + encodeURIComponent(d.id) + '/rerender', { method: 'POST' });
    toast(`ط£ظڈط¹ظٹط¯ ط±ط³ظ… ${res.rerendered || 0} طµظپط­ط© ط¨ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ ط§ظ„ط­ط§ظ„ظٹط©.` + (res.skipped ? ` (طھظڈط®ط·ظ‘ظٹ ${res.skipped})` : ''), 'success');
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
      type: 'text', class: 'gloss-input', placeholder: 'ط§ظ„ظ…طµط·ظ„ط­ ط¨ط§ظ„ط¥ظ†ط¬ظ„ظٹط²ظٹط©', value: entry.source || '',
      'aria-label': 'ط§ظ„ظ…طµط·ظ„ط­ ط§ظ„ط£طµظ„ظٹ', readonly: !custom ? 'readonly' : null, dir: 'ltr',
    });
    const targetInput = el('input', {
      type: 'text', class: 'gloss-input', placeholder: 'ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط¹ط±ط¨ظٹط© ط§ظ„ظ…ط¹طھظ…ط¯ط©', value: entry.target || '',
      'aria-label': 'ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ظ…ط¹طھظ…ط¯ط©',
    });
    const badge = el('span', { class: 'gloss-badge' + (custom ? ' custom' : '') },
      custom ? (entry.overrides_builtin ? 'طھط¹ط¯ظٹظ„ ظ…ط¯ظ…ط¬' : 'ظ…ط®طµطµ') : 'ظ…ط¯ظ…ط¬');
    const row = el('div', { class: 'gloss-row', dataset: { custom: custom ? '1' : '0' } },
      badge, sourceInput, targetInput,
      custom ? el('button', {
        type: 'button', class: 'btn btn-danger-ghost btn-sm', title: 'ط­ط°ظپ ط§ظ„ظ…طµط·ظ„ط­', 'aria-label': 'ط­ط°ظپ ط§ظ„ظ…طµط·ظ„ط­',
        onclick: () => row.remove(),
      }, icon('trash')) : el('span', { class: 'gloss-reset-hint', title: 'ط¹ط¯ظ‘ظ„ ط§ظ„طھط±ط¬ظ…ط© ظ„طھطµط¨ط­ ظ‚ط§ط¹ط¯ط© ط®ط§طµط© ط¨ظ‡ط°ظ‡ ط§ظ„ظ…ط§ظ†ط؛ط§طŒ ط£ظˆ ط£ط¹ط¯ظ‡ط§ ظƒظ…ط§ ظƒط§ظ†طھ ظ„طھظڈظ„ط؛ظ‰ ط§ظ„طھط¹ط¯ظٹظ„ط§طھ.' }, 'ط§ظپطھط±ط§ط¶ظٹ')
    );
    rows.append(row);
  };
  // Custom entries first, built-ins after.
  entries.filter((e) => e.origin !== 'builtin').forEach((e) => addRow(e));
  entries.filter((e) => e.origin === 'builtin').forEach((e) => addRow(e));

  const searchInput = el('input', {
    type: 'search', class: 'gloss-search', placeholder: 'طµظپظگظ‘ ط§ظ„ظ…طµط·ظ„ط­ط§طھâ€¦', 'aria-label': 'طھطµظپظٹط© ط§ظ„ظ…طµط·ظ„ط­ط§طھ',
    oninput: (e) => {
      const q = e.target.value.trim().toLowerCase();
      rows.querySelectorAll('.gloss-row').forEach((r) => {
        r.classList.toggle('hidden', Boolean(q) && !r.textContent.toLowerCase().includes(q));
      });
    },
  });
  const addBtn = el('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => { addRow({ origin: 'custom' }); rows.lastElementChild?.querySelector('input')?.focus(); } }, icon('plus'), 'ط¥ط¶ط§ظپط© ظ…طµط·ظ„ط­');
  const saveBtn = el('button', { type: 'button', class: 'btn btn-primary' }, icon('check'), 'ط­ظپط¸ ط§ظ„ظ‚ط§ظ…ظˆط³');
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
    saveBtn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط§ظ„ط­ظپط¸â€¦');
    try {
      const res = await api('/library/' + encodeURIComponent(d.id) + '/glossary', { method: 'PUT', body: { entries: payload } });
      toast(`ط­ظڈظپط¸ ط§ظ„ظ‚ط§ظ…ظˆط³ (${res.entries.length} ظ…طµط·ظ„ط­ظ‹ط§). ظٹظڈط·ط¨ظ‘ظ‚ ط¹ظ„ظ‰ ط§ظ„طھط±ط¬ظ…ط§طھ ط§ظ„ط¬ط¯ظٹط¯ط© ظˆط¹ظ†ط¯ ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„طµظپط­ط§طھ.`, 'success');
      closeModal();
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'ط­ظپط¸ ط§ظ„ظ‚ط§ظ…ظˆط³');
    }
  });
  const modal = el('div', { class: 'modal modal-wide', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'glossary-title' },
    modalHeader('ظ‚ط§ظ…ظˆط³ ط§ظ„ط£ط³ظ…ط§ط، ظˆط§ظ„ظ…طµط·ظ„ط­ط§طھ', `آ«${displayTitle(d)}آ» â€” ط§ظ„ط£ط³ظ…ط§ط، ط§ظ„طھظٹ طھط³طھط¨ط¯ظ„ طھط±ط¬ظ…ط© ظ…ط­ط±ظƒ ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط­ط±ظپظٹط© ط¨ظ†ط³ط®ط© ط¹ط±ط¨ظٹط© ظ…ظˆط­ظ‘ط¯ط©.`),
    el('div', { class: 'gloss-toolbar' }, searchInput, addBtn),
    rows,
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'ط§ظ„طھط¹ط¯ظٹظ„ط§طھ طھظڈط·ط¨ظژظ‘ظ‚ ط¹ظ„ظ‰ ط§ظ„طھط±ط¬ظ…ط§طھ ط§ظ„ط¬ط¯ظٹط¯ط©طŒ ظˆظ„ط¥ط¹ط§ط¯ط© طھط·ط¨ظٹظ‚ظ‡ط§ ط¹ظ„ظ‰ ط§ظ„طµظپط­ط§طھ ط§ظ„ظ…طھط±ط¬ظ…ط© ط§ط³طھط®ط¯ظ… آ«ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„ظ…طھط±ط¬ظ…آ».'),
      saveBtn)
  );
  modal.querySelector('.modal-head').replaceWith(
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'glossary-title' }, 'ظ‚ط§ظ…ظˆط³ ط§ظ„ط£ط³ظ…ط§ط، ظˆط§ظ„ظ…طµط·ظ„ط­ط§طھ'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, `آ«${displayTitle(d)}آ» â€” ط§ظ„ط£ط³ظ…ط§ط، ط§ظ„طھظٹ طھط³طھط¨ط¯ظ„ طھط±ط¬ظ…ط© ظ…ط­ط±ظƒ ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط­ط±ظپظٹط© ط¨ظ†ط³ط®ط© ط¹ط±ط¨ظٹط© ظ…ظˆط­ظ‘ط¯ط©.`)
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'ط¥ط؛ظ„ط§ظ‚', onclick: closeModal }, icon('x'))
    )
  );
  mountModal(modal);
}

async function removeFromDetail(d) {
  const ok = window.confirm(`ط¥ط²ط§ظ„ط© آ«${displayTitle(d)}آ» ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©طں\nط³طھظڈط­ط°ظپ ط§ظ„ظپطµظˆظ„ ط§ظ„ظ…ط­ظ…ظ‘ظ„ط© ظˆط§ظ„طھط±ط¬ظ…ط§طھ ط§ظ„ظ…ط®ط²ظ†ط© ظ„ظ‡ط§.`);
  if (!ok) return;
  try {
    await api('/library/' + encodeURIComponent(d.id), { method: 'DELETE' });
    state.library.items = null;
    toast('ط£ظڈط²ظٹظ„طھ ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©.', 'success');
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
  document.title = 'ط­ظگط¨ظ’ط± â€” ط§ظ„ظ‚ط§ط±ط¦';
  const root = el('div', { class: 'reader-root reader' });
  document.body.append(root);
  document.body.style.overflow = 'hidden';
  root.append(el('div', { class: 'loading-block', style: { margin: 'auto', color: 'rgba(244,237,224,.75)' } }, el('div', { class: 'spinner light' }), 'ط¬ط§ط±ظچ ظپطھط­ ط§ظ„ظپطµظ„â€¦'));

  let ch;
  try {
    ch = await api('/chapters/' + chapterId);
  } catch (e) {
    if (state.route.name !== 'read' || state.route.chapterId !== chapterId) { root.remove(); return; }
    root.replaceChildren(el('div', { class: 'loading-block', style: { margin: 'auto' } },
      el('div', { class: 'error-box' }, icon('alert'), el('div', {}, `طھط¹ط°ظ‘ط± ظپطھط­ ط§ظ„ظپطµظ„: ${e.message}`)),
      el('a', { class: 'btn btn-dark', href: '#/' }, icon('arrow-right'), 'ط§ظ„ط¹ظˆط¯ط© ط¥ظ„ظ‰ ط§ظ„ظ…ظƒطھط¨ط©')));
    return;
  }
  if (state.route.name !== 'read' || state.route.chapterId !== chapterId) { root.remove(); return; }

  const pages = Number(ch.pages_count) || 0;
  if (pages <= 0) {
    root.replaceChildren(el('div', { class: 'loading-block', style: { margin: 'auto' } },
      el('div', { class: 'error-box warn' }, icon('alert'), el('div', {}, 'ظ„ظ… طھظڈط¹ط±ظپ طµظپط­ط§طھ ظ‡ط°ط§ ط§ظ„ظپطµظ„. ط¬ط±ظ‘ط¨ ظ…ط²ط§ظ…ظ†ط© ط§ظ„ظ…ط§ظ†ط؛ط§ ظ…ظ† طµظپط­طھظ‡ط§ ط«ظ… ط£ط¹ط¯ ط§ظ„ظ…ط­ط§ظˆظ„ط©.')),
      el('a', { class: 'btn btn-dark', href: ch.manga ? `#/manga/${encodeURIComponent(ch.manga.id)}` : '#/' }, icon('arrow-right'), 'ط§ظ„ط¹ظˆط¯ط©')));
    return;
  }

  const reader = {
    ch,
    root,
    pages,
    index: 0,
    mode: localStorage.getItem('hibr.mode') === 'webtoon' ? 'webtoon' : 'paged',
    zoom: localStorage.getItem('hibr.zoom') === 'width' ? 'width' : 'page',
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
  openReaderDom(reader);
}

function pageUrl(reader, index, bust = '') {
  const ch = reader.ch;
  const showingOriginal = !ch.is_translated || (reader.showOriginal && ch.language !== 'ar');
  const version = showingOriginal ? 'orig' : 'ar';
  const params = new URLSearchParams({ v: version });
  if (showingOriginal && ch.is_translated) params.set('src', 'orig');
  if (bust) params.set('r', bust);
  return `${API}/chapters/${ch.id}/pages/${index}?${params.toString()}`;
}

function openReaderDom(reader) {
  const { ch, root, pages } = reader;
  const manga = ch.manga || { id: '', title: '' };
  document.title = `ط§ظ„ظپطµظ„ ${ch.number} â€” ${displayTitle(manga)} â€” ط­ظگط¨ظ’ط±`;

  // ---- top bar ----
  const translateBtn = el('button', {
    class: 'reader-btn cta wide',
    type: 'button',
    title: 'طھط±ط¬ظ…ط© ظ‡ط°ط§ ط§ظ„ظپطµظ„ ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط©',
    onclick: () => requestReaderTranslation(reader),
  }, icon('translate'), el('span', {}, ch.status === 'failed' ? 'ط¥ط¹ط§ط¯ط© ط§ظ„طھط±ط¬ظ…ط©' : 'طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„'));

  const modePagesBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ظˆط¶ط¹ ط§ظ„طµظپط­ط§طھ', onclick: () => setReaderMode(reader, 'paged') }, icon('pages'), el('span', {}, 'طµظپط­ط§طھ'));
  const modeScrollBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ظˆط¶ط¹ ط§ظ„طھظ…ط±ظٹط± ط§ظ„ظ…ط³طھظ…ط±', onclick: () => setReaderMode(reader, 'webtoon') }, icon('scroll'), el('span', {}, 'طھظ…ط±ظٹط±'));
  const zoomBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ظ…ظ„ط، ط§ظ„ط¹ط±ط¶', onclick: () => toggleReaderZoom(reader) }, icon('zoom'), el('span', {}, 'ط¹ط±ط¶ ظƒط§ظ…ظ„'));
  const origBtn = el('button', { class: 'reader-btn wide hidden', type: 'button', title: 'ط¹ط±ط¶ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط¯ظˆظ† طھط±ط¬ظ…ط©', onclick: () => toggleReaderSource(reader) }, icon('translate'), el('span', {}, 'ط§ظ„ط£طµظ„'));
  const spreadBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ط¹ط±ط¶ طµظپط­طھظٹظ† ظ…طھط¬ط§ظˆط±طھظٹظ† (ظˆط¶ط¹ ط§ظ„طµظپط­ط§طھ)', onclick: () => toggleReaderSpread(reader) }, icon('spread'), el('span', {}, 'ظ…ط²ط¯ظˆط¬'));
  const dirBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ط§طھط¬ط§ظ‡ طھظ‚ظ„ظٹط¨ ط§ظ„طµظپط­ط§طھ', onclick: () => toggleReaderDir(reader) }, icon('arrow-lr'), el('span', {}, 'ظٹظ…ظٹظ† â†گ ظٹط³ط§ط±'));
  const downloadBtn = el('button', { class: 'reader-btn wide', type: 'button', title: 'ط­ظپط¸ طµظپط­ط§طھ ط§ظ„ظپطµظ„ ط¹ظ„ظ‰ ط§ظ„ط¬ظ‡ط§ط² ظ„ظ„ظ‚ط±ط§ط،ط© ط¯ظˆظ† ط§طھطµط§ظ„', onclick: () => downloadChapterOffline(reader) }, icon('download'), el('span', {}, 'ط­ظپط¸'));
  const editorBtn = el('button', { class: 'reader-btn wide hidden', type: 'button', title: 'طھط¹ط¯ظٹظ„ ظ†طµظˆطµ ط§ظ„ظپظ‚ط§ط¹ط§طھ ظپظٹ ظ‡ط°ظ‡ ط§ظ„طµظپط­ط© ظˆط¥ط¹ط§ط¯ط© ط±ط³ظ…ظ‡ط§', onclick: () => openBubbleEditor(reader) }, icon('edit'), el('span', {}, 'طھط¹ط¯ظٹظ„ ط§ظ„ظ†طµ'));

  const top = el('div', { class: 'reader-top' },
    el('a', { class: 'reader-btn', href: manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/', 'aria-label': 'ط§ظ„ط¹ظˆط¯ط© ط¥ظ„ظ‰ طµظپط­ط© ط§ظ„ظ…ط§ظ†ط؛ط§', title: 'ط§ظ„ط¹ظˆط¯ط©' }, icon('arrow-right')),
    el('div', { class: 'reader-title' },
      el('strong', {}, `ط§ظ„ظپطµظ„ ${ch.number}${ch.title ? ` â€” ${ch.title}` : ''}`),
      el('span', {}, `${displayTitle(manga)}${manga.position ? ` آ· ط§ظ„ظپطµظ„ ${manga.position} ظ…ظ† ${manga.chapters_total}` : ''}`)
    ),
    el('div', { class: 'reader-tools' }, modePagesBtn, modeScrollBtn, zoomBtn, spreadBtn, dirBtn, origBtn, downloadBtn, editorBtn, translateBtn)
  );

  // ---- main stage ----
  const stage = el('div', { class: 'reader-stage', id: 'reader-stage' });
  const banner = el('div', { class: 'reader-banner hidden' });
  const main = el('div', { class: 'reader-main' }, stage, banner);

  // ---- bottom bar ----
  const prevPageBtn = el('button', { class: 'reader-btn', type: 'button', title: 'ط§ظ„طµظپط­ط© ط§ظ„ط³ط§ط¨ظ‚ط©', 'aria-label': 'ط§ظ„طµظپط­ط© ط§ظ„ط³ط§ط¨ظ‚ط©', onclick: () => readerStep(reader, -1) }, icon('chevron-right'));
  const nextPageBtn = el('button', { class: 'reader-btn', type: 'button', title: 'ط§ظ„طµظپط­ط© ط§ظ„طھط§ظ„ظٹط©', 'aria-label': 'ط§ظ„طµظپط­ط© ط§ظ„طھط§ظ„ظٹط©', onclick: () => readerStep(reader, 1) }, icon('chevron-left'));
  const counter = el('span', { class: 'page-counter' });
  const range = el('input', {
    type: 'range', min: '0', max: String(pages - 1), step: '1', value: String(reader.index),
    'aria-label': 'ط§ظ„طھظ†ظ‚ظ„ ط¨ظٹظ† ط§ظ„طµظپط­ط§طھ',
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
    ch.prev_id ? el('a', { class: 'reader-btn', href: `#/read/${ch.prev_id}`, title: 'ط§ظ„ظپطµظ„ ط§ظ„ط³ط§ط¨ظ‚', 'aria-label': 'ط§ظ„ظپطµظ„ ط§ظ„ط³ط§ط¨ظ‚' }, icon('chevron-right')) : null);
  const endActions = el('div', { class: 'reader-end-actions' },
    el('button', { class: 'reader-btn wide', type: 'button', title: 'ط§ظ„ط¹ظˆط¯ط© ط¥ظ„ظ‰ ظ‚ط§ط¦ظ…ط© ط§ظ„ظپطµظˆظ„', onclick: () => { location.hash = manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/'; } }, icon('book'), el('span', {}, 'ط§ظ„ظپطµظˆظ„')),
    ch.next_id ? el('a', { class: 'reader-btn cta wide', href: `#/read/${ch.next_id}`, title: 'ط§ظ„ظپطµظ„ ط§ظ„طھط§ظ„ظٹ' }, icon('chevron-left'), el('span', {}, 'ط§ظ„ظپطµظ„ ط§ظ„طھط§ظ„ظٹ')) : null
  );
  const bar = el('div', { class: 'reader-bar' },
    chapterNav,
    el('div', { class: 'reader-pager' }, prevPageBtn, counter, range, nextPageBtn),
    endActions
  );

  root.replaceChildren(top, main, bar);
  Object.assign(reader.dom, { stage, banner, img: null, img2: null, veil: null, spreadWrap: null, prevZone: null, nextZone: null, counter, range, prevPageBtn, nextPageBtn, translateBtn, modePagesBtn, modeScrollBtn, zoomBtn, origBtn, spreadBtn, dirBtn, downloadBtn, editorBtn, webtoonPages: [] });

  // ---- keyboard (direction-aware: RTL = left arrow advances, LTR = right arrow advances) ----
  const fwdKey = reader.dir === 'ltr' ? 'ArrowRight' : 'ArrowLeft';
  const backKey = reader.dir === 'ltr' ? 'ArrowLeft' : 'ArrowRight';
  reader.onKey = (e) => {
    if (state.reader !== reader) return;
    const tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key === fwdKey) {
      e.preventDefault();
      readerStep(reader, 1);
    } else if (e.key === backKey) {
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
  scheduleReaderPoll(reader);
  queueProgressSave(reader);
}

function renderReaderControls(reader) {
  const { dom, mode, zoom } = reader;
  dom.modePagesBtn.classList.toggle('active', mode === 'paged');
  dom.modeScrollBtn.classList.toggle('active', mode === 'webtoon');
  dom.zoomBtn.classList.toggle('active', zoom === 'width');
  dom.zoomBtn.classList.toggle('hidden', mode === 'webtoon');
  const canTranslate = !reader.ch.is_translated && reader.ch.status !== 'queued' && reader.ch.status !== 'translating';
  dom.translateBtn.classList.toggle('hidden', !canTranslate);
  dom.translateBtn.title = reader.ch.status === 'failed' ? 'ط¥ط¹ط§ط¯ط© ظ…ط­ط§ظˆظ„ط© ط§ظ„طھط±ط¬ظ…ط©' : 'طھط±ط¬ظ…ط© ظ‡ط°ط§ ط§ظ„ظپطµظ„ ط¥ظ„ظ‰ ط§ظ„ط¹ط±ط¨ظٹط©';
  const canToggleSource = Boolean(reader.ch.is_translated) && reader.ch.language !== 'ar';
  dom.origBtn.classList.toggle('hidden', !canToggleSource);
  dom.origBtn.classList.toggle('active', canToggleSource && reader.showOriginal);
  dom.origBtn.querySelector('span').textContent = reader.showOriginal ? 'ط§ظ„ط¹ط±ط¨ظٹط©' : 'ط§ظ„ط£طµظ„';
  dom.origBtn.title = reader.showOriginal ? 'ط§ظ„ط¹ظˆط¯ط© ط¥ظ„ظ‰ ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط¹ط±ط¨ظٹط©' : 'ط¹ط±ط¶ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط¯ظˆظ† طھط±ط¬ظ…ط©';

  const paged = mode === 'paged';
  const isLtr = reader.dir === 'ltr';
  dom.spreadBtn.classList.toggle('hidden', !paged);
  dom.spreadBtn.classList.toggle('active', paged && reader.spread);
  dom.dirBtn.classList.toggle('hidden', !paged);
  dom.dirBtn.querySelector('span').textContent = isLtr ? 'ظٹط³ط§ط± â†گ ظٹظ…ظٹظ†' : 'ظٹظ…ظٹظ† â†گ ظٹط³ط§ط±';
  dom.dirBtn.title = isLtr ? 'ط§ظ„ط§طھط¬ط§ظ‡ ط§ظ„ط­ط§ظ„ظٹ: ظ…ظ† ط§ظ„ظٹط³ط§ط± ط¥ظ„ظ‰ ط§ظ„ظٹظ…ظٹظ† â€” ط§ط¶ط؛ط· ظ„ظ„طھط¨ط¯ظٹظ„' : 'ط§ظ„ط§طھط¬ط§ظ‡ ط§ظ„ط­ط§ظ„ظٹ: ظ…ظ† ط§ظ„ظٹظ…ظٹظ† ط¥ظ„ظ‰ ط§ظ„ظٹط³ط§ط± â€” ط§ط¶ط؛ط· ظ„ظ„طھط¨ط¯ظٹظ„';
  // Bottom pager arrows should match the reading direction.
  const setChevron = (btn, name) => {
    const use = btn && btn.querySelector('use');
    if (use) use.setAttribute('href', `#i-${name}`);
  };
  setChevron(dom.prevPageBtn, isLtr ? 'chevron-left' : 'chevron-right');
  setChevron(dom.nextPageBtn, isLtr ? 'chevron-right' : 'chevron-left');

  dom.downloadBtn.classList.toggle('active', Boolean(reader.ch.downloaded));
  const dlLabel = dom.downloadBtn.querySelector('span');
  if (dlLabel) dlLabel.textContent = reader.ch.downloaded ? 'ظ…ط­ظپظˆط¸' : 'ط­ظپط¸';
  dom.downloadBtn.title = reader.ch.downloaded
    ? 'ظ‡ط°ط§ ط§ظ„ظپطµظ„ ظ…ط­ظپظˆط¸ ط¹ظ„ظ‰ ط§ظ„ط¬ظ‡ط§ط² ظ„ظ„ظ‚ط±ط§ط،ط© ط¯ظˆظ† ط§طھطµط§ظ„'
    : 'ط­ظپط¸ طµظپط­ط§طھ ط§ظ„ظپطµظ„ ط¹ظ„ظ‰ ط§ظ„ط¬ظ‡ط§ط² ظ„ظ„ظ‚ط±ط§ط،ط© ط¯ظˆظ† ط§طھطµط§ظ„';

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
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  const label = btn.querySelector('span');
  if (label) label.textContent = 'ط¬ط§ط±ظچ ط§ظ„ط­ظپط¸â€¦';
  try {
    const fresh = await api(`/chapters/${reader.ch.id}/download`, { method: 'POST' });
    if (state.reader !== reader) return;
    reader.ch = { ...reader.ch, ...fresh };
    const count = (fresh.download_result && fresh.download_result.pages) || fresh.pages_count || 0;
    toast(`ط­ظڈظپط¸طھ ${count} طµظپط­ط© ط¹ظ„ظ‰ ط§ظ„ط¬ظ‡ط§ط² â€” ظٹظ…ظƒظ† ظ‚ط±ط§ط،طھظ‡ط§ ط¯ظˆظ† ط§طھطµط§ظ„ ط¨ط§ظ„ط¥ظ†طھط±ظ†طھ.`, 'success');
  } catch (e) {
    toast(e.message, 'error');
  }
  btn.disabled = false;
  if (state.reader === reader) renderReaderControls(reader);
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
  reader.zoom = reader.zoom === 'width' ? 'page' : 'width';
  localStorage.setItem('hibr.zoom', reader.zoom);
  renderReaderControls(reader);
  if (reader.mode === 'paged') {
    reader.dom.stage.classList.toggle('zoom-width', reader.zoom === 'width');
    reader.dom.stage.scrollTop = 0;
  }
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

  const img = el('img', { class: 'page-img', alt: '', draggable: false });
  const img2 = el('img', { class: 'page-img second', alt: '', draggable: false });
  const wrap = el('div', { class: 'spread-wrap' }, img, img2);
  const veil = el('div', { class: 'reader-veil' });
  const prevZone = el('button', { class: 'reader-zone prev', type: 'button', 'aria-label': 'ط§ظ„طµظپط­ط© ط§ظ„ط³ط§ط¨ظ‚ط©', onclick: (e) => { e.stopPropagation(); if (reader.index > 0) readerStep(reader, -1); } }, el('span', {}, icon(isLtr ? 'chevron-left' : 'chevron-right')));
  const nextZone = el('button', { class: 'reader-zone next', type: 'button', 'aria-label': 'ط§ظ„طµظپط­ط© ط§ظ„طھط§ظ„ظٹط©', onclick: (e) => { e.stopPropagation(); readerStep(reader, 1); } }, el('span', {}, icon(isLtr ? 'chevron-right' : 'chevron-left')));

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
  veil.replaceChildren(el('div', { class: 'spinner light' }), el('span', {}, second != null ? 'ط¬ط§ط±ظچ طھط­ظ…ظٹظ„ ط§ظ„طµظپط­طھظٹظ†â€¦' : 'ط¬ط§ط±ظچ طھط­ظ…ظٹظ„ ط§ظ„طµظپط­ط©â€¦'));
  veil.classList.remove('hidden');
  veil.style.background = '';
  img.alt = `طµظپط­ط© ${index + 1} ظ…ظ† ${reader.pages}`;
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
      el('div', { class: 'error-box', style: { maxWidth: '420px' } }, icon('alert'), el('div', {}, 'طھط¹ط°ظ‘ط± طھط­ظ…ظٹظ„ ظ‡ط°ظ‡ ط§ظ„طµظپط­ط©. ظ‚ط¯ ظٹظƒظˆظ† ط§ظ„ظپطµظ„ ط؛ظٹط± ظ…طھط§ط­ ط¹ظ„ظ‰ MangaDex ط£ظˆ ط£ظ† ط§ظ„ط§طھطµط§ظ„ ظ…طھظ‚ط·ط¹.')),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { reader.retriedFor = null; loadPagedImage(reader, String(Date.now())); } }, icon('sync'), 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©')
    );
  };
  img.src = pageUrl(reader, index, bust);

  if (img2) {
    if (second != null) {
      img2.classList.remove('hidden');
      img2.alt = `طµظپط­ط© ${second + 1} ظ…ظ† ${reader.pages}`;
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

  // prefetch next pages
  const step = second != null ? 2 : 1;
  for (let k = 1; k <= 2; k++) {
    const next = index + k * step;
    if (next >= reader.pages) break;
    const key = `${reader.ch.is_translated ? 'ar' : 'orig'}:${next}`;
    if (reader.prefetched.has(key)) continue;
    reader.prefetched.add(key);
    const pre = new Image();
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
    const img = el('img', { alt: `طµظپط­ط© ${i + 1}`, draggable: false, decoding: 'async' });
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
          el('span', {}, `طھط¹ط°ظ‘ط± طھط­ظ…ظٹظ„ ط§ظ„طµظپط­ط© ${i + 1}`),
          el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => { img.dataset.loading = ''; img.src = pageUrl(reader, i, String(Date.now())); } }, 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©')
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
    el('small', {}, pair[1] != null ? `â€“${pair[1] + 1} / ${reader.pages}` : ` / ${reader.pages}`)
  );
  if (range) range.value = String(reader.index);
  if (prevPageBtn) prevPageBtn.disabled = pair[0] <= 0;
  if (nextPageBtn) nextPageBtn.disabled = lastShown >= reader.pages - 1;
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
    const label = el('span', {}, isQueued ? 'ظپظٹ ظ‚ط§ط¦ظ…ط© ط§ظ†طھط¸ط§ط± ط§ظ„طھط±ط¬ظ…ط©â€¦' : `ط¬ط§ط±ظچ طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„â€¦ ${pct}%`);
    const fill = el('i', { style: { width: pct + '%' } });
    banner.append(el('span', { class: 'spinner light', style: { width: '16px', height: '16px', borderWidth: '2px' } }), label, el('div', { class: 'progress' }, fill), el('small', { style: { opacity: '.68' } }, 'طھظڈط¹ط±ط¶ ط§ظ„ظ†ط³ط®ط© ط§ظ„ط£طµظ„ظٹط© ظ…ط¤ظ‚طھظ‹ط§'));
    reader.bannerRefs = { label, fill, isQueued };
  } else if (ch.status === 'paused') {
    banner.append(
      icon('pause'),
      el('span', {}, 'طھط±ط¬ظ…ط© ظ‡ط°ط§ ط§ظ„ظپطµظ„ ظ…ظˆظ‚ظˆظپط© ظ…ط¤ظ‚طھظ‹ط§.'),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => requestReaderAction(reader, 'resume', 'ط§ط³طھظڈط¦ظ†ظپطھ ط§ظ„طھط±ط¬ظ…ط©.') }, icon('play'), 'ط§ط³طھط¦ظ†ط§ظپ'),
      el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => requestReaderAction(reader, 'cancel', 'ط£ظڈظ„ط؛ظٹطھ ط§ظ„طھط±ط¬ظ…ط©.') }, 'ط¥ظ„ط؛ط§ط،')
    );
  } else if (ch.status === 'failed') {
    banner.classList.add('failed');
    banner.append(
      icon('alert'),
      el('span', {}, `ظپط´ظ„طھ طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„${ch.error ? `: ${ch.error}` : ''}`),
      el('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: () => requestReaderTranslation(reader) }, icon('sync'), 'ط¥ط¹ط§ط¯ط© ط§ظ„ظ…ط­ط§ظˆظ„ط©')
    );
    const failedPages = Array.isArray(ch.failed_pages) ? ch.failed_pages : [];
    if (failedPages.length) {
      banner.append(el('div', { class: 'failed-pages' },
        el('span', {}, 'طµظپط­ط§طھ ظپط´ظ„طھ:'),
        failedPages.map((p) => el('button', {
          class: 'failed-page-btn',
          type: 'button',
          title: p.error || 'ط¥ط¹ط§ط¯ط© ظ…ط­ط§ظˆظ„ط© ظ‡ط°ظ‡ ط§ظ„طµظپط­ط©',
          onclick: () => retryReaderPage(reader, p.index),
        }, `طµظپط­ط© ${p.index + 1}`))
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
    toast(`ط£ظڈط¹ظٹط¯طھ ظ…ط­ط§ظˆظ„ط© ط§ظ„طµظپط­ط© ${index + 1} â€” ط³طھظڈطھط±ط¬ظ… ط§ظ„طµظپط­ط§طھ ط§ظ„ظ†ط§ظ‚طµط© ظپظ‚ط·.`, 'info');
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
    if (!queuedNow) reader.bannerRefs.label.textContent = `ط¬ط§ط±ظچ طھط±ط¬ظ…ط© ط§ظ„ظپطµظ„â€¦ ${pct}%`;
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
    toast('ط¨ط¯ط£طھ ط§ظ„طھط±ط¬ظ…ط© ظپظٹ ط§ظ„ط®ظ„ظپظٹط© â€” ظٹظ…ظƒظ†ظƒ ظ…طھط§ط¨ط¹ط© ط§ظ„ظ‚ط±ط§ط،ط© ط§ظ„ط¢ظ†.', 'info');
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
    modalHeader('طھط¹ط¯ظٹظ„ ظ†طµظˆطµ ط§ظ„ظپظ‚ط§ط¹ط§طھ', `ط§ظ„طµظپط­ط© ${index + 1} â€” ط§ظ„ظپطµظ„ ${ch.number}${manga.title ? ` â€” ${displayTitle(manga)}` : ''}`),
    el('div', { class: 'editor-loading' }, el('div', { class: 'spinner' }), el('span', {}, 'ط¬ط§ط±ظچ طھط­ظ„ظٹظ„ ط§ظ„طµظپط­ط© ظˆطھط­ظ…ظٹظ„ ط§ظ„ظ†طµظˆطµâ€¦'))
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
    alt: `ظ…ط¹ط§ظٹظ†ط© ط§ظ„طµظپط­ط© ${index + 1}`,
  });
  const list = el('div', { class: 'editor-list' });
  const skipText = (b) => {
    if (b.overflow || b.skipped === 'fit') {
      return ['ظ„ظ… ظٹظڈط±ط³ظ…', 'ظ„ظ… ظٹطھط³ط¹ ط§ظ„ظ†طµ ط¯ط§ط®ظ„ ط§ظ„ظپظ‚ط§ط¹ط© ط¯ظˆظ† طھطµط؛ظٹط±ظ‡ ظƒط«ظٹط±ظ‹ط§طŒ ظ„ط°ط§ طھظڈط±ظƒطھ ط§ظ„ظپظ‚ط§ط¹ط© ط§ظ„ط£طµظ„ظٹط© ظƒظ…ط§ ظ‡ظٹ ط¯ظˆظ† ط±ط³ظ…'];
    }
    if (b.rendered === false && b.skipped === 'merged') {
      return ['ظ…ط¯ظ…ط¬', 'ظ†طµ ظ‡ط°ظ‡ ط§ظ„ظپظ‚ط§ط¹ط© ظ…ط¯ظ…ط¬ ظ…ط¹ ظ†طµ ظپظ‚ط§ط¹ط© ظ…ط¬ط§ظˆط±ط© ظپظٹ ظ†ظپط³ ط§ظ„ظپظ‚ط§ط¹ط©'];
    }
    if (b.rendered === false && b.skipped && b.skipped !== 'hidden' && b.skipped !== 'empty') {
      const why = {
        credit: 'ط³ط·ط± ط­ظ‚ظˆظ‚ ط£ظˆ ط¥ظ‡ط¯ط§ط، ظ…ظ† ظپط±ظٹظ‚ ط§ظ„طھط±ط¬ظ…ط©طŒ ظٹظڈطھط±ظƒ ظƒظ…ط§ ظ‡ظˆ ظپظٹ ط§ظ„ط£طµظ„',
        art: 'ظ†طµ ظپظ†ظٹ ط£ظˆ ط´ط¹ط§ط± ط£ظˆ ظ…ط¤ط«ط± طµظˆطھظٹ ط¬ط²ط، ظ…ظ† ط§ظ„ط±ط³ظ…طŒ ظٹظڈطھط±ظƒ ظƒظ…ط§ ظ‡ظˆ',
        background: 'ط§ظ„ظ†طµ ظپظˆظ‚ ط±ط³ظ… ظ…ط²ط¯ط­ظ… ظ„ط§ ظٹظ…ظƒظ† ظ…ط³ط­ظ‡ ط¯ظˆظ† ط¥طھظ„ط§ظپ ط§ظ„طµظˆط±ط©طŒ طھظڈط±ظƒ ظƒظ…ط§ ظ‡ظˆ',
        junk: 'ط´ط¸ظٹط© ظ†طµ ظ‚طµظٹط±ط© ظ…ط¨طھظˆط±ط© ظ…ظ† OCR ظ„ط§ طھظڈط¹ط¯ ط¬ظ…ظ„ط© ط­ظˆط§ط±طŒ طھظڈط±ظƒطھ ظƒظ…ط§ ظ‡ظٹ',
        error: 'طھط¹ط°ظ‘ط± ط±ط³ظ… ظ‡ط°ط§ ط§ظ„ظ†طµطŒ طھظڈط±ظƒ ط§ظ„ط£طµظ„ ظƒظ…ط§ ظ‡ظˆ',
      }[b.skipped] || 'ظ„ظ… ظٹظڈط±ط³ظ… ظ‡ط°ط§ ط§ظ„ظ†طµطŒ طھظڈط±ظƒ ط§ظ„ط£طµظ„ ظƒظ…ط§ ظ‡ظˆ';
      return ['ط£ظڈط¨ظ‚ظٹ ط§ظ„ط£طµظ„', why];
    }
    return null;
  };
  const rows = blocks.map((b) => {
    if (!b || !b.text) return null;
    const skip = skipText(b);
    const area = el('textarea', {
      class: 'editor-text', rows: '2', dir: 'rtl', value: b.translated || '',
      'aria-label': `ظ†طµ ط§ظ„ظپظ‚ط§ط¹ط© ${(list.childElementCount || 0) + 1}`,
    });
    const hide = el('input', { type: 'checkbox', checked: Boolean(b.hidden) });
    const kind = b.sfx ? 'ظ…ط¤ط«ط± طµظˆطھظٹ' : 'ط­ظˆط§ط±';
    const box = el('div', { class: 'editor-block' + (b.hidden ? ' is-hidden' : '') },
      el('div', { class: 'editor-block-head' },
        el('span', { class: 'editor-block-no' }, `#${list.childElementCount + 1}`),
        el('span', { class: 'editor-orig', dir: 'ltr', title: 'ط§ظ„ظ†طµ ط§ظ„ط£طµظ„ظٹ ظ…ظ† ط§ظ„طµظˆط±ط©' }, b.text || ''),
        el('span', { class: 'chip chip-soft' }, kind),
        skip ? el('span', { class: 'editor-overflow', title: skip[1] }, skip[0]) : null,
        el('label', { class: 'editor-hide-check', title: 'ط¥ط®ظپط§ط، ط§ظ„ظ†طµ ظ…ظ† ط§ظ„طµظپط­ط© (طھظڈطھط±ظƒ ط§ظ„ظپظ‚ط§ط¹ط© ط§ظ„ط£طµظ„ظٹط©)' }, hide, el('span', {}, 'ط¥ط®ظپط§ط،'))
      ),
      area
    );
    hide.addEventListener('change', () => box.classList.toggle('is-hidden', hide.checked));
    list.append(box);
    return { area, hide };
  });

  if (!blocks.some((b) => b && b.text)) {
    list.append(el('div', { class: 'empty', style: { padding: '26px 16px' } },
      el('p', {}, 'ظ„ظ… ظ†ط¹ط«ط± ط¹ظ„ظ‰ ظ†طµظˆطµ ظ‚ط§ط¨ظ„ط© ظ„ظ„طھط¹ط¯ظٹظ„ ظپظٹ ظ‡ط°ظ‡ ط§ظ„طµظپط­ط©.')));
  }

  const saveBtn = el('button', { class: 'btn btn-primary', type: 'button' }, icon('check'), 'ط­ظپط¸ ظˆط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„طµظپط­ط©');
  saveBtn.addEventListener('click', async () => {
    const patches = blocks.map((b, i) => {
      const row = rows[i];
      if (!row) return null;
      return { translated: row.area.value.trim(), hidden: row.hide.checked };
    });
    saveBtn.disabled = true;
    saveBtn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط¥ط¹ط§ط¯ط© ط§ظ„ط±ط³ظ…â€¦');
    try {
      await api(`/chapters/${ch.id}/pages/${index}/layout`, { method: 'PUT', body: { blocks: patches } });
      closeModal();
      toast('ط­ظڈظپط¸ طھط¹ط¯ظٹظ„ ط§ظ„طµظپط­ط© ظˆط£ظڈط¹ظٹط¯ ط±ط³ظ…ظ‡ط§.', 'success');
      reloadReaderPage(reader, String(Date.now()));
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'ط­ظپط¸ ظˆط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„طµظپط­ط©');
    }
  });

  const body = el('div', { class: 'editor-body' }, el('div', { class: 'editor-side' }, preview), list);
  const footer = el('div', { class: 'modal-foot' },
    el('span', { class: 'modal-note' }, 'ط¹ط¯ظ‘ظ„ ط§ظ„طھط±ط¬ظ…ط© ط£ظˆ ط£ط®ظپظگ ط§ظ„ظ†طµ ط¯ط§ط®ظ„ ط§ظ„ظپظ‚ط§ط¹ط©. ظ„ط§ طھظڈط¹ط§ط¯ طھط±ط¬ظ…ط© ط§ظ„طµظپط­ط© ط¹ظ†ط¯ ط§ظ„ط­ظپط¸ â€” ظٹظڈط¹ط§ط¯ ط±ط³ظ…ظ‡ط§ ظپظ‚ط· ط¨ط§ظ„ظ†طµظˆطµ ط§ظ„ظ…ط¹ط¯ظ‘ظ„ط©.'),
    saveBtn
  );
  modal.replaceChildren(
    modalHeader('طھط¹ط¯ظٹظ„ ظ†طµظˆطµ ط§ظ„ظپظ‚ط§ط¹ط§طھ', `ط§ظ„طµظپط­ط© ${index + 1} â€” ط§ظ„ظپطµظ„ ${ch.number}${manga.title ? ` â€” ${displayTitle(manga)}` : ''}`),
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
    toast('ط§ظƒطھظ…ظ„طھ ط§ظ„طھط±ط¬ظ…ط© ط§ظ„ط¹ط±ط¨ظٹط© ظ„ظ„ظپطµظ„.', 'success');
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
  const body = pendingProgressBody(reader);
  try {
    await api(`/chapters/${reader.ch.id}/progress`, { method: 'POST', body });
    if (body.read) reader.ch.read = true;
  } catch {
    /* non-fatal */
  }
}

function flushReaderProgress(reader) {
  clearTimeout(reader.saveTimer);
  reader.saveTimer = null;
  const body = pendingProgressBody(reader);
  try {
    fetch(`${API}/chapters/${reader.ch.id}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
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
  flushReaderProgress(reader);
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
    ['google', 'Google â€” ط³ط±ظٹط¹ (ظ…ط¹ ط¨ط¯ط§ط¦ظ„ طھظ„ظ‚ط§ط¦ظٹط©)'],
    ['mymemory', 'MyMemory â€” ط¨ط¯ظٹظ„ ظ…ط¬ط§ظ†ظٹ'],
    ['local', 'ظ…ط­ظ„ظٹ (Argos) â€” ط¨ط¯ظˆظ† ط¥ظ†طھط±ظ†طھطŒ ط£ط¨ط·ط£'],
    ['llm', 'ط°ظƒط§ط، ط§طµط·ظ†ط§ط¹ظٹ (OpenAI / Ollama / Gemini) â€” ط£ظپط¶ظ„ ط¬ظˆط¯ط©'],
  ].map(([val, label]) => el('option', { value: val, selected: s.translation_provider === val }, label)));
  const poll = el('input', { type: 'number', min: '2', max: '720', step: '1', value: String(Math.round(Number(s.poll_minutes) || 20)), style: { width: '110px' }, 'aria-label': 'ظپط§طµظ„ ط§ظ„ظپط­طµ ط¨ط§ظ„ط¯ظ‚ط§ط¦ظ‚' });

  // ---- LLM provider fields ----
  const llmBase = el('input', { type: 'url', class: 'field-input', dir: 'ltr', placeholder: 'http://localhost:11434/v1', value: s.llm_base_url || '', 'aria-label': 'ط¹ظ†ظˆط§ظ† ط®ط¯ظ…ط© ط§ظ„ط°ظƒط§ط، ط§ظ„ط§طµط·ظ†ط§ط¹ظٹ' });
  const llmModel = el('input', { type: 'text', class: 'field-input', dir: 'ltr', placeholder: 'qwen2.5:7b ط£ظˆ gemini-2.5-flash', value: s.llm_model || '', 'aria-label': 'ط§ط³ظ… ط§ظ„ظ†ظ…ظˆط°ط¬' });
  const llmKey = el('input', {
    type: 'password', class: 'field-input', dir: 'ltr', autocomplete: 'off',
    placeholder: s.llm_api_key_set ? 'ظ…ظپطھط§ط­ ظ…ط­ظپظˆط¸ â€” ط§طھط±ظƒظ‡ ظپط§ط±ط؛ظ‹ط§ ظ„ظ„ط¥ط¨ظ‚ط§ط، ط¹ظ„ظٹظ‡' : 'ظ…ظپطھط§ط­ API (ط؛ظٹط± ظ…ط·ظ„ظˆط¨ ظ…ط¹ Ollama ط§ظ„ظ…ط­ظ„ظٹ)',
    'aria-label': 'ظ…ظپطھط§ط­ API',
  });
  const llmBox = el('div', { class: 'llm-box' + (s.translation_provider === 'llm' ? '' : ' hidden') },
    el('div', { class: 'llm-help' }, 'ظٹظ†ط§ط³ط¨ ط£ظٹ ط®ط¯ظ…ط© ظ…طھظˆط§ظپظ‚ط© ظ…ط¹ OpenAI: Ollama ط§ظ„ظ…ط­ظ„ظٹ (ط¨ط¯ظˆظ† ظ…ظپطھط§ط­)طŒ OpenRouterطŒ Google Gemini (ط¹ط¨ط± ظ†ظ‚ط·ط© ظ†ظ‡ط§ظٹط§طھظ‡ ط§ظ„ظ…طھظˆط§ظپظ‚ط© ظ…ط¹ OpenAI)طŒ ط¥ظ„ط®. ط¹ظ†ط¯ ظپط´ظ„ظ‡ ظ†ط¹ظˆط¯ طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ط¥ظ„ظ‰ Google ط«ظ… ط§ظ„ط¨ط¯ط§ط¦ظ„.'),
    el('div', { class: 'llm-grid' },
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'ط¹ظ†ظˆط§ظ† ط§ظ„ط®ط¯ظ…ط© (Base URL)'), llmBase),
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'ط§ظ„ظ†ظ…ظˆط°ط¬ (Model)'), llmModel),
      el('label', { class: 'field' }, el('span', { class: 'field-label' }, 'ظ…ظپطھط§ط­ API'), llmKey)
    )
  );
  provider.addEventListener('change', () => llmBox.classList.toggle('hidden', provider.value !== 'llm'));

  // ---- typography ----
  const fonts = (Array.isArray(s.fonts) ? s.fonts : []).filter((f) => f && f.available);
  const fontSelect = el('select', {}, fonts.map((f) => el('option', { value: f.key, selected: s.arabic_font === f.key }, f.label)));
  const scaleOut = el('span', { class: 'range-out', dir: 'ltr' }, `${Math.round((Number(s.text_scale) || 1) * 100)}%`);
  const scale = el('input', {
    type: 'range', min: '0.75', max: '1.3', step: '0.05', value: String(Number(s.text_scale) || 1),
    'aria-label': 'ط­ط¬ظ… ط§ظ„ظ†طµ',
    oninput: () => { scaleOut.textContent = `${Math.round(Number(scale.value) * 100)}%`; },
  });
  const minFont = el('input', { type: 'number', min: '6', max: '24', step: '1', value: String(Number(s.min_font_size) || 10), style: { width: '84px' }, 'aria-label': 'ط£طµط؛ط± ط­ط¬ظ… ط®ط·' });

  // ---- notifications ----
  const notifBox = el('div', { class: 'inline-row' });
  const renderNotif = () => {
    notifBox.replaceChildren();
    if (!('Notification' in window)) {
      notifBox.append(el('span', { class: 'chip chip-soft' }, 'ط؛ظٹط± ظ…ط¯ط¹ظˆظ… ظپظٹ ظ‡ط°ط§ ط§ظ„ظ…طھطµظپط­'));
      return;
    }
    const perm = Notification.permission;
    if (perm === 'granted') {
      notifBox.append(
        el('span', { class: 'chip chip-ready' }, icon('check'), 'ط§ظ„ط¥ط´ط¹ط§ط±ط§طھ ظ…ظپط¹ظ‘ظ„ط©'),
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => notifyUser('ط­ظگط¨ظ’ط±', 'ط³طھطµظ„ظƒ ط¥ط´ط¹ط§ط±ط§طھ ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© ظˆط§ظƒطھظ…ط§ظ„ ط§ظ„طھط±ط¬ظ…ط© ظ‡ظ†ط§.') }, icon('bell'), 'طھط¬ط±ط¨ط©')
      );
    } else if (perm === 'denied') {
      notifBox.append(el('span', { class: 'chip chip-failed' }, 'ظ…ط­ط¬ظˆط¨ط© ظ…ظ† ط¥ط¹ط¯ط§ط¯ط§طھ ط§ظ„ظ…طھطµظپط­'));
    } else {
      notifBox.append(el('button', {
        class: 'btn btn-primary btn-sm', type: 'button',
        onclick: async () => {
          try {
            await Notification.requestPermission();
            renderNotif();
            if (Notification.permission === 'granted') notifyUser('ط­ظگط¨ظ’ط±', 'ط³طھطµظ„ظƒ ط¥ط´ط¹ط§ط±ط§طھ ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© ظˆط§ظƒطھظ…ط§ظ„ ط§ظ„طھط±ط¬ظ…ط© ظ‡ظ†ط§.');
          } catch { /* */ }
        },
      }, icon('bell'), 'طھظپط¹ظٹظ„ ط§ظ„ط¥ط´ط¹ط§ط±ط§طھ'));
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
        autoStartBox.append(el('span', { class: 'chip chip-soft' }, 'ظ…طھط§ط­ ط¹ظ„ظ‰ ظˆظٹظ†ط¯ظˆط² ظپظ‚ط·'));
        return;
      }
      const cb = el('input', { type: 'checkbox', checked: Boolean(info.enabled) });
      cb.addEventListener('change', async () => {
        cb.disabled = true;
        try {
          const res = await api('/autostart', { method: 'POST', body: { enabled: cb.checked } });
          cb.checked = Boolean(res.enabled);
          toast(res.enabled ? 'ط³ظٹط¹ظ…ظ„ ط­ظگط¨ظ’ط± طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ط¹ظ†ط¯ طھط³ط¬ظٹظ„ ط§ظ„ط¯ط®ظˆظ„ ط¥ظ„ظ‰ ظˆظٹظ†ط¯ظˆط².' : 'ط£ظڈظ„ط؛ظٹ طھط´ط؛ظٹظ„ ط­ظگط¨ظ’ط± ط§ظ„طھظ„ظ‚ط§ط¦ظٹ ط¹ظ†ط¯ ط¨ط¯ط، ط§ظ„طھط´ط؛ظٹظ„.', 'success');
        } catch (e) {
          cb.checked = !cb.checked;
          toast(e.message, 'error');
        }
        cb.disabled = false;
      });
      autoStartBox.append(el('label', { class: 'switch' }, cb, el('span', { class: 'switch-track' })), el('span', { class: 'setting-help' }, 'طھط´ط؛ظٹظ„ ط§ظ„ط®ط§ط¯ظ… ظپظٹ ط§ظ„ط®ظ„ظپظٹط© ط¹ظ†ط¯ طھط³ط¬ظٹظ„ ط§ظ„ط¯ط®ظˆظ„'));
    } catch {
      autoStartBox.replaceChildren(el('span', { class: 'chip chip-soft' }, 'طھط¹ط°ظ‘ط± ظ‚ط±ط§ط،ط© ط§ظ„ط­ط§ظ„ط©'));
    }
  })();

  // ---- storage ----
  const storageBox = el('div', { class: 'storage-box' }, el('span', { class: 'setting-help' }, 'ط¬ط§ط±ظچ ط­ط³ط§ط¨ ط§ظ„ظ…ط³ط§ط­ط©â€¦'));
  const keepSelect = el('select', { 'aria-label': 'ط¹ط¯ط¯ ط§ظ„ظپطµظˆظ„ ط§ظ„ط­ط¯ظٹط«ط© ط§ظ„طھظٹ طھظڈط¨ظ‚ظٹ طµظپط­ط§طھظ‡ط§ ط§ظ„ط£طµظ„ظٹط©' }, [
    ['5', 'ط¥ط¨ظ‚ط§ط، ط§ظ„ط£طµظ„ظٹط© ظ„ط¢ط®ط± 5 ظپطµظˆظ„ ظ…ظ‚ط±ظˆط،ط©'],
    ['10', 'ط¥ط¨ظ‚ط§ط، ط§ظ„ط£طµظ„ظٹط© ظ„ط¢ط®ط± 10 ظپطµظˆظ„'],
    ['0', 'ط­ط°ظپ ظƒظ„ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط§ظ„ظ…طھط±ط¬ظ…ط©'],
  ].map(([val, label]) => el('option', { value: val }, label)));
  const loadStorage = async () => {
    try {
      const st = await api('/storage');
      storageBox.replaceChildren(
        el('div', { class: 'storage-row' }, el('span', {}, 'ظƒظ„ ط§ظ„ط¨ظٹط§ظ†ط§طھ'), el('strong', { dir: 'ltr' }, fmtBytes(st.data_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'ط§ظ„ظپطµظˆظ„ ط§ظ„ظ…ط®ط²ظ†ط©'), el('strong', { dir: 'ltr' }, fmtBytes(st.chapters_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'ظ…ظ†ظ‡ط§ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط©'), el('strong', { dir: 'ltr' }, fmtBytes(st.originals_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'ط§ظ„ط£ط؛ظ„ظپط©'), el('strong', { dir: 'ltr' }, fmtBytes(st.covers_bytes))),
        el('div', { class: 'storage-row' }, el('span', {}, 'ظ‚ط§ط¹ط¯ط© ط§ظ„ط¨ظٹط§ظ†ط§طھ'), el('strong', { dir: 'ltr' }, fmtBytes(st.db_bytes))),
        el('div', { class: 'storage-path', dir: 'ltr' }, st.data_dir || '')
      );
    } catch (e) {
      storageBox.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  };
  loadStorage();
  const cleanupBtn = el('button', {
    class: 'btn btn-ghost btn-sm', type: 'button',
    title: 'ط­ط°ظپ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط§ظ„ظ…ط®ط²ظ†ط© ظ„ظ„ظپطµظˆظ„ ط§ظ„ظ…طھط±ط¬ظ…ط© ط§ظ„ظ‚ط¯ظٹظ…ط© (طھط¨ظ‚ظ‰ ط§ظ„طµظپط­ط§طھ ط§ظ„ط¹ط±ط¨ظٹط©)',
    onclick: async () => {
      if (!window.confirm('ط³ظٹطھظ… ط­ط°ظپ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط§ظ„ظ…ط®ط²ظ†ط© ظ„ظ„ظپطµظˆظ„ ط§ظ„ظ…طھط±ط¬ظ…ط© ط§ظ„ظ‚ط¯ظٹظ…ط©. ط§ظ„طµظپط­ط§طھ ط§ظ„ط¹ط±ط¨ظٹط© طھط¨ظ‚ظ‰ ط³ظ„ظٹظ…ط©طŒ ظˆطھظڈط¹ط§ط¯ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ط¹ظ†ط¯ ط·ظ„ط¨ظ‡ط§.')) return;
      cleanupBtn.disabled = true;
      try {
        const res = await api('/storage/cleanup', { method: 'POST', body: { keep_recent: Number(keepSelect.value) || 0 } });
        toast(`ط­ظڈط±ظ‘ط±طھ ${fmtBytes(res.freed_bytes)} ظ…ظ† ${res.chapters_cleaned} ظپطµظ„ظ‹ط§.`, 'success');
        await loadStorage();
      } catch (e) {
        toast(e.message, 'error');
      }
      cleanupBtn.disabled = false;
    },
  }, icon('trash'), 'طھظ†ط¸ظٹظپ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط§ظ„ظ‚ط¯ظٹظ…ط©');

  // ---- backup / restore ----
  const restoreInput = el('input', { type: 'file', accept: '.zip,application/zip', class: 'hidden' });
  const restoreBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => restoreInput.click() }, icon('sync'), 'ط§ط³طھط¹ط§ط¯ط© ظ†ط³ط®ط© ط§ط­طھظٹط§ط·ظٹط©');
  restoreInput.addEventListener('change', async () => {
    const file = restoreInput.files && restoreInput.files[0];
    restoreInput.value = '';
    if (!file) return;
    if (!window.confirm(`ط§ط³طھط¹ط§ط¯ط© آ«${file.name}آ»طں\nط³ظٹظڈط³طھط¨ط¯ظ„ ط§ظ„ظ…ظƒطھط¨ط© ظˆظ‚ط§ط¹ط¯ط© ط§ظ„ط¨ظٹط§ظ†ط§طھ ط§ظ„ط­ط§ظ„ظٹط© ط¨ظ…ط­طھظˆظ‰ ط§ظ„ظ†ط³ط®ط© ط§ظ„ط§ط­طھظٹط§ط·ظٹط©.`)) return;
    restoreBtn.disabled = true;
    restoreBtn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط§ظ„ط§ط³طھط¹ط§ط¯ط©â€¦');
    try {
      const buf = await file.arrayBuffer();
      const resp = await fetch(API + '/backup/restore', { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: buf });
      let payload = null;
      try { payload = await resp.json(); } catch { /* */ }
      if (!resp.ok) throw new Error((payload && payload.detail) || `ظپط´ظ„طھ ط§ظ„ط§ط³طھط¹ط§ط¯ط© (${resp.status})`);
      toast('ط§ط³طھظڈط¹ظٹط¯طھ ط§ظ„ظ†ط³ط®ط© ط§ظ„ط§ط­طھظٹط§ط·ظٹط© ط¨ظ†ط¬ط§ط­ â€” ط³ظ†ط¹ظٹط¯ طھط­ظ…ظٹظ„ ط§ظ„طھط·ط¨ظٹظ‚.', 'success');
      setTimeout(() => { try { location.reload(); } catch { /* */ } }, 700);
    } catch (e) {
      toast(e.message, 'error');
      restoreBtn.disabled = false;
      restoreBtn.replaceChildren(icon('sync'), 'ط§ط³طھط¹ط§ط¯ط© ظ†ط³ط®ط© ط§ط­طھظٹط§ط·ظٹط©');
    }
  });
  const backupBox = el('div', { class: 'inline-row wrap' },
    el('a', { class: 'btn btn-ghost btn-sm', href: '/api/backup', download: '', title: 'طھظ†ط²ظٹظ„ ظ…ظ„ظپ ZIP ظٹط­طھظˆظٹ ظ‚ط§ط¹ط¯ط© ط§ظ„ط¨ظٹط§ظ†ط§طھ ظˆط§ظ„ط£ط؛ظ„ظپط©' }, icon('download'), 'طھظ†ط²ظٹظ„ ظ†ط³ط®ط© ط§ط­طھظٹط§ط·ظٹط©'),
    restoreBtn,
    restoreInput
  );

  // ---- activity ----
  const activityBox = el('div', { class: 'activity-list' }, el('span', { class: 'setting-help' }, 'ط¬ط§ط±ظچ ط§ظ„طھط­ظ…ظٹظ„â€¦'));
  (async () => {
    try {
      const d = await api('/activity');
      const items = d.items || [];
      if (!items.length) {
        activityBox.replaceChildren(el('span', { class: 'setting-help' }, 'ظ„ط§ ظٹظˆط¬ط¯ ظ†ط´ط§ط· طھط±ط¬ظ…ط© ط¨ط¹ط¯.'));
        return;
      }
      activityBox.replaceChildren();
      const statusClass = { done: 'chip-ready', failed: 'chip-failed', running: 'chip-progress', queued: 'chip-progress', paused: 'chip-soft', cancelled: 'chip-soft' };
      for (const it of items) {
        const label = JOB_STATUS_LABEL[it.status] || it.status;
        activityBox.append(el('div', { class: 'activity-item' },
          el('span', { class: 'chip ' + (statusClass[it.status] || 'chip-soft') }, label),
          el('div', { class: 'activity-info' },
            el('div', { class: 'activity-title' }, `${it.manga_title || 'ظ…ط§ظ†ط؛ط§'} â€” ط§ظ„ظپطµظ„ ${it.number ?? 'طں'}`),
            el('div', { class: 'activity-msg' + (it.error ? ' is-error' : '') }, it.error || it.message || ''),
          ),
          el('span', { class: 'activity-time', dir: 'ltr' }, fmtDate(it.finished_at || it.created_at))
        ));
      }
    } catch (e) {
      activityBox.replaceChildren(el('span', { class: 'setting-help' }, e.message));
    }
  })();

  const saveBtn = el('button', { class: 'btn btn-primary', type: 'button' }, icon('check'), 'ط­ظپط¸ ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ');

  const modal = el('div', { class: 'modal modal-wide', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'settings-title' },
    el('div', { class: 'modal-head' },
      el('div', {},
        el('h2', { class: 'modal-title', id: 'settings-title' }, 'ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ'),
        el('p', { class: 'modal-sub', style: { marginBottom: 0 } }, 'طھط­ظƒظ‘ظ… ظپظٹ ظ…طھط§ط¨ط¹ط© ط§ظ„ظپطµظˆظ„ ظˆطھط±ط¬ظ…طھظ‡ط§ ظˆط´ظƒظ„ ط§ظ„ظ†طµظˆطµ ظˆظ†ط³ط® ط§ظ„ط§ط­طھظٹط§ط·.')
      ),
      el('button', { class: 'modal-close', type: 'button', 'aria-label': 'ط¥ط؛ظ„ط§ظ‚', onclick: closeModal }, icon('x'))
    ),
    settingsSection('ط§ظ„ظ…طھط§ط¨ط¹ط© ظˆط§ظ„طھط±ط¬ظ…ط©',
      settingRow('طھط±ط¬ظ…ط© ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© طھظ„ظ‚ط§ط¦ظٹظ‹ط§', 'ظٹط³ط±ظٹ ظ‡ط°ط§ ط§ظ„ط®ظٹط§ط± ط¹ظ„ظ‰ ط§ظ„ظ…ط§ظ†ط؛ط§ ط§ظ„طھظٹ طھط¶ظٹظپظ‡ط§ ظ„ط§ط­ظ‚ظ‹ط§. ظ„ظƒظ„ ظ…ط§ظ†ط؛ط§ ظ…ظپطھط§ط­ظ‡ط§ ط§ظ„ط®ط§طµ ظپظٹ طµظپط­طھظ‡ط§.',
        el('label', { class: 'switch' }, auto, el('span', { class: 'switch-track' }))),
      settingRow('ظپط§طµظ„ ظپط­طµ ط§ظ„ظ…طµط¯ط±', 'ظƒظ… ط¯ظ‚ظٹظ‚ط© ظ†ظ†طھط¸ط± ط¨ظٹظ† ظƒظ„ ظپط­طµ ظˆط¢ط®ط± ظ„ط§ظƒطھط´ط§ظپ ط§ظ„ظپطµظˆظ„ ط§ظ„ط¬ط¯ظٹط¯ط© (ط§ظ„ط­ط¯ ط§ظ„ط£ط¯ظ†ظ‰ ط¯ظ‚ظٹظ‚طھط§ظ†).',
        el('div', { class: 'field' }, poll)),
      settingRow('ظ…ط²ظˆظ‘ط¯ ط§ظ„طھط±ط¬ظ…ط©', 'ط¥ظ† ظپط´ظ„ ط§ظ„ظ…ط²ظˆظ‘ط¯ ط§ظ„ط£ط³ط§ط³ظٹ ظ†ظ†طھظ‚ظ„ طھظ„ظ‚ط§ط¦ظٹظ‹ط§ ط¥ظ„ظ‰ ط§ظ„ط¨ط¯ظٹظ„. طھظڈط±ط³ظ„ ظ†طµظˆطµ ط§ظ„ط­ظˆط§ط± ظپظ‚ط· ط¥ظ„ظ‰ ط®ط¯ظ…ط© ط§ظ„طھط±ط¬ظ…ط©.',
        el('div', { class: 'field' }, provider)),
      llmBox
    ),
    settingsSection('ط´ظƒظ„ ط§ظ„ظ†طµظˆطµ ط§ظ„ط¹ط±ط¨ظٹط© ظپظٹ ط§ظ„طµظپط­ط§طھ',
      settingRow('ط®ط· ط§ظ„طھط±ط¬ظ…ط©', 'ظٹظڈط·ط¨ظژظ‘ظ‚ ط¹ظ„ظ‰ ط§ظ„ظپطµظˆظ„ ط§ظ„ظ…طھط±ط¬ظ…ط© ظ„ط§ط­ظ‚ظ‹ط§طŒ ظˆظٹظ…ظƒظ† ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„ظپطµظˆظ„ ط§ظ„ظ‚ط¯ظٹظ…ط© ظ…ظ† ط²ط± آ«ط¥ط¹ط§ط¯ط© ط±ط³ظ… ط§ظ„ظ…طھط±ط¬ظ…آ» ظپظٹ طµظپط­ط© ط§ظ„ظ…ط§ظ†ط؛ط§.',
        el('div', { class: 'field' }, fontSelect)),
      settingRow('ط­ط¬ظ… ط§ظ„ظ†طµ', 'طھظƒط¨ظٹط± ط£ظˆ طھطµط؛ظٹط± ط§ظ„ظ†طµ ط¯ط§ط®ظ„ ط§ظ„ظپظ‚ط§ط¹ط§طھ ظ†ط³ط¨ط©ظ‹ ط¥ظ„ظ‰ ط­ط¬ظ… ط§ظ„ظ†طµ ط§ظ„ط£طµظ„ظٹ.',
        el('div', { class: 'inline-row' }, scale, scaleOut)),
      settingRow('ط£طµط؛ط± ط­ط¬ظ… ط®ط· ظ…ط³ظ…ظˆط­', 'ط¥ظ† ظ„ظ… ظٹطھظ‘ط³ط¹ ط§ظ„ظ†طµ ط¯ط§ط®ظ„ ط§ظ„ظپظ‚ط§ط¹ط© ط¯ظˆظ† ط§ظ„ظ†ط²ظˆظ„ ط¹ظ† ظ‡ط°ط§ ط§ظ„ط­ط¬ظ… طھظڈطھط±ظƒ ط§ظ„ظپظ‚ط§ط¹ط© ط§ظ„ط£طµظ„ظٹط© ظƒظ…ط§ ظ‡ظٹ ط¨ط¯ظ„ ط·ظ…ط³ ط§ظ„ط±ط³ظ….',
        el('div', { class: 'field' }, minFont)),
      settingRow('ط§ظ„ظƒطھط§ط¨ط© ظپظˆظ‚ ط§ظ„ط±ط³ظ…', 'طھظڈظ…ط³ط­ ط§ظ„ط­ط±ظˆظپ ط§ظ„ط£طµظ„ظٹط© ظ…ظ† ط§ظ„ظپظ‚ط§ط¹ط§طھ ظˆط§ظ„ظ…ط³ط§ط­ط§طھ ط§ظ„ط³ط§ط¯ط© ظˆطھظڈظƒطھط¨ ط§ظ„ط¹ط±ط¨ظٹط© ظ…ظƒط§ظ†ظ‡ط§ ظ…ط¨ط§ط´ط±ط© ط¨ظ„ط§ ظ…ط±ط¨ط¹ط§طھ. ط§ظ„ط´ط¹ط§ط±ط§طھ ظˆط§ظ„ط¹ظ†ط§ظˆظٹظ† ط§ظ„ظپظ†ظٹط© ظˆط­ظ‚ظˆظ‚ ظپط±ظ‚ ط§ظ„طھط±ط¬ظ…ط© طھظڈطھط±ظƒ ظƒظ…ط§ ظ‡ظٹطŒ ظˆظ„ط§ طھظڈط±ط³ظ… ظپظˆظ‚ ط±ط³ظ… ظ…ط²ط¯ط­ظ….',
        el('div', { class: 'field' }, el('span', { class: 'chip chip-soft' }, 'ظ…ط³ط­ ط§ظ„ظ†طµ ط§ظ„ط£طµظ„ظٹ ط«ظ… ظƒطھط§ط¨ط© ط§ظ„ط¹ط±ط¨ظٹط©')))
    ),
    settingsSection('ط§ظ„ط¥ط´ط¹ط§ط±ط§طھ ظˆط§ظ„طھط´ط؛ظٹظ„',
      settingRow('ط¥ط´ط¹ط§ط±ط§طھ ط§ظ„ظ…طھطµظپط­', 'ظ†ظڈظ†ط¨ظ‘ظ‡ظƒ ط¹ظ†ط¯ ظ†ط²ظˆظ„ ظپطµظˆظ„ ط¬ط¯ظٹط¯ط© ط£ظˆ ط§ظƒطھظ…ط§ظ„ طھط±ط¬ظ…ط© ظپطµظ„ ظˆط£ظ†طھ ط¹ظ„ظ‰ طµظپط­ط© ط§ظ„ظ…ظƒطھط¨ط©.', notifBox),
      settingRow('ط§ظ„طھط´ط؛ظٹظ„ ط§ظ„طھظ„ظ‚ط§ط¦ظٹ ظ…ط¹ ظˆظٹظ†ط¯ظˆط²', 'ظٹط´ط؛ظ‘ظ„ ط­ظگط¨ظ’ط± ظپظٹ ط§ظ„ط®ظ„ظپظٹط© ظپظˆط± طھط³ط¬ظٹظ„ ط§ظ„ط¯ط®ظˆظ„ ط¯ظˆظ† ظپطھط­ ظ†ط§ظپط°ط©.', autoStartBox)
    ),
    settingsSection('ط§ظ„ظ…ط³ط§ط­ط© ظˆط§ظ„طھط®ط²ظٹظ†',
      settingRow('ط§ظ„ظ…ط³ط§ط­ط© ط§ظ„ظ…ط³طھط®ط¯ظ…ط©', 'ط§ظ„طµظپط­ط§طھ ط§ظ„ط¹ط±ط¨ظٹط© ظˆط§ظ„ط£طµظ„ظٹط© طھظڈط­ظپط¸ ط¯ط§ط®ظ„ ظ…ط¬ظ„ط¯ data. ط­ط°ظپ ط§ظ„طµظپط­ط§طھ ط§ظ„ط£طµظ„ظٹط© ط§ظ„ظ‚ط¯ظٹظ…ط© ظ„ط§ ظٹط¤ط«ط± ط¹ظ„ظ‰ ط§ظ„ظ‚ط±ط§ط،ط© ط¨ط§ظ„ط¹ط±ط¨ظٹط©.',
        el('div', { class: 'inline-row wrap' }, keepSelect, cleanupBtn)),
      storageBox
    ),
    settingsSection('ط§ظ„ظ†ط³ط® ط§ظ„ط§ط­طھظٹط§ط·ظٹ ظˆط§ظ„ط§ط³طھط¹ط§ط¯ط©',
      settingRow('ظ†ط³ط®ط© ظƒط§ظ…ظ„ط© ظ…ظ† ط§ظ„ظ…ظƒطھط¨ط©', 'ظ…ظ„ظپ ZIP ظˆط§ط­ط¯ ظٹط­طھظˆظٹ ظ‚ط§ط¹ط¯ط© ط§ظ„ط¨ظٹط§ظ†ط§طھ (ط§ظ„ظ…ظƒطھط¨ط©طŒ ط§ظ„طھظ‚ط¯ظ‘ظ…طŒ ط§ظ„ظ‚ط§ظ…ظˆط³طŒ ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ) ظˆظƒظ„ ط§ظ„ط£ط؛ظ„ظپط©. طµظپط­ط§طھ ط§ظ„ظپطµظˆظ„ ظ„ط§ طھظڈط¶ظ…ظژظ‘ظ†.',
        backupBox)
    ),
    settingsSection('ط³ط¬ظ„ ط§ظ„ظ†ط´ط§ط·', activityBox),
    el('div', { class: 'modal-foot' },
      el('span', { class: 'modal-note' }, 'ظƒظ„ ط´ظٹط، ظٹط¹ظ…ظ„ ظ…ط­ظ„ظٹظ‹ط§ ط¹ظ„ظ‰ ط¬ظ‡ط§ط²ظƒ: ط§ظ„طµظˆط± ظˆط§ظ„طھط±ط¬ظ…ط§طھ ظˆظ‚ط§ط¹ط¯ط© ط§ظ„ط¨ظٹط§ظ†ط§طھ ظپظٹ ظ…ط¬ظ„ط¯ data ط¯ط§ط®ظ„ ط§ظ„ظ…ط´ط±ظˆط¹.'),
      saveBtn
    )
  );

  saveBtn.addEventListener('click', async () => {
    const minutes = Number(poll.value);
    if (!Number.isFinite(minutes) || minutes < 2) {
      toast('ظپط§طµظ„ ط§ظ„ظپط­طµ ظٹط¬ط¨ ط£ظ† ظٹظƒظˆظ† ط¯ظ‚ظٹظ‚طھظٹظ† ط¹ظ„ظ‰ ط§ظ„ط£ظ‚ظ„.', 'error');
      poll.focus();
      return;
    }
    if (provider.value === 'llm' && (!llmBase.value.trim() || !llmModel.value.trim())) {
      toast('ظ„طھط´ط؛ظٹظ„ ظ…ط²ظˆظ‘ط¯ ط§ظ„ط°ظƒط§ط، ط§ظ„ط§طµط·ظ†ط§ط¹ظٹ ط£ط¯ط®ظ„ ط¹ظ†ظˆط§ظ† ط§ظ„ط®ط¯ظ…ط© ظˆط§ط³ظ… ط§ظ„ظ†ظ…ظˆط°ط¬.', 'error');
      (llmBase.value.trim() ? llmModel : llmBase).focus();
      return;
    }
    saveBtn.disabled = true;
    saveBtn.replaceChildren(icon('sync', 'spin'), 'ط¬ط§ط±ظچ ط§ظ„ط­ظپط¸â€¦');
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
      toast('ط­ظڈظپط¸طھ ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ.', 'success');
      closeModal();
    } catch (e) {
      toast(e.message, 'error');
      saveBtn.disabled = false;
      saveBtn.replaceChildren(icon('check'), 'ط­ظپط¸ ط§ظ„ط¥ط¹ط¯ط§ط¯ط§طھ');
    }
  });

  mountModal(modal);
  setTimeout(() => { try { modal.querySelector('.modal-close').focus(); } catch { /* */ } }, 30);
}

/* --------------------------------------------------------------------------
   Boot
   -------------------------------------------------------------------------- */

document.getElementById('nav-settings').addEventListener('click', openSettings);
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

// ---- PWA: service worker + install prompt ----
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* offline shell is optional */ });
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
  toast('ط«ظڈط¨ظ‘طھ ط­ظگط¨ظ’ط± ظƒطھط·ط¨ظٹظ‚ ط¹ظ„ظ‰ ط¬ظ‡ط§ط²ظƒ.', 'success');
});

state.route = parseRoute();
render();
