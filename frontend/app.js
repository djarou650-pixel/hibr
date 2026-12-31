'use strict';

/* ==========================================================================
   حِبْر — Hibr frontend (vanilla SPA, RTL)
   ========================================================================== */

const API_BASE = window.HIBR_API_BASE || '';
const API = API_BASE + '/api';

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

async function api(path, { method = 'GET', body } = {}, retried = false) {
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
    if (requestPin(data.detail)) return api(path, { method, body }, true);
    const pinErr = new Error(data.detail || 'هذا الخادم محمي برمز دخول');
    pinErr.status = resp.status;
    throw pinErr;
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

function displayTitle(m) {
  if (!m) return 'بدون عنوان';
  return (m.title && m.title.trim()) || m.title_ar || 'بدون عنوان';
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

function coverNode(manga) {
  const title = displayTitle(manga);
  const fallback = () => el('div', { class: 'cover-fallback', 'aria-hidden': 'true' }, firstLetter(manga.title_ar || title));
  const src = manga.cover_url || manga.cover_remote;
  if (!src) return fallback();
  const img = el('img', {
    src,
    alt: `غلاف ${title}`,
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
    return el('img', { class: cls, src: user.avatar_url, alt: '', loading: 'lazy' });
  }
  const name = (user && user.username) || 'ح';
  let hash = 0;
  for (const ch of name) hash = (hash * 31 + ch.codePointAt(0)) % 360;
  return el('span', { class: cls + ' avatar-letter',
    style: { background: `hsl(${hash} 45% 38%)` } }, firstLetter(name));
}

function updateAccountNav() {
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
  };

  const drawVerify = (verification) => {
    const code = el('input', { class: 'auth-input code-input', type: 'text', inputmode: 'numeric',
      autocomplete: 'one-time-code', maxlength: '6', placeholder: 'رمز التأكيد (6 أرقام)',
      'aria-label': 'رمز التأكيد' });
    const error = el('div', { class: 'error-box hidden' }, icon('alert'), el('div', {}));
    const submit = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' }, 'تأكيد البريد');
    const resend = el('button', { class: 'btn btn-ghost auth-submit', type: 'button' }, 'إعادة إرسال الرمز');
    const later = el('button', { class: 'btn btn-ghost auth-submit', type: 'button' }, 'سأؤكد لاحقًا');
    const showError = (msg) => { error.classList.remove('hidden'); error.lastChild.textContent = msg; };
    submit.addEventListener('click', async () => {
      submit.disabled = true;
      try {
        const d = await api('/auth/verify-email', { method: 'POST', body: { code: code.value.trim() } });
        state.user = d.user;
        updateAccountNav();
        closeModal();
        toast('تم تأكيد بريدك الإلكتروني ✓', 'success');
      } catch (e) { showError(e.message); submit.disabled = false; }
    });
    resend.addEventListener('click', async () => {
      resend.disabled = true;
      try {
        await api('/auth/resend-code', { method: 'POST' });
        toast('أُرسل رمز جديد إلى بريدك.', 'success');
      } catch (e) { showError(e.message); }
      resend.disabled = false;
    });
    later.addEventListener('click', closeModal);
    const note = verification && verification.sent
      ? `أرسلنا رمز تأكيد إلى ${state.user.email}. أدخله هنا لتفعيل إشعارات البريد.`
      : 'حسابك جاهز للاستخدام. تأكيد البريد غير متاح حاليًا على الخادم، ويمكنك إكماله لاحقًا من ملفك الشخصي.';
    body.replaceChildren(
      el('div', { class: 'auth-profile' }, avatarNode(state.user, 'avatar avatar-lg'),
        el('div', {}, el('b', {}, state.user.username),
          el('div', { class: 'modal-note' }, note))),
      error, code, submit, resend, later);
    code.focus();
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
      'اكتب اسم المستخدم أو بريدك، وسنرسل رمزًا إلى بريدك المؤكد إن وُجد حساب به.');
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
        note.textContent = d.message || 'إن وُجد حساب بهذا الاسم أو البريد وله بريد مؤكد، فقد أرسلنا إليه رمزًا.';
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
      placeholder: 'البريد الإلكتروني (Gmail مثلًا)', 'aria-label': 'البريد الإلكتروني', dir: 'ltr' });
    const password = el('input', { class: 'auth-input', type: 'password',
      autocomplete: isLogin ? 'current-password' : 'new-password',
      placeholder: 'كلمة المرور (8 أحرف على الأقل)', 'aria-label': 'كلمة المرور' });
    const error = el('div', { class: 'error-box hidden' }, icon('alert'), el('div', {}));
    const submit = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' },
      isLogin ? 'تسجيل الدخول' : 'إنشاء الحساب');
    const doSubmit = async () => {
      submit.disabled = true;
      error.classList.add('hidden');
      try {
        const payload = { username: username.value.trim(), password: password.value };
        if (!isLogin) payload.email = email.value.trim();
        const d = await api(isLogin ? '/auth/login' : '/auth/register',
          { method: 'POST', body: payload });
        finishLogin(d, isLogin);
        if (!isLogin && !d.user.email_verified) drawVerify(d.email_verification);
        else closeModal();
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
      error, username, isLogin ? null : email, password, submit,
      isLogin ? el('button', { type: 'button', class: 'auth-forgot',
        onclick: () => drawForgot(username.value.trim()) }, 'نسيت كلمة المرور؟') : null,
      el('p', { class: 'modal-note' }, isLogin
        ? 'يمكنك الدخول باسم المستخدم أو ببريدك الإلكتروني.'
        : 'سنرسل رمز تأكيد إلى بريدك. أول حساب يُنشأ على هذا الخادم يرث المكتبة وتقدم القراءة الحاليين.'));
    username.focus();
  };

  if (state.user) {
    const profileBtn = el('button', { class: 'btn btn-primary btn-lg auth-submit', type: 'button' },
      'الملف الشخصي ومستوى القراءة');
    profileBtn.addEventListener('click', () => { closeModal(); location.hash = '#/profile'; });
    const logout = el('button', { class: 'btn btn-danger-ghost btn-lg auth-submit', type: 'button' }, 'تسجيل الخروج');
    logout.addEventListener('click', async () => {
      try { await api('/auth/logout', { method: 'POST' }); } catch { /* */ }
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
    });
    body.replaceChildren(
      el('div', { class: 'auth-profile' }, avatarNode(state.user, 'avatar avatar-lg'),
        el('div', {}, el('b', {}, state.user.username),
          el('div', { class: 'modal-note' },
            state.user.email
              ? state.user.email + (state.user.email_verified ? ' ✓ مؤكد' : ' — غير مؤكد بعد')
              : 'لم تضف بريدًا إلكترونيًا بعد'))),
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
};

function parseRoute() {
  const raw = (location.hash || '').replace(/^#/, '') || '/';
  const path = raw.split('?')[0];
  const parts = path.split('/').filter(Boolean);
  if (parts[0] === 'profile') return { name: 'profile' };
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
  if (name === 'profile') renderProfileView();
  else if (name === 'manga') renderDetailView();
  else if (name === 'read') renderReaderView();
  else renderLibraryView();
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
  app.replaceChildren(el('div', { class: 'view' },
    el('div', { class: 'loading-block' }, el('div', { class: 'spinner' }), 'جارٍ تحميل ملفك…')));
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
        user.is_admin ? el('span', { class: 'admin-badge' }, 'مشرف') : null),
      el('p', { class: 'modal-note' },
        `عضو منذ ${fmtDate(user.created_at)}`,
        user.email ? ` · ${user.email}${user.email_verified ? ' ✓' : ''}` : ''),
      el('div', { class: 'profile-actions' },
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button',
          onclick: () => fileInput.click() }, icon('edit'), 'تغيير الصورة'),
        removeAvatar,
        el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('book'), 'مكتبتي')))));
  view.append(levelCard, statsGrid);

  // ---- email + notifications settings ----
  const emailBox = el('section', { class: 'profile-card' },
    el('h3', { class: 'profile-card-title' }, 'البريد الإلكتروني والإشعارات'));
  if (user.email && user.email_verified) {
    emailBox.append(el('p', { class: 'modal-note' }, `بريدك ${user.email} مؤكد ✓`));
  } else {
    const emailInput = el('input', { class: 'auth-input', type: 'email', dir: 'ltr',
      placeholder: 'name@gmail.com', value: user.email || '', 'aria-label': 'البريد الإلكتروني' });
    const codeInput = el('input', { class: 'auth-input code-input', type: 'text', inputmode: 'numeric',
      maxlength: '6', placeholder: 'رمز التأكيد', 'aria-label': 'رمز التأكيد' });
    const sendBtn = el('button', { class: 'btn btn-primary btn-sm', type: 'button' },
      user.email ? 'إعادة إرسال الرمز' : 'إضافة البريد وإرسال الرمز');
    sendBtn.addEventListener('click', async () => {
      sendBtn.disabled = true;
      try {
        const d = await api('/me/email', { method: 'POST', body: { email: emailInput.value.trim() } });
        state.user = d.user;
        toast(d.email_verification && d.email_verification.sent
          ? 'أُرسل رمز التأكيد إلى بريدك.'
          : 'حُفظ بريدك. إرسال الرمز غير متاح حاليًا على الخادم.', 'success');
        renderProfileView();
      } catch (e) { toast(e.message, 'error'); sendBtn.disabled = false; }
    });
    const verifyBtn = el('button', { class: 'btn btn-ghost btn-sm', type: 'button' }, 'تأكيد الرمز');
    verifyBtn.addEventListener('click', async () => {
      try {
        const d = await api('/auth/verify-email', { method: 'POST', body: { code: codeInput.value.trim() } });
        state.user = d.user;
        toast('تم تأكيد بريدك ✓', 'success');
        renderProfileView();
      } catch (e) { toast(e.message, 'error'); }
    });
    emailBox.append(
      el('p', { class: 'modal-note' }, user.email
        ? 'بريدك غير مؤكد بعد. أكّده لتفعيل إشعارات الفصول الجديدة على بريدك.'
        : 'أضف بريدك (Gmail مثلًا) لتأكيد حسابك واستقبال إشعارات الفصول الجديدة.'),
      el('div', { class: 'profile-inline' }, emailInput, sendBtn),
      user.email ? el('div', { class: 'profile-inline' }, codeInput, verifyBtn) : null);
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
  view.append(emailBox);
  if (user.is_admin) view.append(buildAdminReportsSection());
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
    el('div', { class: 'hero-eyebrow' }, 'قارئ مانغا عربي · يعمل محليًا'),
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
  } catch {
    state.home = null;
  }
  state.homeLoading = false;
  if (state.route.name === 'library' && state.search.results === null && !state.search.loading) {
    renderLibraryRegion();
  }
}

function renderHomeSection(title, items, opts = {}) {
  if (!items || !items.length) return null;
  const row = el('div', { class: 'home-row' });
  items.forEach((item, idx) => {
    const card = el('article', { class: 'manga-card home-card' });
    const cover = el('div', { class: 'cover-wrap' }, coverNode(item));
    if (opts.rank) cover.append(el('span', { class: 'rank-badge' }, String(idx + 1)));
    if (item.in_library) cover.append(el('span', { class: 'badge' }, icon('check'), 'في مكتبتي'));
    if (item.favorite) cover.append(el('span', { class: 'badge badge-fav' }, '★ مفضلة'));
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
  return el('section', { class: 'home-section' },
    el('div', { class: 'section-head' },
      el('h2', { class: 'section-title' }, title,
        el('span', { class: 'section-count' }, `${items.length}`)),
      opts.note ? el('span', { class: 'chip chip-soft' }, opts.note) : null),
    row);
}

function renderHomeSections() {
  const wrap = el('div', {});
  const home = state.home;
  if (!home) {
    wrap.append(el('div', { class: 'manga-grid' }, Array.from({ length: 6 }, () =>
      el('div', {}, el('div', { class: 'skeleton skeleton-cover' }),
        el('div', { class: 'skeleton skeleton-line', style: { width: '80%' } })))));
    return wrap;
  }
  if (home.stale) wrap.append(staleBanner(home.message));
  const featured = (home.featured || [])[0];
  if (featured) {
    wrap.append(el('section', { class: 'featured' },
      el('div', { class: 'featured-backdrop',
        style: featured.cover_url ? { backgroundImage: `url("${featured.cover_url}")` } : {} }),
      el('div', { class: 'featured-inner' },
        el('div', { class: 'featured-cover' }, coverNode(featured)),
        el('div', { class: 'featured-info' },
          el('div', { class: 'hero-eyebrow' }, 'الأكثر شعبية الآن'),
          el('h2', { class: 'featured-title' }, displayTitle(featured)),
          el('p', { class: 'featured-sub' }, 'ابدأ من هنا: أعمال عربية يقرأها الجميع، وفصول تفتح بسرعة صفحة صفحة.'),
          el('button', { class: 'btn btn-primary btn-lg', type: 'button',
            onclick: () => (featured.in_library ? openManga(featured.id) : addManga(featured)) },
            icon('play'), featured.in_library ? 'تابع القراءة' : 'أضف وابدأ القراءة')))));
  }
  const continueSection = renderContinueSection(state.library.continueItems);
  if (continueSection) wrap.append(continueSection);
  if (!state.user) {
    wrap.append(el('section', { class: 'account-cta' },
      el('div', {}, el('h3', {}, 'أنشئ حسابك مجانًا'),
        el('p', {}, 'حتى تجد المانغا التي بدأت قراءتها وتكملها، وتعرف ما أنهيته وما تفضّله.')),
      el('button', { class: 'btn btn-primary', type: 'button', onclick: () => openAuthModal('register') },
        'إنشاء حساب')));
  }
  const popular = renderHomeSection('الأكثر شعبية', home.popular, { rank: true, note: 'الأكثر قراءة' });
  if (popular) wrap.append(popular);
  const latest = renderHomeSection('أحدث التحديثات', home.latest, { note: 'فصول جديدة' });
  if (latest) wrap.append(latest);
  if ((home.genres || []).length) {
    wrap.append(el('section', { class: 'home-section' },
      el('div', { class: 'section-head' }, el('h2', { class: 'section-title' }, 'تصفح حسب التصنيف')),
      el('div', { class: 'genre-chips' }, home.genres.map((g) =>
        el('button', { class: 'genre-chip', type: 'button',
          onclick: () => { state.search.q = g; doSearch(g); } }, g)))));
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

async function addManga(item) {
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
  return el('div', { class: 'continue-section' },
    el('h3', { class: 'subhead' }, icon('book'), 'متابعة القراءة'),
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

  const head = el('div', { class: 'section-head' },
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
    el('div', { class: 'modal-body' }, body),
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

async function renderDetailView() {
  document.title = 'حِبْر — تفاصيل المانغا';
  const app = document.getElementById('app');
  const id = state.route.id;
  const back = el('div', { class: 'detail-top' }, el('a', { class: 'btn btn-ghost btn-sm', href: '#/' }, icon('arrow-right'), 'المكتبة'));
  app.replaceChildren(el('div', { class: 'view' }, back, el('div', { class: 'loading-block' }, el('div', { class: 'spinner' }), 'جارٍ تحميل المانغا…')));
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
  (d.tags || []).slice(0, 8).forEach((t) => chips.push(el('span', { class: 'chip chip-soft' }, t)));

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
  const delBtn = el('button', { class: 'btn btn-danger-ghost btn-sm', type: 'button', onclick: () => removeFromDetail(d) }, icon('trash'), 'إزالة');
  const untranslated = Number(d.stats.untranslated) || 0;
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
          el('span', { class: 'stat' }, el('b', {}, String(d.stats.total)), 'فصلًا'),
          el('span', { class: 'stat' }, el('b', {}, String(d.stats.translated)), 'جاهز للقراءة'),
          d.stats.new > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.new)), 'جديد') : null,
          d.stats.translating > 0 ? el('span', { class: 'stat' }, el('b', {}, String(d.stats.translating)), 'قيد الترجمة') : null
        ),
        el('div', { class: 'detail-actions' },
          statusSelect, favBtn,
          syncBtn,
          isArabicSource ? null : bulkBtn,
          moreBtn,
          isArabicSource ? null : glossaryBtn,
          isArabicSource ? null : rerenderBtn,
          isArabicSource ? null : el('label', { class: 'switch', title: 'ترجمة الفصول الجديدة تلقائيًا عند نزولها' }, autoSwitch, el('span', { class: 'switch-track' }), el('span', {}, 'ترجمة تلقائية للفصول الجديدة')),
          delBtn
        ),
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
        ? 'لم نعثر على فصول منشورة لهذا العمل حتى الآن. اضغط «مزامنة الآن» لاحقًا للتحقق مجددًا.'
        : 'لا توجد فصول عربية لهذا العمل بعد. اضغط «مزامنة الآن» لاحقًا.')
    ));
    view.append(renderCommentsSection(d));
    return view;
  }

  const list = el('div', { class: 'chapter-list' });
  let shownChapters = 0;
  const renderChapterBatch = () => {
    const next = chapters.slice(shownChapters, shownChapters + 60);
    for (const ch of next) list.append(buildChapterRow(ch, d));
    shownChapters += next.length;
    if (shownChapters < chapters.length) {
      const more = el('button', { class: 'btn btn-ghost', type: 'button', style: { margin: '14px auto', display: 'block' },
        onclick: () => { more.remove(); renderChapterBatch(); } },
        `عرض المزيد من الفصول (${chapters.length - shownChapters} متبقٍ)`);
      list.append(more);
    }
  };
  renderChapterBatch();
  view.append(list);

  view.append(el('p', { class: 'modal-note', style: { marginTop: '18px', textAlign: 'center' } },
    isArabicSource
      ? 'الفصول بترجمة عربية جاهزة كما نشرها فريق الترجمة الأصلي، والمحتوى مملوك لأصحابه. تُجلب الصفحات عند فتح الفصل أول مرة ثم تُحفظ للقراءة دون اتصال.'
      : 'اضغط على أي فصل لقراءته.'));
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
    title: author.is_banned ? 'رفع الحظر عن هذا الكاتب' : 'حظر هذا الكاتب (مشرف)',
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
      'أنت مشرف: راجع البلاغات المعلّقة، ثم تجاهل البلاغ أو احذف التعليق أو احظر كاتبه.'),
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

function renderCommentsSection(d) {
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
      c.user.is_admin ? el('span', { class: 'admin-badge' }, 'مشرف') : null,
      c.user.is_banned ? el('span', { class: 'banned-badge' }, 'محظور') : null,
      el('span', { class: 'level-badge' }, `${c.user.level_icon || ''} ${c.user.level_title || ''}`),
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
        title: c.mine ? 'حذف تعليقي' : 'حذف التعليق (مشرف)', onclick: async () => {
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
      const data = await api(`/manga/${encodeURIComponent(d.id)}/comments?limit=30&offset=${offset}`);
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
      placeholder: 'شارك رأيك في هذه المانغا…', 'aria-label': 'اكتب تعليقًا' });
    const post = el('button', { class: 'btn btn-primary btn-sm', type: 'button' }, 'نشر التعليق');
    post.addEventListener('click', async () => {
      const text = input.value.trim();
      if (!text) { input.focus(); return; }
      post.disabled = true;
      try {
        await api(`/manga/${encodeURIComponent(d.id)}/comments`,
          { method: 'POST', body: { body: text } });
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
      el('h2', { class: 'section-title' }, 'التعليقات', count)),
    composer, list, moreBtn);
  load(true);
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

  const top = el('div', { class: 'reader-top' },
    el('a', { class: 'reader-btn', href: manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/', 'aria-label': 'العودة إلى صفحة المانغا', title: 'العودة' }, icon('arrow-right')),
    el('div', { class: 'reader-title' },
      el('strong', {}, `الفصل ${ch.number}${ch.title ? ` — ${ch.title}` : ''}`),
      el('span', {}, `${displayTitle(manga)}${manga.position ? ` · الفصل ${manga.position} من ${manga.chapters_total}` : ''}`)
    ),
    el('div', { class: 'reader-tools' }, modePagesBtn, modeScrollBtn, zoomBtn, spreadBtn, dirBtn, origBtn, downloadBtn, editorBtn, translateBtn)
  );

  // ---- main stage ----
  const stage = el('div', { class: 'reader-stage', id: 'reader-stage' });
  const banner = el('div', { class: 'reader-banner hidden' });
  const main = el('div', { class: 'reader-main' }, stage, banner);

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
    ch.prev_id ? el('a', { class: 'reader-btn', href: `#/read/${ch.prev_id}`, title: 'الفصل السابق', 'aria-label': 'الفصل السابق' }, icon('chevron-right')) : null);
  const endActions = el('div', { class: 'reader-end-actions' },
    el('button', { class: 'reader-btn wide', type: 'button', title: 'العودة إلى قائمة الفصول', onclick: () => { location.hash = manga.id ? `#/manga/${encodeURIComponent(manga.id)}` : '#/'; } }, icon('book'), el('span', {}, 'الفصول')),
    ch.next_id ? el('a', { class: 'reader-btn cta wide', href: `#/read/${ch.next_id}`, title: 'الفصل التالي' }, icon('chevron-left'), el('span', {}, 'الفصل التالي')) : null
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

  // prefetch next pages
  const step = second != null ? 2 : 1;
  for (let k = 1; k <= 4; k++) {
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
    const img = el('img', { alt: `صفحة ${i + 1}`, draggable: false, decoding: 'async' });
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
   Boot
   -------------------------------------------------------------------------- */

document.getElementById('nav-settings').addEventListener('click', openSettings);
document.getElementById('nav-account')?.addEventListener('click', () => { if (state.user) location.hash = '#/profile'; else openAuthModal('login'); });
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

// ---- PWA: service worker + install prompt ----
if ('serviceWorker' in navigator && !window.HIBR_NO_SW) {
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
  toast('ثُبّت حِبْر كتطبيق على جهازك.', 'success');
});

state.route = parseRoute();
render();
