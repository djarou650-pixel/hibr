"""Arabic manga source adapter: العاشق (3asq).

Reads the public HTML of the site to list Arabic-translated manga, their
chapters and the chapter page images. This is an unofficial aggregator with no
public API; the adapter is a personal convenience, carries no affiliation with
the site or publishers, and can be pointed elsewhere with HIBR_ASQ_BASE_URL.
"""
from __future__ import annotations

import html
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from .config import REQUEST_TIMEOUT, USER_AGENT

logger = logging.getLogger("hibr.asq")

BASE_URL = os.getenv("HIBR_ASQ_BASE_URL", "https://3asq.online").rstrip("/")
PREFIX = "asq:"

_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_SLUG_RE = re.compile(r"^[^\s/?#&]{1,200}$")

_STATUS_MAP = {
    "مستمرة": "ongoing",
    "مكتملة": "completed",
    "متوقفة": "hiatus",
    "ملغاة": "cancelled",
    "قيد النشر": "ongoing",
    "منتهية": "completed",
}


class AsqError(RuntimeError):
    pass


# --- lightweight in-memory cache + one pooled HTTP client -------------------
# Chapter lists / page URLs / covers change rarely; caching them is what makes
# opening a chapter feel instant instead of re-scraping the site every time.
_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()
_shared_client: httpx.Client | None = None
_shared_lock = threading.Lock()


def _cache_get(key: str, ttl: float):
    with _cache_lock:
        hit = _cache.get(key)
        if hit and (time.time() - hit[0]) < ttl:
            return hit[1]
    return None


def _cache_put(key: str, value) -> None:
    with _cache_lock:
        if len(_cache) > 512:
            _cache.clear()
        _cache[key] = (time.time(), value)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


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
                "tags": [],
                "original_language": "ja",
                "available_languages": ["ar"],
                "source": "asq",
            }
        )
        if len(out) >= limit:
            break
    return out


def parse_browse(page: str, limit: int = 12) -> list[dict]:
    """Extract manga links from the site's manga listing/home page."""
    out: list[dict] = []
    seen: set[str] = set()
    for m in re.finditer(
        r"""<a\b[^>]*href=["']([^"']*/manga/([^"'/?#]+)/?)["'][^>]*>([\s\S]{0,200}?)</a>""",
        page,
        flags=re.I,
    ):
        slug = m.group(2)
        if slug in seen or slug in ("page", "feed", "genre", "tag"):
            continue
        label = _text(m.group(3))
        img_m = re.search(r"<img\b[^>]*>", m.group(3), flags=re.I)
        cover = None
        if img_m:
            cover = _attr(img_m.group(0), "data-src") or _attr(img_m.group(0), "src")
            if cover and cover.startswith("data:"):
                cover = None
        if not label:
            label = slug.replace("-", " ")
        seen.add(slug)
        mid = PREFIX + slug
        out.append(
            {
                "id": mid,
                "title": label,
                "title_ar": None,
                "description": "",
                "cover_remote": cover or f"{BASE_URL}/manga/{slug}/",
                "cover_url": f"/api/covers/{mid}",
                "year": None,
                "status": None,
                "tags": [],
                "original_language": "ja",
                "available_languages": ["ar"],
                "source": "asq",
            }
        )
        if len(out) >= limit:
            break
    return out


def parse_manga_page(page: str, slug: str = "") -> dict:
    """Parse a manga detail page: title, cover, status, year, tags, Arabic alt title."""
    m = re.search(r"<title[^>]*>([\s\S]*?)</title>", page, flags=re.I)
    title = clean_title(m.group(1)) if m else (slug or "بدون عنوان")

    title_ar = ""
    m = re.search(
        r"<h5>\s*أسماء\s*أخرى\s*</h5>\s*</div>\s*<div[^>]*summary-content[^>]*>([\s\S]*?)</div>",
        page,
    )
    if m:
        title_ar = _text(m.group(1)) or None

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
    m = re.search(r"<h5>\s*سنة\s*الإصدار\s*</h5>[\s\S]{0,400}?>\s*(\d{4})\s*<", page)
    if m:
        try:
            year = int(m.group(1))
        except ValueError:
            year = None

    status = None
    m = re.search(r"<h5>\s*الحالة\s*</h5>[\s\S]{0,300}?summary-content[^>]*>([\s\S]{0,80}?)</div>", page)
    if m:
        raw_status = _text(m.group(1))
        status = _STATUS_MAP.get(raw_status)
        if status is None and raw_status:
            status = raw_status[:20]

    tags: list[str] = []
    m = re.search(
        r"""<div[^>]*class=["'][^"']*genres-content[^"']*["'][^>]*>([\s\S]*?)</div>""",
        page,
        flags=re.I,
    )
    if m:
        seen: set[str] = set()
        for a in re.finditer(r"<a\b[^>]*>([\s\S]*?)</a>", m.group(1), flags=re.I):
            name = _text(a.group(1))
            if name.lower() in {"100%", "3asq", "العاشق"}:
                continue
            if name and name.lower() not in seen:
                seen.add(name.lower())
                tags.append(name)

    description = ""
    desc = _meta_content(page, "description")
    if desc and not desc.startswith("اقرأ مانجا") and "مانجا العاشق" not in desc:
        description = desc
    if not description:
        m = re.search(
            r"""<div[^>]*class=["'][^"']*(?:summary-description|manga-excerpt|description-summary)[^"']*["'][^>]*>([\s\S]*?)</div>""",
            page,
            flags=re.I,
        )
        if m:
            description = _text(m.group(1))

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


def search(query: str, limit: int = 20) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return browse(limit)
    cached = _cache_get(f"search:{q.lower()}:{limit}", 300)
    if cached is not None:
        return [dict(x) for x in cached]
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
    _cache_put(f"search:{q.lower()}:{limit}", items)
    return [dict(x) for x in items]


def browse(limit: int = 20) -> list[dict]:
    return browse_ordered("latest", limit)


# Madara (the WordPress theme 3asq runs) sorts its /manga/ listing with
# ?m_orderby=<key>. Unknown keys simply fall back to the default listing,
# so a theme change degrades to "latest" instead of breaking the home page.
_ORDER_KEYS = {"latest", "views", "trending", "rating", "alphabet", "new-manga"}


def browse_ordered(order: str = "latest", limit: int = 20) -> list[dict]:
    order = order if order in _ORDER_KEYS else "latest"
    cached = _cache_get(f"browse:{order}:{limit}", 600)
    if cached is not None:
        return [dict(x) for x in cached]
    url = f"{BASE_URL}/manga/" if order == "latest" else f"{BASE_URL}/manga/?m_orderby={order}"
    try:
        page = _get(url).text
    except AsqError:
        if order != "latest":
            return browse_ordered("latest", limit)
        page = _get(f"{BASE_URL}/").text
    items = parse_browse(page, limit=limit)
    if items:
        _cache_put(f"browse:{order}:{limit}", items)
    return [dict(x) for x in items]


def get_manga(manga_id: str) -> dict:
    slug = slug_of(manga_id)
    cached = _cache_get(f"manga:{slug}", 900)
    if cached is not None:
        return dict(cached)
    page = _get(f"{BASE_URL}/manga/{quote(slug)}/").text
    info = parse_manga_page(page, slug)
    info["id"] = PREFIX + slug
    info["slug"] = slug
    _cache_put(f"manga:{slug}", info)
    return dict(info)


def get_chapters(manga_id: str) -> list[dict]:
    slug = slug_of(manga_id)
    cached = _cache_get(f"chapters:{slug}", 180)
    if cached is not None:
        return [dict(x) for x in cached]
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
    if items:
        _cache_put(f"chapters:{slug}", items)
    return [dict(x) for x in items]


def get_chapter_pages(chapter_url: str) -> list[str]:
    if not chapter_url or not chapter_url.startswith(("http://", "https://")):
        raise AsqError("رابط الفصل غير صالح")
    cached = _cache_get(f"pages:{chapter_url}", 1800)
    if cached is not None:
        return list(cached)
    page = _get(chapter_url, referer=BASE_URL + "/").text
    urls = parse_chapter_images(page)
    if not urls:
        raise AsqError("لم نعثر على صفحات هذا الفصل")
    _cache_put(f"pages:{chapter_url}", urls)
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
    "browse",
    "browse_ordered",
    "clean_title",
    "download_chapter_images",
    "download_file",
    "fetch_cover",
    "get_chapter_pages",
    "get_chapters",
    "get_manga",
    "is_asq_chapter",
    "is_asq_id",
    "parse_browse",
    "parse_chapter_images",
    "parse_chapters",
    "parse_manga_page",
    "parse_search",
    "search",
    "slug_of",
]
