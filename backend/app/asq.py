"""Arabic manga source adapter: العاشق (3asq).

Reads the public HTML of the site to list Arabic-translated manga, their
chapters and the chapter page images. This is an unofficial aggregator with no
public API; the adapter is a personal convenience, carries no affiliation with
the site or publishers, and can be pointed elsewhere with HIBR_ASQ_BASE_URL.
"""
from __future__ import annotations

import contextlib
import contextvars
import html
import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

import httpx

from .config import REQUEST_TIMEOUT, SOURCE_PAGE_DELAY, USER_AGENT

logger = logging.getLogger("hibr.asq")

BASE_URL = os.getenv("HIBR_ASQ_BASE_URL", "https://3asq.online").rstrip("/")
PREFIX = "asq:"

_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_SLUG_RE = re.compile(r"^[^\s/?#&]{1,200}$")

_STATUS_MAP = {
    "مستمرة": "ongoing",
    "مستمر": "ongoing",
    "جارية": "ongoing",
    "قيد النشر": "ongoing",
    "قيد الإصدار": "ongoing",
    "مكتملة": "completed",
    "مكتمل": "completed",
    "منتهية": "completed",
    "انتهت": "completed",
    "متوقفة": "hiatus",
    "متوقف": "hiatus",
    "متوقفة مؤقتًا": "hiatus",
    "ملغاة": "cancelled",
    "ملغية": "cancelled",
    "ملغي": "cancelled",
    "ongoing": "ongoing",
    "on-going": "ongoing",
    "completed": "completed",
    "complete": "completed",
    "hiatus": "hiatus",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "dropped": "cancelled",
}

# --- resilience: persistent cache TTLs (seconds) ----------------------------
# Two layers: the existing short in-memory cache (fast, per process) and a
# persistent DB copy (models.SourceCache) underneath it that survives
# restarts. Within the persistent TTL a payload is served as-is (cached);
# past it we refetch, and if the source fails we serve the last good copy
# flagged stale instead of erroring (stale-if-error).
#   home sections / search : 10 min (listings change often, still cheap)
#   manga details          : 60 min (metadata barely changes)
#   chapter lists          : 15 min (shorter so new chapters surface fast;
#                            the stale copy still covers outages of any length)
TTL_HOME = 600
TTL_SEARCH = 600
TTL_DETAILS = 3600
TTL_CHAPTERS = 900
# A stale copy is also held in memory briefly so a down source is not
# hammered on every request; recovery is noticed within this window.
STALE_MEM_TTL = 120
# Cap on persistent rows (search queries are unbounded); oldest pruned first.
_PERSISTENT_MAX_ROWS = 2000

STALE_MESSAGE = "المصدر غير متاح مؤقتًا — نعرض نسخة محفوظة"
REFRESH_MESSAGE = "نعرض نسخة محفوظة ويجري تحديثها في الخلفية"
SOURCE_DOWN_MESSAGE = "المصدر غير متاح مؤقتًا، حاول مرة أخرى بعد قليل"
# Listing kinds use stale-while-revalidate: a user request must never wait
# on the source when a saved listing (or any catalog rows) already exists.
# The refresh runs on ONE background thread, so home/discover/warming can
# never saturate the single free-tier CPU or hammer the source in parallel.
_SWR_KINDS = {"home", "genre"}
_SWR_MEM_TTL = 60  # serve the saved copy from memory while refresh runs
_PARTIAL_MEM_TTL = 120  # partial/fallback listings: memory only, never DB


class AsqError(RuntimeError):
    pass


# --- lightweight in-memory cache + one pooled HTTP client -------------------
# Chapter lists / page URLs / covers change rarely; caching them is what makes
# opening a chapter feel instant instead of re-scraping the site every time.
# Entry: (expires_at_epoch, value, stale, cached_at_iso, refreshing)
_cache: dict[str, tuple[float, object, bool, str | None, bool]] = {}
_cache_lock = threading.Lock()
_refresh_lock = threading.Lock()
_refreshing: set[str] = set()
_refresh_cooldown: dict[str, float] = {}
_refresh_executor: ThreadPoolExecutor | None = None
_force_refresh: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "hibr_asq_force_refresh", default=False)
_shared_client: httpx.Client | None = None
_shared_lock = threading.Lock()


def _cache_get(key: str):
    """Return (value, stale, cached_at, refreshing) for a live entry."""
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.time() < hit[0]:
            return hit[1], hit[2], hit[3], hit[4]
    return None


def _cache_put(key: str, value, ttl: float, *, stale: bool = False,
               cached_at: str | None = None, refreshing: bool = False) -> None:
    with _cache_lock:
        if len(_cache) > 512:
            _cache.clear()
        _cache[key] = (time.time() + ttl, value, stale, cached_at, refreshing)


def _cache_mark_failed(key: str) -> None:
    """Refresh failed: keep serving the saved copy, now honestly stale."""
    with _cache_lock:
        hit = _cache.get(key)
        if hit:
            _cache[key] = (time.time() + STALE_MEM_TTL, hit[1], True, hit[3], False)


@contextlib.contextmanager
def force_source_refresh():
    """Blocking fetch even for SWR listings (catalog warming/admin only)."""
    token = _force_refresh.set(True)
    try:
        yield
    finally:
        _force_refresh.reset(token)


def wait_for_refreshes(timeout: float = 10.0) -> bool:
    """Wait until no background listing refresh is running (tests/admin)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        with _refresh_lock:
            if not _refreshing:
                return True
        time.sleep(0.02)
    return False


def clear_memory_cache() -> None:
    """Drop only the in-memory layer (simulates a process restart)."""
    with _cache_lock:
        _cache.clear()


def clear_cache() -> None:
    """Drop both cache layers (in-memory + persistent DB copy)."""
    clear_memory_cache()
    with _refresh_lock:
        _refresh_cooldown.clear()
    _persistent_clear()
    try:
        from . import response_cache

        response_cache.clear()
    except Exception:  # noqa: BLE001 - cache clearing must not fail callers
        logger.warning("response cache clear failed", exc_info=True)


# --- persistent cache (DB) + stale-if-error ---------------------------------
# All DB access here is fail-open: if the table/DB is unavailable the adapter
# behaves exactly as before (in-memory cache + live fetch). Imports are lazy
# so importing this module never requires a configured database.

def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _persistent_get(key: str) -> tuple[object, datetime] | None:
    try:
        from . import models
        from .database import session_scope

        with session_scope() as s:
            row = s.get(models.SourceCache, key)
            if row is None:
                return None
            return json.loads(row.payload), row.fetched_at
    except Exception:  # noqa: BLE001
        logger.warning("persistent cache read failed for %s", key, exc_info=True)
        return None


def _persistent_put(kind: str, key: str, payload) -> None:
    try:
        from sqlalchemy import func, select

        from . import models
        from .database import session_scope

        blob = json.dumps(payload, ensure_ascii=False)
        with session_scope() as s:
            row = s.get(models.SourceCache, key)
            if row is None:
                s.add(models.SourceCache(key=key, kind=kind, payload=blob, fetched_at=_utcnow()))
            else:
                row.kind = kind
                row.payload = blob
                row.fetched_at = _utcnow()
            s.flush()
            total = s.scalar(select(func.count()).select_from(models.SourceCache)) or 0
            if total > _PERSISTENT_MAX_ROWS:
                oldest = s.scalars(
                    select(models.SourceCache)
                    .order_by(models.SourceCache.fetched_at)
                    .limit(total - _PERSISTENT_MAX_ROWS)
                )
                for stale_row in oldest:
                    s.delete(stale_row)
    except Exception:  # noqa: BLE001
        logger.warning("persistent cache write failed for %s", key, exc_info=True)


def _persistent_clear() -> None:
    try:
        from . import models
        from .database import session_scope

        with session_scope() as s:
            s.query(models.SourceCache).delete()
    except Exception:  # noqa: BLE001
        logger.warning("persistent cache clear failed", exc_info=True)


# Fetch metadata for the current request/task context, so API handlers that
# call the plain functions (search/browse_ordered/...) can still report
# cached/stale to the frontend without changing those functions' signatures.
_fetch_metas: contextvars.ContextVar[list[dict]] = contextvars.ContextVar(
    "hibr_asq_fetch_metas", default=[]
)


def _record_meta(meta: dict) -> None:
    metas = list(_fetch_metas.get())
    metas.append(dict(meta))
    _fetch_metas.set(metas[-50:])


def drain_fetch_metas() -> list[dict]:
    """Return (and clear) fetch metadata recorded in this context."""
    metas = _fetch_metas.get()
    _fetch_metas.set([])
    return list(metas)


def _copy_payload(payload):
    if isinstance(payload, list):
        return [dict(x) if isinstance(x, dict) else x for x in payload]
    if isinstance(payload, dict):
        return dict(payload)
    return payload


def _catalog_has_rows() -> bool:
    """Any known asq work in DB? Then listings may refresh in background
    and the handler falls back to catalog rows instead of blocking."""
    try:
        from sqlalchemy import or_, select

        from . import models
        from .database import session_scope

        with session_scope() as s:
            return s.scalar(
                select(models.Manga.id)
                .where(or_(models.Manga.source == "asq",
                           models.Manga.id.like(PREFIX + "%")))
                .limit(1)) is not None
    except Exception:  # noqa: BLE001
        logger.warning("catalog presence check failed", exc_info=True)
        return False


def _run_refresh(kind: str, key: str, mem_ttl: float, fetch) -> None:
    try:
        # Yield briefly: the request that served the stale copy should
        # finish before this refresh starts competing for CPU/DB.
        time.sleep(0.25)
        result = fetch()
        if isinstance(result, tuple):
            payload, cacheable = result
        else:
            payload, cacheable = result, True
        if payload:
            # Partial/fallback results live in memory briefly only: they
            # must not pin the DB cache, but re-fetching them on EVERY
            # request was exactly why home took ~5s again and again.
            _cache_put(key, payload, mem_ttl if cacheable else _PARTIAL_MEM_TTL)
            if cacheable:
                _persistent_put(kind, key, payload)
            # Ingest into the catalog here (background thread) so request
            # handlers never pay Neon write round-trips for a refresh.
            if isinstance(payload, list):
                try:
                    from . import pipeline

                    pipeline.ingest_catalog_items(_copy_payload(payload))
                except Exception:  # noqa: BLE001
                    logger.warning("catalog ingest after refresh failed",
                                   exc_info=True)
        with _refresh_lock:
            _refresh_cooldown.pop(key, None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("background refresh failed for %s: %s", key, exc)
        with _refresh_lock:
            _refresh_cooldown[key] = time.time() + STALE_MEM_TTL
        _cache_mark_failed(key)
    finally:
        with _refresh_lock:
            _refreshing.discard(key)


def _schedule_refresh(kind: str, key: str, mem_ttl: float, fetch) -> bool:
    """Queue one background refresh per key; False while cooling down."""
    global _refresh_executor
    with _refresh_lock:
        if key in _refreshing:
            return True
        if _refresh_cooldown.get(key, 0) > time.time():
            return False
        _refreshing.add(key)
        if _refresh_executor is None:
            _refresh_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="hibr-refresh")
        executor = _refresh_executor
    executor.submit(_run_refresh, kind, key, mem_ttl, fetch)
    return True


def _cached_fetch(kind: str, key: str, mem_ttl: float, persist_ttl: float, fetch):
    """Serve ``fetch()`` through memory -> persistent -> live.

    Listing kinds (home/genre) are stale-while-revalidate: an expired
    saved copy is returned immediately and refreshed on a single
    background thread; with no saved copy but catalog rows present, an
    empty list is returned (handlers serve the catalog) while the first
    listing is fetched in background. Only a truly cold site (no cache,
    no catalog) or force_source_refresh() blocks on the source.
    Other kinds keep stale-if-error. ``fetch`` returns the payload, or
    ``(payload, cacheable)``; uncacheable non-empty results are still
    held in memory briefly so a partial page failure cannot make every
    request re-scrape the source.
    """
    meta = {"kind": kind, "key": key, "cached": False, "stale": False,
            "refreshing": False, "message": None, "cached_at": None}
    swr = kind in _SWR_KINDS and not _force_refresh.get()

    hit = _cache_get(key)
    if hit is not None:
        value, stale, cached_at, refreshing = hit
        meta.update(cached=True, stale=stale, refreshing=refreshing,
                    cached_at=cached_at,
                    message=(REFRESH_MESSAGE if refreshing
                             else STALE_MESSAGE if stale else None))
        _record_meta(meta)
        return _copy_payload(value), meta

    persisted = _persistent_get(key)
    if persisted is not None:
        payload, fetched_at = persisted
        age = (_utcnow() - fetched_at).total_seconds() if fetched_at else persist_ttl + 1
        cached_at = fetched_at.isoformat() + "Z" if fetched_at else None
        if age < persist_ttl:
            _cache_put(key, payload, mem_ttl, cached_at=cached_at)
            meta.update(cached=True, cached_at=cached_at)
            _record_meta(meta)
            return _copy_payload(payload), meta
        if swr:
            refreshing = _schedule_refresh(kind, key, mem_ttl, fetch)
            _cache_put(key, payload, _SWR_MEM_TTL, stale=True,
                       cached_at=cached_at, refreshing=refreshing)
            meta.update(cached=True, stale=True, refreshing=refreshing,
                        cached_at=cached_at,
                        message=REFRESH_MESSAGE if refreshing else STALE_MESSAGE)
            _record_meta(meta)
            return _copy_payload(payload), meta
    elif swr and _catalog_has_rows():
        refreshing = _schedule_refresh(kind, key, mem_ttl, fetch)
        _cache_put(key, [], _SWR_MEM_TTL, refreshing=refreshing)
        meta.update(cached=True, refreshing=refreshing,
                    message=REFRESH_MESSAGE if refreshing else None)
        _record_meta(meta)
        return [], meta

    try:
        result = fetch()
    except Exception as exc:  # noqa: BLE001 - any source failure: stale-if-error
        if persisted is not None:
            payload, fetched_at = persisted
            cached_at = fetched_at.isoformat() + "Z" if fetched_at else None
            logger.warning("source fetch failed for %s, serving stale cache: %s", key, exc)
            _cache_put(key, payload, STALE_MEM_TTL, stale=True, cached_at=cached_at)
            meta.update(cached=True, stale=True, message=STALE_MESSAGE, cached_at=cached_at)
            _record_meta(meta)
            return _copy_payload(payload), meta
        logger.warning("source fetch failed for %s with no cache: %s", key, exc)
        raise AsqError(SOURCE_DOWN_MESSAGE) from exc

    if isinstance(result, tuple):
        payload, cacheable = result
    else:
        payload, cacheable = result, True
    if cacheable:
        _cache_put(key, payload, mem_ttl)
        _persistent_put(kind, key, payload)
    elif payload:
        _cache_put(key, payload, _PARTIAL_MEM_TTL)
    _record_meta(meta)
    return _copy_payload(payload), meta

def is_asq_id(value: str | None) -> bool:
    return str(value or "").startswith(PREFIX)


def is_asq_chapter(source_id: str | None, source_url: str | None = None) -> bool:
    if str(source_id or "").startswith(PREFIX):
        return True
    url = str(source_url or "")
    host = urlparse(url).netloc.lower() if "://" in url else ""
    return bool(host) and ("3asq." in host or (BASE_URL and host in BASE_URL.lower()))


def slug_of(value: str) -> str:
    """Extract and validate a manga slug from an id ('asq:slug') or a site URL."""
    s = str(value or "").strip()
    if s.startswith(PREFIX):
        s = s[len(PREFIX) :]
    elif "://" in s or "/manga/" in s:
        m = re.search(r"/manga/([^/?#]+)", s)
        s = m.group(1) if m else ""
    if not _SLUG_RE.match(s):
        raise AsqError("معرّف مانغا غير صالح")
    return s


def _headers(referer: str | None = None, ajax: bool = False) -> dict[str, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "ar,en;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return headers


def _client(referer: str | None = None, ajax: bool = False) -> httpx.Client:
    """One pooled client for the whole process (keep-alive = much faster)."""
    global _shared_client
    with _shared_lock:
        if _shared_client is None or _shared_client.is_closed:
            _shared_client = httpx.Client(
                timeout=REQUEST_TIMEOUT,
                headers=_headers(),
                follow_redirects=True,
                limits=httpx.Limits(max_connections=12, max_keepalive_connections=8),
            )
    return _shared_client


def _request_headers(referer: str | None = None, ajax: bool = False) -> dict[str, str]:
    headers = {}
    if referer:
        headers["Referer"] = referer
    if ajax:
        headers["X-Requested-With"] = "XMLHttpRequest"
    return headers


def _text(fragment: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", fragment, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""{name}\s*=\s*["']([^"']*)["']""", tag, flags=re.I)
    return html.unescape(m.group(1)).strip() if m else None


def _meta_content(page: str, prop: str) -> str:
    for tag in re.findall(r"<meta\b[^>]*>", page, flags=re.I):
        if (_attr(tag, "property") or _attr(tag, "name") or "").lower() == prop.lower():
            val = _attr(tag, "content")
            if val:
                return val
    return ""


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _summary_field(page: str, labels: tuple[str, ...]) -> str:
    """Text of a Madara summary row: <h5>label</h5> ... summary-content.

    Defensive: every field is optional, any label variant may match, and a
    missing row simply yields "".
    """
    for label in labels:
        m = re.search(
            r"<h5[^>]*>\s*" + re.escape(label) + r"\s*</h5>"
            r"[\s\S]{0,400}?summary-content[^>]*>([\s\S]*?)</div>",
            page,
            flags=re.I,
        )
        if m:
            text = _text(m.group(1)).strip(" ،,")
            if text:
                return text
    return ""


def _class_content(page: str, class_name: str) -> str:
    m = re.search(
        r"""<div[^>]*class=["'][^"']*\b""" + re.escape(class_name) + r"""\b[^"']*["'][^>]*>([\s\S]*?)</div>""",
        page,
        flags=re.I,
    )
    return _text(m.group(1)).strip(" ،,") if m else ""


def _clean_people(raw: str) -> str | None:
    """Normalise an author/artist field; drop placeholders and source name."""
    text = re.sub(r"\s+", " ", raw or "").strip(" ،,-")
    if not text or text in {"-", "غير معروف", "Unknown", "unknown", "N/A"}:
        return None
    if text.lower() in {"3asq", "العاشق"}:
        return None
    return text[:200]


# ---------------------------------------------------------------------------
# HTML parsers (pure functions — unit tested against saved snippets)
# ---------------------------------------------------------------------------

def clean_title(raw: str) -> str:
    text = _text(raw)
    text = re.split(r"\s+مترجمة", text)[0]
    text = re.split(r"\s*[|–]\s*(?:مانجا|موقع|العاشق)", text)[0]
    for _ in range(3):
        text = re.sub(r"^(?:مانجا|manga)\s+", "", text, flags=re.I).strip()
    return text.strip() or "بدون عنوان"


def parse_search(payload: dict | list, limit: int = 12) -> list[dict]:
    """Parse the JSON answer of `wp-manga-search-manga`."""
    items = payload.get("data") if isinstance(payload, dict) else payload
    out: list[dict] = []
    seen: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "")
        m = re.search(r"/manga/([^/?#]+)", url)
        if not m:
            continue
        slug = m.group(1)
        if slug in seen:
            continue
        seen.add(slug)
        mid = PREFIX + slug
        title = _text(str(item.get("title") or "")) or slug
        out.append(
            {
                "id": mid,
                "title": title,
                "title_ar": None,
                "description": "",
                "cover_remote": str(item.get("image") or item.get("thumb") or item.get("cover") or f"{BASE_URL}/manga/{slug}/"),
                "cover_url": f"/api/covers/{mid}",
                "year": None,
                "status": None,
                "author": None,
                "artist": None,
                "tags": [],
                "original_language": "ja",
                "available_languages": ["ar"],
                "source": "asq",
            }
        )
        if len(out) >= limit:
            break
    return out


_AR_MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "أبريل": 4, "ابريل": 4, "مايو": 5,
    "يونيو": 6, "يوليو": 7, "أغسطس": 8, "اغسطس": 8, "سبتمبر": 9,
    "أكتوبر": 10, "اكتوبر": 10, "نوفمبر": 11, "ديسمبر": 12,
}


def parse_source_date(raw: str | None) -> str | None:
    """Parse a listing date ('25 ديسمبر، 2026' / 'منذ 3 ساعات') to ISO-Z."""
    text = _text(raw or "").translate(_ARABIC_DIGITS)
    if not text:
        return None
    m = re.search(r"(\d{1,2})\s+([^\s،,]+)[،,]?\s+(\d{4})", text)
    if m and m.group(2) in _AR_MONTHS:
        try:
            dt = datetime(int(m.group(3)), _AR_MONTHS[m.group(2)], int(m.group(1)),
                          tzinfo=timezone.utc)
        except ValueError:
            return None
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}T00:00:00Z"
    rel = re.search(r"منذ\s+(\d+)?\s*(دقيقة|دقيقتين|دقائق|ساعة|ساعتين|ساعات|يوم|يومين|أيام|أسبوع|اسبوع|شهر|أشهر|سنة)", text)
    if rel:
        n = int(rel.group(1) or (2 if rel.group(2) in ("دقيقتين", "ساعتين", "يومين") else 1))
        unit = rel.group(2)
        seconds = n * (60 if "دق" in unit else 3600 if "ساع" in unit else
                       86400 if unit in ("يوم", "يومين", "أيام") else
                       604800 if "سبوع" in unit else 2592000 if "شهر" in unit or unit == "أشهر" else 31536000)
        dt = datetime.now(timezone.utc).timestamp() - seconds
        return datetime.fromtimestamp(dt, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return None


def _listing_item(slug: str, title: str, cover: str | None) -> dict:
    mid = PREFIX + slug
    return {
        "id": mid,
        "title": title or slug.replace("-", " "),
        "title_ar": None,
        "description": "",
        "cover_remote": cover or f"{BASE_URL}/manga/{slug}/",
        "cover_url": f"/api/covers/{mid}",
        "year": None,
        "status": None,
        "author": None,
        "artist": None,
        "tags": [],
        "original_language": "ja",
        "available_languages": ["ar"],
        "source": "asq",
        "latest_chapter_number": None,
        "latest_chapter_at": None,
        "source_rating": None,
    }


def _parse_listing_cards(page: str, limit: int) -> list[dict]:
    """Parse Madara listing cards (page-item-detail blocks) with the extra
    fields the plain anchor scan misses: latest chapter + its date and the
    source rating. Returns [] when the markup is not a listing grid."""
    blocks = re.split(r'class=["\'][^"\']*page-item-detail[^"\']*["\']', page, flags=re.I)[1:]
    out: list[dict] = []
    seen: set[str] = set()
    for block in blocks:
        block = block[:6000]
        m = re.search(r'href=["\'][^"\']*/manga/([^"\'/?#]+)/?["\']', block, flags=re.I)
        if not m:
            continue
        slug = unquote(m.group(1))
        if slug in seen or slug in ("page", "feed", "genre", "tag"):
            continue
        title = ""
        tm = re.search(
            r'post-title[\s\S]{0,600}?<a\b[^>]*href=["\'][^"\']*/manga/'
            + re.escape(m.group(1)) + r'/?["\'][^>]*>([\s\S]*?)</a>',
            block, flags=re.I)
        if tm:
            title = _text(tm.group(1))
        if not title:
            am = re.search(r'<a\b[^>]*title=["\']([^"\']+)["\']', block, flags=re.I)
            title = _text(am.group(1)) if am else ""
        cover = None
        img_m = re.search(r"<img\b[^>]*>", block, flags=re.I)
        if img_m:
            cover = (_attr(img_m.group(0), "data-src")
                     or _attr(img_m.group(0), "data-lazy-src")
                     or _attr(img_m.group(0), "src"))
            if cover and (cover.startswith("data:") or "dflazy" in cover):
                cover = None
        item = _listing_item(slug, title, cover)
        ch = re.search(
            r'href=["\'][^"\']*/manga/' + re.escape(m.group(1)) +
            r'/([^"\'/?#]+)/?["\'][^>]*>([\s\S]{0,80}?)</a>',
            block, flags=re.I)
        if ch:
            number, _t = _chapter_number(_text(ch.group(2)), unquote(ch.group(1)))
            item["latest_chapter_number"] = number
        dm = re.search(r'class=["\'][^"\']*timediff[^"\']*["\'][^>]*>([\s\S]*?)</span>',
                       block, flags=re.I)
        if dm:
            item["latest_chapter_at"] = parse_source_date(dm.group(1))
        rm = re.search(r'class=["\'][^"\']*score[^"\']*["\'][^>]*>([\d.]+)<', block)
        if rm:
            try:
                item["source_rating"] = float(rm.group(1))
            except ValueError:
                pass
        seen.add(slug)
        out.append(item)
        if len(out) >= limit:
            break
    return out


def parse_browse(page: str, limit: int = 12) -> list[dict]:
    """Extract manga from a listing/home page (cards first, anchors fallback)."""
    cards = _parse_listing_cards(page, limit)
    if len(cards) >= 3:
        return cards
    out: list[dict] = []
    by_slug: dict[str, dict] = {}
    for m in re.finditer(
        r"""<a\b([^>]*)href=["']([^"']*/manga/([^"'/?#]+)/?)["'][^>]*>([\s\S]{0,400}?)</a>""",
        page,
        flags=re.I,
    ):
        slug = unquote(m.group(3))
        if slug in ("page", "feed", "genre", "tag"):
            continue
        label = _text(m.group(4))
        img_m = re.search(r"<img\b[^>]*>", m.group(4), flags=re.I)
        cover = None
        if img_m:
            cover = _attr(img_m.group(0), "data-src") or _attr(img_m.group(0), "src")
            if cover and (cover.startswith("data:") or "dflazy" in cover):
                cover = None
        if slug in by_slug:
            # A later anchor often carries the real title/cover (the first
            # is usually the thumbnail with an empty label).
            item = by_slug[slug]
            if label and item["title"] == slug.replace("-", " "):
                item["title"] = label
            if cover and not str(item.get("cover_remote") or "").startswith("http"):
                item["cover_remote"] = cover
            elif cover and item["cover_remote"].endswith(f"/manga/{slug}/"):
                item["cover_remote"] = cover
            continue
        item = _listing_item(slug, label, cover)
        by_slug[slug] = item
        out.append(item)
        if len(out) >= limit:
            break
    # Prefer whichever scan found more distinct works.
    return cards if len(cards) > len(out) else out

def parse_manga_page(page: str, slug: str = "") -> dict:
    """Parse a manga detail page (Madara-theme markup).

    Extracts title, Arabic alt title, cover, description, tags/genres,
    year, status and author/artist. Every field is optional: missing or
    reshaped markup yields None/"" rather than raising.
    """
    m = re.search(r"<title[^>]*>([\s\S]*?)</title>", page, flags=re.I)
    title = clean_title(m.group(1)) if m else (slug or "بدون عنوان")

    title_ar = _summary_field(
        page, ("أسماء أخرى", "أسماء بديلة", "الاسم البديل", "Alternative", "Alternative Names", "Other Names")
    ) or None

    cover = _meta_content(page, "og:image")
    if not cover:
        m = re.search(
            r"""<div[^>]*class=["'][^"']*summary_image[^"']*["'][^>]*>[\s\S]{0,1200}?<img[^>]*>""",
            page,
            flags=re.I,
        )
        if m:
            cover = _attr(m.group(0), "data-src") or _attr(m.group(0), "src")
            if cover and cover.startswith("data:"):
                cover = None

    year = None
    year_raw = _summary_field(
        page, ("سنة الإصدار", "تاريخ الإصدار", "سنة النشر", "Release", "Released", "Year")
    ).translate(_ARABIC_DIGITS)
    ym = re.search(r"\b(19|20)\d{2}\b", year_raw)
    if ym:
        year = int(ym.group(0))

    status = None
    raw_status = _summary_field(page, ("الحالة", "حالة العمل", "Status"))
    if raw_status:
        status = _STATUS_MAP.get(raw_status) or _STATUS_MAP.get(raw_status.lower())
        if status is None:
            # e.g. "مستمرة - فصل كل أسبوع": match a known word inside.
            for word, mapped in _STATUS_MAP.items():
                if word in raw_status or word in raw_status.lower():
                    status = mapped
                    break
        if status is None:
            status = raw_status[:20]

    author = _clean_people(
        _summary_field(page, ("المؤلف", "المؤلفون", "الكاتب", "Author", "Authors"))
        or _class_content(page, "author-content")
    )
    artist = _clean_people(
        _summary_field(page, ("الرسام", "الفنان", "رسم", "Artist", "Artists"))
        or _class_content(page, "artist-content")
    )

    tags: list[str] = []
    seen_tags: set[str] = set()

    def add_tag(name: str) -> None:
        name = name.strip(" ،,")
        if name and name.lower() not in {"100%", "3asq", "العاشق"} and name.lower() not in seen_tags:
            seen_tags.add(name.lower())
            tags.append(name)

    m = re.search(
        r"""<div[^>]*class=["'][^"']*genres-content[^"']*["'][^>]*>([\s\S]*?)</div>""",
        page,
        flags=re.I,
    )
    if m:
        for a in re.finditer(r"<a\b[^>]*>([\s\S]*?)</a>", m.group(1), flags=re.I):
            add_tag(_text(a.group(1)))
    if not tags:
        raw_genres = _summary_field(page, ("التصنيفات", "التصنيف", "الأنواع", "Genres", "Genre"))
        for part in re.split(r"[،,/|]", raw_genres):
            add_tag(part)

    description = ""
    for cls in ("summary__content", "summary-description", "manga-excerpt",
                "description-summary", "manga-summary"):
        candidate = _class_content(page, cls)
        if len(candidate) > len(description):
            description = candidate
        if len(description) >= 20:
            break
    if len(description) < 20:
        for prop in ("description", "og:description"):
            desc = _meta_content(page, prop)
            if desc and not desc.startswith("اقرأ مانجا") and "مانجا العاشق" not in desc:
                if len(desc) > len(description):
                    description = desc
                break

    # Never surface the source's own name in user-visible text.
    description = re.sub(r"\s*(?:مانجا\s+)?العاشق\s*", " ", description)
    description = re.sub(r"\s*3asq(?:\.online)?\s*", " ", description, flags=re.I).strip()
    return {
        "id": PREFIX + slug if slug else None,
        "title": title,
        "title_ar": title_ar,
        "description": description,
        "cover_remote": cover,
        "year": year,
        "status": status,
        "author": author,
        "artist": artist,
        "tags": tags[:12],
        "original_language": "ja",
        "available_languages": ["ar"],
        "source": "asq",
    }


def _chapter_number(label: str, slug: str) -> tuple[str, str | None]:
    """Split '09 - title' into ('09', 'title'); fall back to the URL slug."""
    text = _text(label)
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:[-–—:]\s*(.*))?$", text)
    if m:
        number = m.group(1)
        title = (m.group(2) or "").strip() or None
        return str(number), title
    m = re.match(r"^\s*(\d+(?:\.\d+)?)", text)
    if m:
        rest = text[m.end() :].lstrip(" -–—:،.").strip()
        return str(m.group(1)), rest or None
    return slug, text or None


def parse_chapters(fragment: str, slug: str) -> list[dict]:
    """Parse the chapter list returned by POST /manga/<slug>/ajax/chapters/."""
    out: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"""<li[^>]*class=["'][^"']*wp-manga-chapter[^"']*["'][^>]*>([\s\S]*?)</li>""",
        fragment,
        flags=re.I,
    ):
        block = m.group(1)
        a = re.search(r"<a\b([^>]*)>([\s\S]*?)</a>", block, flags=re.I)
        if not a:
            continue
        href = _attr(a.group(1), "href") or ""
        href_m = re.search(r"/manga/[^/]+/([^/?#]+)/?", href)
        chap_slug = href_m.group(1) if href_m else ""
        if not chap_slug or chap_slug in seen:
            continue
        seen.add(chap_slug)
        number, title = _chapter_number(_text(a.group(2)), chap_slug)
        url = href if href.startswith("http") else f"{BASE_URL}/manga/{slug}/{chap_slug}/"
        out.append(
            {
                "source_id": f"{PREFIX}{slug}:{chap_slug}",
                "number": number,
                "number_key": number.lower(),
                "title": title,
                "volume": None,
                "language": "ar",
                "pages": 0,
                "publish_at": None,
                "group_name": "",
                "external_url": None,
                "source_base_url": url,
            }
        )
    return out


_IMG_TAG_RE = re.compile(r"<img\b[^>]*wp-manga-chapter-img[^>]*>", flags=re.I)
_IMG_CLASS_RE = re.compile(r"<img\b[^>]*class=[\"'][^\"']*wp-manga-chapter-img[^>]*>", flags=re.I)
_DATA_IMG_RE = re.compile(
    r"""https?://[^"'\s<>\\]+/wp-content/uploads/WP-manga/data/[^"'\s<>\\]+?\.(?:jpe?g|png|webp|gif)""",
    flags=re.I,
)


def parse_chapter_images(page: str) -> list[str]:
    """Return the ordered list of page image URLs of a chapter page."""
    urls: list[str] = []
    seen: set[str] = set()

    def add(raw: str | None) -> None:
        if not raw:
            return
        u = html.unescape(str(raw)).strip()
        if not u.startswith(("http://", "https://")):
            return
        if u in seen:
            return
        seen.add(u)
        urls.append(u)

    tags = [m.group(0) for m in _IMG_TAG_RE.finditer(page)]
    if not tags:
        tags = [m.group(0) for m in _IMG_CLASS_RE.finditer(page)]
    if not tags:
        # Some installs keep the image list in a JSON blob (preloaded pages).
        for m in re.finditer(r"""["'](https?://[^"']+?\.(?:jpe?g|png|webp))["']""", page, flags=re.I):
            if "/wp-manga/data/" in m.group(1) or "/uploads/" in m.group(1):
                add(m.group(1))
        return urls
    for tag in tags:
        data_src = _attr(tag, "data-src")
        src = _attr(tag, "src")
        candidate = data_src or src
        if not candidate:
            # Lazysizes attributes: data-lazy-src / data-original
            candidate = _attr(tag, "data-lazy-src") or _attr(tag, "data-original")
        if candidate:
            add(candidate)
    if not urls:
        for m in _DATA_IMG_RE.finditer(page):
            add(m.group(0))
    return urls


# ---------------------------------------------------------------------------
# Network calls
# ---------------------------------------------------------------------------

def _get(url: str, *, referer: str | None = None, timeout: float | None = None) -> httpx.Response:
    try:
        resp = _client().get(url, headers=_request_headers(referer), timeout=timeout or REQUEST_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        raise AsqError(f"تعذّر الاتصال بالمصدر: {exc}") from exc
    if resp.status_code != 200:
        raise AsqError(f"المصدر رد بخطأ HTTP {resp.status_code}")
    return resp


def _fetch_search(q: str, limit: int) -> list[dict]:
    try:
        resp = _client().post(
            f"{BASE_URL}/wp-admin/admin-ajax.php",
            data={"action": "wp-manga-search-manga", "title": q},
            headers=_request_headers(BASE_URL + "/", ajax=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise AsqError(f"تعذّر الاتصال بالمصدر: {exc}") from exc
    if resp.status_code != 200:
        raise AsqError(f"المصدر رد بخطأ HTTP {resp.status_code}")
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        payload = None
    items = parse_search(payload, limit=limit)
    if not items and not (isinstance(payload, dict) and payload.get("success") is True):
        # Site sometimes answers with an error object instead of JSON.
        raise AsqError("تعذّر البحث حاليًا، حاول بعد قليل")
    return items


_AR_NORMALIZE = str.maketrans({
    "إ": "ا", "أ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
    "ـ": "", "ً": "", "ٌ": "", "ٍ": "", "َ": "", "ُ": "", "ِ": "", "ّ": "", "ْ": "",
})


def search_variants(query: str) -> list[str]:
    """Bounded spelling variants for broader search (original first).

    Arabic readers type ة/ه, ي/ى and hamza forms interchangeably and often
    prefix «مانجا»; Latin titles are also tried hyphenated. At most 4
    variants, and extra variants are only fetched when results are thin.
    """
    q = re.sub(r"\s+", " ", (query or "").strip())
    variants: list[str] = []

    def add(value: str) -> None:
        value = re.sub(r"\s+", " ", value).strip(" -")
        if value and value.casefold() not in {v.casefold() for v in variants}:
            variants.append(value)

    add(q)
    stripped = re.sub(r"^(?:مانجا|مانغا|manga)\s+", "", q, flags=re.I)
    add(stripped)
    add(stripped.translate(_AR_NORMALIZE))
    if re.search(r"[A-Za-z]", stripped):
        add(stripped.replace("-", " "))
        add(re.sub(r"\s+", "-", stripped))
    else:
        # First word alone often matches where the full phrase does not.
        words = stripped.split()
        if len(words) > 1:
            add(words[0])
    return variants[:4]


def _fetch_search_broad(q: str, limit: int):
    """Search with variants merged/deduped; partial results stay uncached
    when a later variant failed, so a transient error cannot pin a thin
    result set under the query."""
    merged: list[dict] = []
    seen: set[str] = set()
    failures = 0
    for index, variant in enumerate(search_variants(q)):
        if index and len(merged) >= max(8, limit // 2):
            break  # enough results; stay polite to the source
        if index and SOURCE_PAGE_DELAY:
            time.sleep(min(SOURCE_PAGE_DELAY, 1.0))
        try:
            items = _fetch_search(variant, limit)
        except AsqError:
            failures += 1
            if not merged and index == 0:
                raise
            continue
        for item in items:
            if item["id"] not in seen:
                seen.add(item["id"])
                merged.append(item)
            if len(merged) >= limit:
                break
        if len(merged) >= limit:
            break
    return merged[:limit], failures == 0


def search_with_meta(query: str, limit: int = 40) -> tuple[list[dict], dict]:
    q = (query or "").strip()
    limit = max(1, min(int(limit), 80))
    if not q:
        return browse_with_meta(limit)
    return _cached_fetch(
        "search", f"search:{q.lower()}:{limit}", mem_ttl=300, persist_ttl=TTL_SEARCH,
        fetch=lambda: _fetch_search_broad(q, limit),
    )


def search(query: str, limit: int = 40) -> list[dict]:
    return search_with_meta(query, limit)[0]


def browse_with_meta(limit: int = 42) -> tuple[list[dict], dict]:
    return browse_ordered_with_meta("latest", limit)


def browse(limit: int = 42) -> list[dict]:
    return browse_ordered("latest", limit)


# Madara (the WordPress theme 3asq runs) sorts its /manga/ listing with
# ?m_orderby=<key> and paginates as /manga/page/<n>/. Genre archives live
# at /manga-genre/<slug>/ (+ /page/<n>/). Unknown keys simply fall back to
# the default listing, so a theme change degrades instead of breaking.
_ORDER_KEYS = {"latest", "views", "trending", "rating", "alphabet", "new-manga"}
# One source listing page currently yields ~21 works.
SOURCE_PAGE_SIZE = 21
MAX_BROWSE_LIMIT = 630  # 30 listing pages, hard bound per call

# Arabic genre label (as shown in حبر) -> source genre slug. Aliases cover
# the wording differences between our chips and the source taxonomy.
GENRE_SLUGS = {
    "أكشن": "action", "مغامرات": "adventure", "مغامرة": "adventure",
    "كوميديا": "comedy", "دراما": "drama", "فانتازيا": "fantasy",
    "خيال": "fantasy", "رومانسية": "romance", "رعب": "horror",
    "خيال علمي": "sci-fi", "شونين": "shounen", "سينين": "seinen",
    "شوجو": "shoujo", "جوسي": "josei", "غموض": "mystery",
    "رياضة": "sports", "تاريخي": "historical", "تاريخ": "historical",
    "مدرسي": "school-life", "مدرسة": "school-life",
    "خارق للطبيعة": "supernatural", "شياطين": "demons",
    "عسكرية": "military", "علم نفس": "psychological", "نفسي": "psychological",
    "فنون قتالية": "martial-arts", "قوى خارقة": "super-powers",
    "مأساة": "tragedy", "شريحة من الحياة": "slice-of-life",
    "ميكا": "mecha", "حريم": "harem", "إيتشي": "ecchi",
}
# Canonical حبر label for a slug (first alias wins in display order).
GENRE_LABELS = {
    "action": "أكشن", "adventure": "مغامرات", "comedy": "كوميديا",
    "drama": "دراما", "fantasy": "فانتازيا", "romance": "رومانسية",
    "horror": "رعب", "sci-fi": "خيال علمي", "shounen": "شونين",
    "seinen": "سينين", "shoujo": "شوجو", "josei": "جوسي",
    "mystery": "غموض", "sports": "رياضة", "historical": "تاريخي",
    "school-life": "مدرسي", "supernatural": "خارق للطبيعة",
}


def genre_slug(genre: str | None) -> str | None:
    """Map a حبر genre label (or a raw slug) to the source genre slug."""
    text = (genre or "").strip()
    if not text:
        return None
    if text in GENRE_SLUGS:
        return GENRE_SLUGS[text]
    lowered = text.lower()
    if lowered in GENRE_LABELS:
        return lowered
    # Arabic-named genres on the source use the label itself as slug.
    if re.search(r"[\u0600-\u06FF]", text):
        return re.sub(r"\s+", "-", text)
    return None


def _listing_url(order: str, page: int, genre: str | None = None) -> str:
    if genre:
        base = f"{BASE_URL}/manga-genre/{quote(genre)}/"
    else:
        base = f"{BASE_URL}/manga/"
    if page > 1:
        base += f"page/{page}/"
    if order != "latest":
        base += f"?m_orderby={order}"
    return base


def _fetch_browse(order: str, limit: int, page: int = 1, genre: str | None = None):
    """Fetch listing pages sequentially until ``limit`` works are collected.

    Bounded (<=30 pages), polite (delay between pages, one request at a
    time), and stops early on an empty/repeated page. A failure on a later
    page returns the partial list uncacheable; a failure on the first page
    falls back to the plain listing/home for page 1 (also uncacheable, so
    a transient failure never pins a fallback under the requested key).
    """
    limit = max(1, min(int(limit), MAX_BROWSE_LIMIT))
    page = max(1, int(page))
    max_pages = min(30, max(1, -(-limit // SOURCE_PAGE_SIZE) + 1))
    items: list[dict] = []
    seen: set[str] = set()
    for offset in range(max_pages):
        if offset and SOURCE_PAGE_DELAY:
            time.sleep(SOURCE_PAGE_DELAY)
        current = page + offset
        try:
            html_page = _get(_listing_url(order, current, genre)).text
            found = parse_browse(html_page, limit=SOURCE_PAGE_SIZE * 2)
        except AsqError:
            if items:
                return items[:limit], False
            if current != 1:
                raise
            fallbacks = [f"{BASE_URL}/manga/", f"{BASE_URL}/"] \
                if (order != "latest" or genre) else [f"{BASE_URL}/"]
            last_error: Exception | None = None
            for fallback_url in fallbacks:
                try:
                    found = parse_browse(_get(fallback_url).text, limit=limit)
                except AsqError as exc:
                    last_error = exc
                    continue
                if found:
                    return found[:limit], False
            if last_error is not None:
                raise last_error
            return [], False
        new = [i for i in found if i["id"] not in seen]
        if not new:
            break  # empty or repeated page: end of the listing
        for item in new:
            seen.add(item["id"])
            items.append(item)
        if len(items) >= limit:
            break
    # An empty listing is never cached so the next request retries.
    return items[:limit], bool(items)


def browse_ordered_with_meta(order: str = "latest", limit: int = 42,
                             page: int = 1) -> tuple[list[dict], dict]:
    order = order if order in _ORDER_KEYS else "latest"
    limit = max(1, min(int(limit), MAX_BROWSE_LIMIT))
    page = max(1, min(int(page), 200))
    return _cached_fetch(
        "home", f"browse:{order}:{limit}:p{page}", mem_ttl=600, persist_ttl=TTL_HOME,
        fetch=lambda: _fetch_browse(order, limit, page),
    )


def browse_ordered(order: str = "latest", limit: int = 42, page: int = 1) -> list[dict]:
    return browse_ordered_with_meta(order, limit, page)[0]


def browse_genre_with_meta(genre: str, order: str = "views", limit: int = 84,
                           page: int = 1) -> tuple[list[dict], dict]:
    """Deeper genre archive listing; items are tagged with the genre."""
    slug = genre_slug(genre)
    if not slug:
        return [], {"kind": "genre", "key": f"genre:{genre}", "cached": False,
                    "stale": False, "message": None, "cached_at": None}
    order = order if order in _ORDER_KEYS else "views"
    limit = max(1, min(int(limit), MAX_BROWSE_LIMIT))
    page = max(1, min(int(page), 200))
    label = GENRE_LABELS.get(slug, (genre or "").strip())

    def fetch():
        items, cacheable = _fetch_browse(order, limit, page, genre=slug)
        for item in items:
            if label and label not in (item.get("tags") or []):
                item["tags"] = [label, *(item.get("tags") or [])]
        return items, cacheable

    return _cached_fetch(
        "genre", f"genre:{slug}:{order}:{limit}:p{page}",
        mem_ttl=600, persist_ttl=TTL_HOME, fetch=fetch,
    )


def browse_genre(genre: str, order: str = "views", limit: int = 84,
                 page: int = 1) -> list[dict]:
    return browse_genre_with_meta(genre, order, limit, page)[0]

def _backfill_manga_row(info: dict) -> None:
    """Persist enriched metadata onto an existing Manga row (fill-if-empty).

    Fail-open and write-only-on-change; a manga not yet in the library is
    created with these fields by the pipeline instead.
    """
    manga_id = info.get("id")
    if not manga_id:
        return
    try:
        from . import models
        from .database import session_scope

        with session_scope() as s:
            manga = s.get(models.Manga, manga_id)
            if manga is None:
                return
            fields = {
                "title_ar": info.get("title_ar"),
                "description": info.get("description") or None,
                "cover_remote": info.get("cover_remote") or None,
                "year": info.get("year"),
                "status": info.get("status"),
                "author": info.get("author"),
                "artist": info.get("artist"),
                "tags": json.dumps(info["tags"], ensure_ascii=False) if info.get("tags") else None,
            }
            for name, value in fields.items():
                if value and not getattr(manga, name, None):
                    setattr(manga, name, value)
    except Exception:  # noqa: BLE001
        logger.warning("metadata backfill failed for %s", manga_id, exc_info=True)


def get_manga_with_meta(manga_id: str) -> tuple[dict, dict]:
    slug = slug_of(manga_id)  # invalid ids error out; never served stale

    def fetch() -> dict:
        page = _get(f"{BASE_URL}/manga/{quote(slug)}/").text
        info = parse_manga_page(page, slug)
        info["id"] = PREFIX + slug
        info["slug"] = slug
        return info

    info, meta = _cached_fetch(
        "details", f"manga:{slug}", mem_ttl=900, persist_ttl=TTL_DETAILS, fetch=fetch,
    )
    _backfill_manga_row(info)
    return info, meta


def get_manga(manga_id: str) -> dict:
    return get_manga_with_meta(manga_id)[0]


def _fetch_chapters(slug: str):
    referer = f"{BASE_URL}/manga/{quote(slug)}/"
    try:
        resp = _client().post(
            f"{BASE_URL}/manga/{quote(slug)}/ajax/chapters/?t=1",
            data={},
            headers=_request_headers(referer, ajax=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise AsqError(f"تعذّر الاتصال بالمصدر: {exc}") from exc
    if resp.status_code != 200:
        raise AsqError(f"المصدر رد بخطأ HTTP {resp.status_code}")
    items = parse_chapters(resp.text, slug)
    # Empty lists are not cached: a glitch must not hide real chapters.
    return items, bool(items)


def get_chapters_with_meta(manga_id: str) -> tuple[list[dict], dict]:
    slug = slug_of(manga_id)  # invalid ids error out; never served stale
    return _cached_fetch(
        "chapters", f"chapters:{slug}", mem_ttl=180, persist_ttl=TTL_CHAPTERS,
        fetch=lambda: _fetch_chapters(slug),
    )


def get_chapters(manga_id: str) -> list[dict]:
    return get_chapters_with_meta(manga_id)[0]


def get_chapter_pages(chapter_url: str) -> list[str]:
    if not chapter_url or not chapter_url.startswith(("http://", "https://")):
        raise AsqError("رابط الفصل غير صالح")
    hit = _cache_get(f"pages:{chapter_url}")
    if hit is not None:
        return list(hit[0])
    page = _get(chapter_url, referer=BASE_URL + "/").text
    urls = parse_chapter_images(page)
    if not urls:
        raise AsqError("لم نعثر على صفحات هذا الفصل")
    _cache_put(f"pages:{chapter_url}", urls, 1800)
    return list(urls)


def download_file(url: str, dest: Path, referer: str | None = None, retries: int = 2) -> None:
    """Download an image (cover/page) with retries; rejects HTML error pages."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            with _client().stream("GET", url, headers=_request_headers(referer or BASE_URL + "/")) as resp:
                    if resp.status_code != 200:
                        raise AsqError(f"فشل تحميل الصورة (HTTP {resp.status_code})")
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        raise AsqError("أعاد المصدر صفحة ويب بدل الصورة")
                    with open(tmp, "wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=128 * 1024):
                            if chunk:
                                fh.write(chunk)
            if tmp.stat().st_size < 200:
                raise AsqError("ملف الصورة فارغ")
            for rename_attempt in range(4):
                try:
                    tmp.replace(dest)
                    return
                except PermissionError:
                    if rename_attempt == 3:
                        raise
                    time.sleep(0.15 * (rename_attempt + 1))
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(0.6 * (attempt + 1))
    raise AsqError(f"تعذّر تحميل الصورة: {last_error}")


def fetch_cover(remote_url: str | None, dest: Path) -> bool:
    if not remote_url:
        return False
    try:
        download_file(remote_url, dest, referer=BASE_URL + "/")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("asq cover download failed: %s", exc)
        return False


def download_chapter_images(urls: list[str], dest_dir: Path, chapter_url: str, workers: int = 6) -> list[tuple[str, str]]:
    """Download every page image into dest_dir and return [(relative_name, ext), ...]."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    expected: list[tuple[str, str]] = []
    for idx, url in enumerate(urls):
        ext = Path(urlparse(url).path).suffix.lower()
        if ext not in _ALLOWED_EXTS:
            ext = ".jpg"
        expected.append((f"orig/{idx:03d}{ext}", ext))
    keep = {name for name, _ in expected}
    for old in dest_dir.iterdir():
        if old.is_file() and f"orig/{old.name}" not in keep:
            try:
                old.unlink()
            except OSError:
                pass

    def fetch(item: tuple[int, str]) -> None:
        idx, url = item
        rel, _ext = expected[idx]
        dest = dest_dir / rel
        if dest.exists() and dest.stat().st_size > 200:
            return
        download_file(url, dest, referer=chapter_url)

    items = list(enumerate(urls))
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(items) or 1))) as pool:
        list(pool.map(fetch, items))
    return [(name, ext) for name, ext in expected]


def cleanup_chapter_dir(chapter_id: int, chapters_dir: Path) -> None:
    shutil.rmtree(chapters_dir / str(chapter_id), ignore_errors=True)


__all__ = [
    "AsqError",
    "BASE_URL",
    "PREFIX",
    "STALE_MESSAGE",
    "SOURCE_DOWN_MESSAGE",
    "TTL_CHAPTERS",
    "TTL_DETAILS",
    "TTL_HOME",
    "TTL_SEARCH",
    "browse",
    "browse_ordered",
    "browse_genre",
    "browse_genre_with_meta",
    "browse_ordered_with_meta",
    "browse_with_meta",
    "clear_cache",
    "clear_memory_cache",
    "clean_title",
    "download_chapter_images",
    "download_file",
    "drain_fetch_metas",
    "fetch_cover",
    "get_chapter_pages",
    "get_chapters",
    "get_chapters_with_meta",
    "get_manga",
    "get_manga_with_meta",
    "is_asq_chapter",
    "is_asq_id",
    "parse_browse",
    "parse_chapter_images",
    "parse_chapters",
    "parse_manga_page",
    "parse_search",
    "parse_source_date",
    "genre_slug",
    "search_variants",
    "search",
    "search_with_meta",
    "slug_of",
]
