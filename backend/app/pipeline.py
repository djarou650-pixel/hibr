"""Background pipeline: library sync, page download, translation jobs, watcher."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import delete, func, select

from . import asq, blobstore, glossary, mangadex as md
from . import models, translator
from .config import (
    CHAPTERS_DIR,
    COVERS_DIR,
    DEFAULT_FONT_KEY,
    INITIAL_CHAPTER_LIMIT,
    MANGADEX_LANGS,
    POLL_INTERVAL_MINUTES,
    POLL_PAGE_LIMIT,
    REQUEST_TIMEOUT,
    USER_AGENT,
    font_path_for,
)
from .database import session_scope

logger = logging.getLogger("hibr.pipeline")

_stop = threading.Event()
_wake = threading.Event()
_threads: dict[str, threading.Thread] = {}
_threads_lock = threading.Lock()

_cancel_lock = threading.Lock()
_cache_write_lock = threading.Lock()
_builtin_defaults: dict[str, str] = {}
_glossary_defaults_lock = threading.Lock()
PAGE_WORKERS = 2

_at_home_lock = threading.Lock()
_at_home_cache: dict[str, tuple[float, dict]] = {}

ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


# ---------------------------------------------------------------------------
# Settings helpers (stored in the `settings` table)
# ---------------------------------------------------------------------------

def get_setting(key: str, default: str = "") -> str:
    with session_scope() as s:
        row = s.get(models.Setting, key)
        if row is not None and row.value is not None:
            return row.value
    return default


def set_setting(key: str, value: str) -> None:
    with session_scope() as s:
        row = s.get(models.Setting, key)
        if row is None:
            s.add(models.Setting(key=key, value=value))
        else:
            row.value = value


def default_auto_translate() -> bool:
    return get_setting("auto_translate_new", "1") == "1"


def translation_provider() -> str:
    return get_setting("translation_provider", "google") or "google"


def arabic_font_key() -> str:
    return get_setting("arabic_font", DEFAULT_FONT_KEY) or DEFAULT_FONT_KEY


def arabic_font_path() -> str:
    return font_path_for(arabic_font_key())


def text_scale() -> float:
    try:
        value = float(get_setting("text_scale", "1.0") or "1.0")
    except ValueError:
        value = 1.0
    return max(0.75, min(1.3, value))


def min_font_size() -> int:
    try:
        value = int(float(get_setting("min_font_size", "8") or "8"))
    except ValueError:
        value = 8
    return max(6, min(24, value))


def caption_style() -> str:
    value = (get_setting("caption_style", "box") or "box").strip().lower()
    return value if value in ("box", "outline") else "box"


def llm_config() -> dict:
    return {
        "base_url": get_setting("llm_base_url", "http://localhost:11434/v1") or "http://localhost:11434/v1",
        "model": get_setting("llm_model", "") or "",
        "api_key": get_setting("llm_api_key", "") or "",
    }


def _render_options() -> dict:
    return {
        "font_path": arabic_font_path(),
        "text_scale": text_scale(),
        "min_font_size": min_font_size(),
        "caption_style": caption_style(),
    }


# ---------------------------------------------------------------------------
# Notifications (persisted events shown in the app / pushed to the phone)
# ---------------------------------------------------------------------------

NOTIFICATION_KEEP = 200


def notify(kind: str, title: str, body: str = "", manga_id: str | None = None, chapter_id: int | None = None) -> None:
    """Record an event for the notifications feed. Never raises."""
    try:
        with session_scope() as s:
            s.add(
                models.Notification(
                    kind=kind,
                    title=str(title)[:200],
                    body=str(body or "")[:800],
                    manga_id=manga_id,
                    chapter_id=chapter_id,
                )
            )
            s.flush()
            newest = s.scalar(select(func.max(models.Notification.id)))
            if newest and newest > NOTIFICATION_KEEP:
                s.execute(
                    delete(models.Notification).where(models.Notification.id <= newest - NOTIFICATION_KEEP)
                )
    except Exception:  # noqa: BLE001
        logger.warning("could not store notification", exc_info=True)


def list_notifications(after_id: int = 0, limit: int = 20) -> dict:
    limit = max(1, min(int(limit or 20), 100))
    with session_scope() as s:
        query = select(models.Notification).order_by(models.Notification.id.desc())
        if after_id > 0:
            query = select(models.Notification).where(models.Notification.id > after_id).order_by(models.Notification.id.asc())
        rows = list(s.scalars(query.limit(limit if after_id <= 0 else 100)))
        unread = s.scalar(
            select(func.count()).select_from(models.Notification).where(models.Notification.read == False)  # noqa: E712
        ) or 0
    return {
        "items": [
            {
                "id": r.id,
                "kind": r.kind,
                "title": r.title,
                "body": r.body,
                "manga_id": r.manga_id,
                "chapter_id": r.chapter_id,
                "created_at": (r.created_at.isoformat() + "Z") if r.created_at else None,
                "read": bool(r.read),
            }
            for r in rows
        ],
        "unread": int(unread),
    }


def mark_notifications_read(ids: list[int] | None = None, mark_all: bool = False) -> int:
    with session_scope() as s:
        if mark_all:
            rows = list(s.scalars(select(models.Notification).where(models.Notification.read == False)))  # noqa: E712
        elif ids:
            rows = list(s.scalars(select(models.Notification).where(models.Notification.id.in_([int(i) for i in ids[:200]]))))
        else:
            rows = []
        for row in rows:
            row.read = True
        return len(rows)


def cover_cache_name(manga_id: str) -> str:
    """Local cover filename; ':' is not allowed in Windows paths."""
    return f"{str(manga_id).replace(':', '_')}.jpg"


def _is_asq_manga_id(manga_id: str | None) -> bool:
    return asq.is_asq_id(manga_id)


def _manga_source(manga) -> str:
    if manga is None:
        return "mangadex"
    return "asq" if (getattr(manga, "source", None) == "asq" or asq.is_asq_id(manga.id)) else "mangadex"


def friendly_error(exc: Exception | str) -> str:
    """Turn raw pipeline exceptions into a clear Arabic explanation."""
    msg = str(exc) or exc.__class__.__name__
    low = msg.lower()
    if "http 404" in low or "at-home" in low or "لم تُرجع mangadex" in msg or "external" in low:
        return "هذا الفصل مستضاف على منصة خارجية (مثل MangaPlus) أو حُذف من MangaDex، لذا لا تتوفر صفحاته للتنزيل أو الترجمة."
    if "http 429" in low or "too many requests" in low:
        return "رفض MangaDex الطلبات مؤقتًا (429)؛ أعد المحاولة بعد قليل."
    if "challenge" in low:
        return "طلب MangaDex تحققًا من المتصفح؛ أعد المحاولة بعد قليل."
    if "http 5" in low and "mangadex" in low:
        return "خادم MangaDex غير مستقر حاليًا؛ أعد المحاولة لاحقًا."
    if "تعذر الاتصال" in msg or "timed out" in low or "timeout" in low or "connect" in low:
        return "تعذّر الاتصال بالإنترنت أو بالخادم؛ تحقق من الاتصال وأعد المحاولة."
    if "all providers" in low or "google translate failed" in low or "mymemory" in low or "argos" in low or "llm" in low:
        return "تعذّرت الترجمة: جميع مزوّدي الترجمة غير متاحين حاليًا. جرّب مزوّدًا آخر من الإعدادات أو أعد المحاولة."
    if "no such file" in low or "missing original page" in low or "فشل تحميل" in msg:
        return "تعذّر تجهيز صفحات هذا الفصل (ملف مفقود أو تنزيل غير مكتمل). أعد المحاولة."
    if "winerror 32" in low or "being used by another process" in low or "permission denied" in low:
        return "تعذّر حفظ ملف الصورة لأن برنامجًا آخر (مثل ماسح الفيروسات) يستخدمه مؤقتًا؛ أعد المحاولة."
    return msg[:500]


# ---------------------------------------------------------------------------
# Job controls (pause / cancel flags for running jobs)
# ---------------------------------------------------------------------------

_control: dict[int, str] = {}


def _set_control(job_id: int, action: str) -> None:
    with _cancel_lock:
        _control[job_id] = action


def _get_control(job_id: int) -> str | None:
    with _cancel_lock:
        return _control.get(job_id)


def _clear_control(job_id: int) -> None:
    with _cancel_lock:
        _control.pop(job_id, None)


# ---------------------------------------------------------------------------
# Glossary helpers
# ---------------------------------------------------------------------------

def _custom_glossary_rows(manga_id: str | None) -> list[dict]:
    if not manga_id:
        return []
    with session_scope() as s:
        rows = list(
            s.scalars(
                select(models.GlossaryEntry)
                .where(models.GlossaryEntry.manga_id == manga_id)
                .order_by(models.GlossaryEntry.source)
            )
        )
    return [
        {
            "id": r.id,
            "source": r.source,
            "target": r.target,
            "default_translation": r.default_translation,
            "origin": "custom",
            "overrides_builtin": False,
        }
        for r in rows
    ]


def glossary_entries_for(manga_id: str | None) -> list[dict]:
    """Merged (built-in + custom) glossary for a manga. Built-in defaults are cached in memory."""
    builtin = glossary.builtin_entries()
    with _glossary_defaults_lock:
        for entry in builtin:
            cached = _builtin_defaults.get(entry["source"].strip().lower())
            if cached:
                entry["default_translation"] = cached
    custom = _custom_glossary_rows(manga_id)
    return glossary.merge_entries(builtin, custom)


def _fill_glossary_defaults(entries: list[dict], provider: str) -> None:
    """Learn how the MT engine renders each glossary source, so we can replace it later.

    Missing defaults are computed in one batched translation call; results for
    custom entries are persisted, built-in ones are cached in memory.
    """
    missing: list[dict] = []
    seen: set[str] = set()
    for entry in entries:
        if str(entry.get("default_translation") or "").strip():
            continue
        key = str(entry.get("source") or "").strip().lower()
        if not key:
            continue
        if entry.get("origin") == "builtin":
            with _glossary_defaults_lock:
                cached = _builtin_defaults.get(key)
            if cached:
                entry["default_translation"] = cached
                continue
        if key in seen:
            continue
        seen.add(key)
        missing.append(entry)
    if not missing:
        return
    sources = [str(e["source"]).strip() for e in missing]
    try:
        outs = translator.translate_texts(sources, source_lang="en", provider=provider)
    except Exception as exc:  # noqa: BLE001
        logger.warning("glossary default lookup failed: %s", exc)
        return
    for entry, out in zip(missing, outs):
        value = str(out or "").strip()
        source = str(entry["source"]).strip()
        if not value or value == source:
            continue
        entry["default_translation"] = value
        key = source.lower()
        if entry.get("origin") == "builtin":
            with _glossary_defaults_lock:
                _builtin_defaults[key] = value
        elif entry.get("id"):
            with session_scope() as s:
                row = s.get(models.GlossaryEntry, entry["id"])
                if row is not None and not row.default_translation:
                    row.default_translation = value


def get_glossary(manga_id: str) -> list[dict]:
    with session_scope() as s:
        if s.get(models.Manga, manga_id) is None:
            raise ValueError("manga not found")
    return glossary_entries_for(manga_id)


def replace_glossary(manga_id: str, items: list[dict]) -> list[dict]:
    """Replace the custom glossary of a manga. Built-ins stay unless overridden by source."""
    provider = translation_provider()
    cleaned: dict[str, tuple[str, str]] = {}
    for item in items:
        source = str(item.get("source") or "").strip()[:120]
        target = str(item.get("target") or "").strip()[:200]
        if not source or not target:
            continue
        cleaned[source.lower()] = (source, target)
    # Learn MT's own rendering for each entry once, so sentence-level replacement works.
    # LLM prompts receive the glossary directly, so no default lookup is needed there.
    defaults: dict[str, str] = {}
    if cleaned and provider != "llm":
        sources = [src for src, _ in cleaned.values()]
        try:
            outs = translator.translate_texts(sources, source_lang="en", provider=provider)
            for (key, (src, _tgt)), out in zip(cleaned.items(), outs):
                val = str(out or "").strip()
                if val and val != src:
                    defaults[key] = val
        except Exception as exc:  # noqa: BLE001
            logger.warning("glossary default lookup failed: %s", exc)
    with session_scope() as s:
        if s.get(models.Manga, manga_id) is None:
            raise ValueError("manga not found")
        old = list(s.scalars(select(models.GlossaryEntry).where(models.GlossaryEntry.manga_id == manga_id)))
        for row in old:
            s.delete(row)
        s.flush()
        for key, (src, tgt) in cleaned.items():
            s.add(
                models.GlossaryEntry(
                    manga_id=manga_id,
                    source=src,
                    source_key=key,
                    target=tgt,
                    default_translation=defaults.get(key),
                )
            )
    return glossary_entries_for(manga_id)


# ---------------------------------------------------------------------------
# Chapter ordering / paths
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")


def number_value(number: str | None) -> float:
    if not number:
        return 0.0
    m = _NUM_RE.search(str(number))
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
        return 0.0


def sort_chapters(chapters: list) -> list:
    return sorted(chapters, key=lambda c: (number_value(c.number), c.number or ""))


def chapter_dir(chapter_id: int) -> Path:
    path = CHAPTERS_DIR / str(chapter_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

def _get_at_home(source_id: str, force: bool = False) -> dict:
    with _at_home_lock:
        cached = _at_home_cache.get(source_id)
        if cached and not force and (time.time() - cached[0]) < 600:
            return cached[1]
    data = md.get_at_home(source_id)
    with _at_home_lock:
        _at_home_cache[source_id] = (time.time(), data)
    return data


def _download_one(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(timeout=60, headers=headers, follow_redirects=True) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise md.MangaDexError(f"HTTP {resp.status_code} while downloading page")
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                    if chunk:
                        fh.write(chunk)
    # On Windows an antivirus/indexer can briefly hold the temp file; retry the rename.
    for attempt in range(4):
        try:
            tmp.replace(dest)
            break
        except PermissionError:
            if attempt == 3:
                raise
            time.sleep(0.15 * (attempt + 1))
    blobstore.sync_file(dest)


def _download_pages(source_id: str, dest_dir: Path, force_refresh: bool = False) -> list[tuple[str, str]]:
    """Download all original pages of a chapter. Returns [(filename, ext), ...]."""
    home = _get_at_home(source_id, force=force_refresh)
    files: list[str] = list(home.get("data") or [])
    kind = "data"
    if not files:
        files = list(home.get("data_saver") or [])
        kind = "data-saver"
    base_url = home.get("base_url")
    chapter_hash = home.get("hash")
    if not (files and base_url and chapter_hash):
        raise md.MangaDexError("لم تُرجع MangaDex صفحات هذا الفصل (قد يكون الفصل خارجيًا أو محذوفًا).")

    orig_dir = dest_dir / "orig"
    orig_dir.mkdir(parents=True, exist_ok=True)

    # Clean old files with other extensions to avoid stale gallery.
    expected: list[tuple[str, str]] = []
    for idx, remote_name in enumerate(files):
        ext = Path(remote_name).suffix.lower()
        if ext not in ALLOWED_EXTS:
            ext = ".jpg"
        expected.append((f"orig/{idx:03d}{ext}", ext))
    keep_names = {name for name, _ in expected}
    for old in orig_dir.iterdir():
        if old.is_file() and f"orig/{old.name}" not in keep_names:
            try:
                old.unlink()
            except OSError:
                pass

    def fetch(item: tuple[int, str]) -> None:
        idx, remote_name = item
        rel, _ext = expected[idx]
        dest = dest_dir / rel
        if dest.exists() and dest.stat().st_size > 200:
            return
        url = f"{base_url}/{kind}/{chapter_hash}/{remote_name}"
        _download_one(url, dest)

    items = list(enumerate(files))
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, items))
    except Exception as exc:  # noqa: BLE001
        first_err = exc
        logger.warning("page download failed for %s (%s); refreshing at-home URL", source_id, exc)
        # URL may have expired: refresh once and retry failed pages.
        home = _get_at_home(source_id, force=True)
        files = list(home.get("data") or [])
        kind = "data"
        if not files:
            files = list(home.get("data_saver") or [])
            kind = "data-saver"
        base_url, chapter_hash = home.get("base_url"), home.get("hash")
        if not (files and base_url and chapter_hash) or len(files) != len(expected):
            raise first_err
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, items))

    time.sleep(0.05)
    for rel, _ext in expected:
        if not (dest_dir / rel).exists():
            raise md.MangaDexError("فشل تحميل إحدى صفحات الفصل.")
    return [(name, ext) for name, ext in expected]


def _page_files_available(cdir: Path, pages: list) -> bool:
    """True when every page file exists locally (restoring mirrored files from the DB if needed)."""
    if not pages:
        return False
    ok = True
    for p in pages:
        fp = cdir / p.filename
        if not fp.exists():
            blobstore.restore_file(fp)
        try:
            if not fp.exists() or fp.stat().st_size <= 200:
                ok = False
        except OSError:
            ok = False
    return ok


def _ensure_asq_original_pages(chapter_id: int, chapter_url: str, cdir: Path) -> list[tuple[int, str]]:
    """Download the Arabic pages of a 3asq chapter into orig/ and store Page rows."""
    existing = None
    if (cdir / "orig").exists():
        # Resume an interrupted download without re-fetching finished pages.
        with session_scope() as s:
            chapter = s.get(models.Chapter, chapter_id)
            if chapter is not None and chapter.source_base_url == chapter_url:
                rows = list(s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id)))
                if rows and _page_files_available(cdir, rows):
                    return [(p.index, p.filename) for p in sorted(rows, key=lambda p: p.index)]
    if not str(chapter_url or "").startswith(("http://", "https://")):
        # Fallback for rows that only carry "asq:<slug>:<chap>" as source_id.
        parts = str(chapter_url or "").split(":")
        if len(parts) == 3 and parts[0] == "asq" and parts[1] and parts[2]:
            chapter_url = f"{asq.BASE_URL}/manga/{parts[1]}/{parts[2]}/"
        else:
            raise ValueError("رابط الفصل غير متوفر")
    urls = asq.get_chapter_pages(chapter_url)
    downloaded = asq.download_chapter_images(urls, cdir, chapter_url)
    for rel, _ext in downloaded:
        blobstore.sync_file(cdir / rel)
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        s.execute(delete(models.Page).where(models.Page.chapter_id == chapter_id))
        result: list[tuple[int, str]] = []
        for idx, (rel, _ext) in enumerate(downloaded):
            s.add(models.Page(chapter_id=chapter_id, index=idx, filename=rel))
            result.append((idx, rel))
        chapter.pages_count = len(downloaded)
        chapter.error = None
    return result


def ensure_original_pages(chapter_id: int) -> list[tuple[int, str]]:
    """Make sure original page files + Page rows exist. Returns [(index, filename)]."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        pages = list(s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id).order_by(models.Page.index)))
        cdir = chapter_dir(chapter_id)
        if pages and _page_files_available(cdir, pages):
            return [(p.index, p.filename) for p in pages]
        source_id = chapter.source_id
        pages_count = chapter.pages_count
        chapter_url = chapter.source_base_url
        is_asq = asq.is_asq_chapter(source_id, chapter_url)

    if is_asq:
        return _ensure_asq_original_pages(chapter_id, chapter_url or source_id, cdir)

    downloaded = _download_pages(source_id, cdir)

    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        s.execute(delete(models.Page).where(models.Page.chapter_id == chapter_id))
        result: list[tuple[int, str]] = []
        for idx, (rel, _ext) in enumerate(downloaded):
            s.add(models.Page(chapter_id=chapter_id, index=idx, filename=rel))
            result.append((idx, rel))
        chapter.pages_count = len(downloaded)
        chapter.source_base_url = None
    return result


def page_file_for_serving(chapter_id: int, index: int, prefer_original: bool = False) -> tuple[Path, str, bool]:
    """Return (path, media_type, is_translated_page). Downloads originals on demand."""
    import mimetypes

    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise FileNotFoundError("chapter not found")
        page = s.scalar(
            select(models.Page).where(models.Page.chapter_id == chapter_id, models.Page.index == index)
        )
        cdir = chapter_dir(chapter_id)
        if page is not None and page.ar_filename and not prefer_original:
            ar_path = cdir / page.ar_filename
            if not ar_path.exists():
                blobstore.restore_file(ar_path)
            if ar_path.exists() and ar_path.stat().st_size > 500:
                return ar_path, "image/jpeg", True

    pages = ensure_original_pages(chapter_id)
    by_index = {i: name for i, name in pages}
    if index not in by_index:
        raise FileNotFoundError("page not found")
    orig = cdir / by_index[index]
    mime = mimetypes.guess_type(str(orig))[0] or "image/jpeg"
    return orig, mime, False


# ---------------------------------------------------------------------------
# Page layouts (bubble editor + re-rendering)
# ---------------------------------------------------------------------------

def _layout_path(chapter_id: int, index: int) -> Path:
    return chapter_dir(chapter_id) / "layout" / f"{index:03d}.json"


def _save_layout_file(chapter_id: int, index: int, layout: dict) -> None:
    path = _layout_path(chapter_id, index)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.part")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(layout, fh, ensure_ascii=False)
    tmp.replace(path)
    blobstore.sync_file(path)


def _layout_is_stale(layout: dict) -> bool:
    """Old analysis layouts are lazily rebuilt with per-line boxes; edited ones are kept."""
    if layout.get("edited"):
        return False
    try:
        return int(layout.get("version") or 1) < int(translator.LAYOUT_VERSION)
    except (TypeError, ValueError):
        return True


def load_layout(chapter_id: int, index: int) -> dict | None:
    path = _layout_path(chapter_id, index)
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _translation_context(manga_id: str) -> tuple[str, list[dict], dict | None]:
    """Provider + glossary (with learned MT defaults) + optional LLM config for a manga."""
    provider = translation_provider()
    entries = glossary_entries_for(manga_id)
    if entries and provider != "llm":
        try:
            _fill_glossary_defaults(entries, provider)
        except Exception as exc:  # noqa: BLE001
            logger.warning("glossary defaults failed: %s", exc)
    llm_conf = llm_config() if provider == "llm" else None
    return provider, entries, llm_conf


def _render_page_file(chapter_id: int, index: int, src: Path, layout: dict, opts: dict | None = None) -> int:
    """Render a page layout to ar/NNN.jpg, persist the layout and mark the page translated."""
    options = opts or _render_options()
    dst_rel = f"ar/{index:03d}.jpg"
    cdir = chapter_dir(chapter_id)
    dst = cdir / dst_rel
    drawn = translator.render_layout(
        src,
        dst,
        layout,
        font_path=options["font_path"],
        text_scale=options["text_scale"],
        min_font_size=options["min_font_size"],
        caption_style=options["caption_style"],
    )
    _save_layout_file(chapter_id, index, layout)
    blobstore.sync_file(dst)
    with session_scope() as s:
        page = s.scalar(
            select(models.Page).where(models.Page.chapter_id == chapter_id, models.Page.index == index)
        )
        if page is None:
            s.add(
                models.Page(
                    chapter_id=chapter_id,
                    index=index,
                    filename=f"orig/{src.name}",
                    ar_filename=dst_rel,
                    error=None,
                )
            )
        else:
            page.ar_filename = dst_rel
            page.error = None
    return drawn


def get_page_layout(chapter_id: int, index: int, translate_if_missing: bool = True) -> dict:
    """Return the stored layout for a page, analysing + translating it on first use."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise FileNotFoundError("chapter not found")
        manga_id = chapter.manga_id
        source_lang = chapter.language
        pages_count = chapter.pages_count or 0
    if source_lang == "ar":
        raise ValueError("فصول المصدر العربي لا تحتاج إلى محرر ترجمة")

    layout = load_layout(chapter_id, index)
    pages = ensure_original_pages(chapter_id)
    by_index = {i: name for i, name in pages}
    if index not in by_index:
        raise FileNotFoundError("page not found")
    if layout is not None and not _layout_is_stale(layout):
        return layout
    if not translate_if_missing:
        raise FileNotFoundError("layout not found")
    src = chapter_dir(chapter_id) / by_index[index]
    provider, entries, llm_conf = _translation_context(manga_id)
    layout = translator.analyze_page(
        src,
        lambda texts: _translate_with_cache(
            texts, source_lang, provider, glossary_entries=entries, llm_config=llm_conf
        ),
    )
    _render_page_file(chapter_id, index, src, layout)
    return layout


def update_page_layout(chapter_id: int, index: int, blocks: list[dict]) -> dict:
    """Apply manual bubble edits and re-render just this page."""
    layout = get_page_layout(chapter_id, index)
    blocks_layout = layout.get("blocks") or []
    for i, patch in enumerate(blocks or []):
        if i >= len(blocks_layout) or not isinstance(patch, dict):
            continue
        target = blocks_layout[i]
        if "translated" in patch and patch["translated"] is not None:
            target["translated"] = str(patch["translated"])[:1200]
        if "hidden" in patch:
            target["hidden"] = bool(patch["hidden"])
        if "style" in patch and patch["style"] in ("box", "outline", ""):
            if patch["style"]:
                target["style"] = patch["style"]
            else:
                target.pop("style", None)
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise FileNotFoundError("chapter not found")
        manga_id = chapter.manga_id
    pages = ensure_original_pages(chapter_id)
    by_index = {i: name for i, name in pages}
    if index not in by_index:
        raise FileNotFoundError("page not found")
    src = chapter_dir(chapter_id) / by_index[index]
    drawn = _render_page_file(chapter_id, index, src, layout)
    # Mark the page layout owner as edited (kept in the JSON for the UI).
    layout["edited"] = True
    _save_layout_file(chapter_id, index, layout)
    return {"layout": layout, "drawn": drawn, "manga_id": manga_id}


def rerender_chapter(chapter_id: int) -> dict:
    """Re-render already-translated pages with the current font/size/style settings."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise FileNotFoundError("chapter not found")
        manga_id = chapter.manga_id
        source_lang = chapter.language
    if source_lang == "ar":
        return {"rerendered": 0, "skipped": 0}
    opts = _render_options()
    pages = ensure_original_pages(chapter_id)
    by_index = {i: name for i, name in pages}
    cdir = chapter_dir(chapter_id)
    with session_scope() as s:
        rows = {
            p.index: p
            for p in s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id))
        }
    context = None
    rerendered = 0
    skipped = 0
    for idx, name in pages:
        row = rows.get(idx)
        has_ar = bool(row is not None and row.ar_filename and (cdir / row.ar_filename).exists())
        if not has_ar:
            skipped += 1
            continue
        src = cdir / name
        if not src.exists():
            skipped += 1
            continue
        layout = load_layout(chapter_id, idx)
        try:
            if layout is None or _layout_is_stale(layout):
                if context is None:
                    context = _translation_context(manga_id)
                provider, entries, llm_conf = context
                layout = translator.analyze_page(
                    src,
                    lambda texts: _translate_with_cache(
                        texts, source_lang, provider, glossary_entries=entries, llm_config=llm_conf
                    ),
                )
            _render_page_file(chapter_id, idx, src, layout, opts)
            rerendered += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("rerender failed for chapter %s page %s: %s", chapter_id, idx, exc)
            skipped += 1
    return {"rerendered": rerendered, "skipped": skipped, "manga_id": manga_id}


# ---------------------------------------------------------------------------
# Job queue
# ---------------------------------------------------------------------------

def enqueue_translation(chapter_id: int, priority: int = 100) -> int | None:
    """Queue a chapter for Arabic translation. Returns job id (or None if nothing to do)."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        if chapter.language == "ar":
            chapter.status = "ready"
            chapter.is_translated = True
            chapter.error = None
            return None
        if chapter.status in ("queued", "translating"):
            job = s.scalar(
                select(models.Job).where(models.Job.chapter_id == chapter_id).order_by(models.Job.id.desc()).limit(1)
            )
            if job is None:
                return None
            # Manual requests jump ahead of automatic/bulk jobs already queued.
            if job.status == "queued" and priority > job.priority:
                job.priority = priority
                job_id = job.id
            elif job.status == "queued":
                return job.id
            else:
                return job.id
        else:
            chapter.status = "queued"
            chapter.error = None
            if chapter.is_translated and chapter.status == "available":
                chapter.is_translated = False
            job = models.Job(
                chapter_id=chapter_id,
                status="queued",
                progress=0,
                priority=max(0, int(priority)),
                message="في قائمة الانتظار",
            )
            s.add(job)
            s.flush()
            job_id = job.id
    _wake.set()
    return job_id


def _latest_job_for_chapter(session, chapter_id: int) -> models.Job | None:
    return session.scalar(
        select(models.Job).where(models.Job.chapter_id == chapter_id).order_by(models.Job.id.desc()).limit(1)
    )


def pause_chapter(chapter_id: int) -> None:
    """Pause a queued/running translation; already translated pages are kept."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        if chapter.status not in ("queued", "translating"):
            raise ValueError("لا توجد ترجمة جارية لهذا الفصل")
        job = _latest_job_for_chapter(s, chapter_id)
        if job is None:
            chapter.status = "paused"
            return
        if job.status == "queued":
            job.status = "paused"
            job.message = "أُوقفت مؤقتًا"
            chapter.status = "paused"
        else:
            job_id = job.id
            _set_control(job_id, "pause")
    if chapter.status == "translating":
        _wake.set()


def cancel_chapter(chapter_id: int) -> None:
    """Cancel a queued/running/paused translation."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        job = _latest_job_for_chapter(s, chapter_id)
        if job is not None and job.status == "queued":
            job.status = "cancelled"
            job.message = "أُلغيت الترجمة"
            job.finished_at = models.utcnow()
            chapter.status = "available"
            chapter.error = None
            return
        if job is not None and job.status == "paused":
            job.status = "cancelled"
            job.message = "أُلغيت الترجمة"
            job.finished_at = models.utcnow()
            chapter.status = "available"
            chapter.error = None
            return
        if job is not None and job.status == "running":
            _set_control(job.id, "cancel")
            return
        if chapter.status in ("queued", "translating", "paused"):
            chapter.status = "available"
            chapter.error = None


def resume_chapter(chapter_id: int) -> None:
    """Resume a paused translation (or restart a cancelled/failed one with priority)."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        if chapter.language == "ar":
            return
        job = _latest_job_for_chapter(s, chapter_id)
        if job is not None and job.status == "paused":
            job.status = "queued"
            job.priority = max(job.priority, 100)
            job.message = "في قائمة الانتظار"
            job.error = None
            chapter.status = "queued"
            chapter.error = None
            job_id = job.id
        elif chapter.status in ("queued", "translating"):
            return
        else:
            chapter.status = "queued"
            chapter.error = None
            job = models.Job(
                chapter_id=chapter_id,
                status="queued",
                progress=0,
                priority=100,
                message="في قائمة الانتظار",
            )
            s.add(job)
            s.flush()
            job_id = job.id
    _clear_control(job_id)
    _wake.set()


def retry_page(chapter_id: int, index: int) -> dict:
    """Retry a single page of a chapter (already translated pages are skipped)."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        if chapter.language == "ar":
            raise ValueError("الفصل بالعربية أصلًا")
        page = s.scalar(
            select(models.Page).where(models.Page.chapter_id == chapter_id, models.Page.index == index)
        )
        if page is None:
            raise ValueError("page not found")
        page.error = None
        page.ar_filename = None
    enqueue_translation(chapter_id, priority=100)
    return {"ok": True}


def ignore_chapter(chapter_id: int) -> None:
    """Hide a failed chapter from the failed list without translating it."""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is None:
            raise ValueError("chapter not found")
        job = _latest_job_for_chapter(s, chapter_id)
        if job is not None and job.status in ("queued", "paused"):
            job.status = "cancelled"
            job.finished_at = models.utcnow()
        elif job is not None and job.status == "running":
            _set_control(job.id, "cancel")
        chapter.status = "ignored"
        chapter.error = None


def bulk_translate(manga_id: str, limit: int = 50, include_failed: bool = False) -> dict:
    """Queue every untranslated non-Arabic chapter of a manga (background priority)."""
    allowed = {"available", "ignored"}
    if include_failed:
        allowed.add("failed")
    queued = 0
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise ValueError("manga not found")
        chapters = list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == manga_id)))
        chapters = [c for c in sort_chapters(chapters) if c.language != "ar" and c.status in allowed and not c.is_translated]
        for chapter in chapters[: max(1, min(int(limit), 500))]:
            if enqueue_translation(chapter.id, priority=50) is not None:
                queued += 1
    return {"queued": queued, "candidates": len(chapters)}


def _claim_next_job() -> int | None:
    with session_scope() as s:
        job = s.scalar(
            select(models.Job)
            .where(models.Job.status == "queued")
            .order_by(models.Job.priority.desc(), models.Job.id.asc())
            .limit(1)
        )
        if job is None:
            return None
        job.status = "running"
        job.started_at = models.utcnow()
        job.message = "بدء الترجمة"
        chapter = s.get(models.Chapter, job.chapter_id)
        if chapter is not None:
            chapter.status = "translating"
            chapter.error = None
        job_id = job.id
    _clear_control(job_id)
    return job_id


def _update_job(job_id: int, **fields) -> None:
    with session_scope() as s:
        job = s.get(models.Job, job_id)
        if job is not None:
            for k, v in fields.items():
                setattr(job, k, v)


def _cache_key(text: str, lang: str, provider: str, context: str = "") -> str:
    payload = f"{lang}\x1f{context + chr(31) if context else ''}{text}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _translate_with_cache(
    texts: list[str],
    source_lang: str,
    provider: str,
    glossary_entries: list[dict] | None = None,
    llm_config: dict | None = None,
) -> list[str]:
    lang = source_lang or "en"
    entries = glossary_entries or []
    # Generic providers keep the original cache keys (lang + text). LLM output
    # depends on the model and on the glossary, so those are part of its key.
    context = ""
    if provider == "llm":
        model = str((llm_config or {}).get("model") or "")
        context = f"llm:{model}:{glossary.signature(entries)}"
    keys = [_cache_key(t, lang, provider, context) for t in texts]
    with session_scope() as s:
        rows = list(
            s.scalars(select(models.TranslationCache).where(models.TranslationCache.source_hash.in_(keys)))
        )
        cached = {r.source_hash: r.translated_text for r in rows}
    # Deduplicate within the batch: the same line often appears in several
    # bubbles (e.g. "PAN!"), and a repeated primary key would otherwise make
    # the cache insert fail with a UNIQUE constraint error.
    text_by_key = {k: t for k, t in zip(keys, texts)}
    missing_keys: list[str] = []
    seen: set[str] = set()
    for k in keys:
        if k in cached or k in seen:
            continue
        seen.add(k)
        missing_keys.append(k)
    if missing_keys:
        translated = translator.translate_texts(
            [text_by_key[k] for k in missing_keys],
            source_lang=lang,
            provider=provider,
            llm_config=llm_config,
            glossary_entries=entries if provider == "llm" else None,
        )
        new_entries: dict[str, str] = {}
        for k, out in zip(missing_keys, translated):
            if not out:
                continue
            cached[k] = out
            new_entries[k] = out
        if new_entries:
            # Two page workers can translate the same line at once; serialise the
            # check-then-insert so the second writer skips keys the first stored.
            try:
                with _cache_write_lock, session_scope() as s:
                    existing = set(
                        s.scalars(
                            select(models.TranslationCache.source_hash).where(
                                models.TranslationCache.source_hash.in_(list(new_entries))
                            )
                        )
                    )
                    for k, out in new_entries.items():
                        if k in existing:
                            continue
                        s.add(
                            models.TranslationCache(
                                source_hash=k, source_text=text_by_key[k], translated_text=out
                            )
                        )
            except Exception:  # noqa: BLE001
                # Cache is an optimisation only — never fail a translation job over it.
                logger.warning("failed to persist translation cache", exc_info=True)
    # Glossaries are applied after the (cached) machine translation, so editing
    # a glossary entry takes effect without re-querying the translator.
    out_list: list[str] = []
    for k, t in zip(keys, texts):
        value = cached.get(k, t)
        if entries:
            try:
                value = glossary.apply_glossary(t, value, entries)
            except Exception:  # noqa: BLE001
                pass
        out_list.append(value)
    return out_list


def _run_translation_job(job_id: int) -> None:
    with session_scope() as s:
        job = s.get(models.Job, job_id)
        if job is None:
            return
        chapter_id = job.chapter_id
        chapter = s.get(models.Chapter, chapter_id)
        source_lang = chapter.language if chapter is not None else "en"
        manga_id = chapter.manga_id if chapter is not None else None

    provider, entries, llm_conf = _translation_context(manga_id) if manga_id else (translation_provider(), [], None)
    opts = _render_options()
    cdir = chapter_dir(chapter_id)
    try:
        pages = ensure_original_pages(chapter_id)
    except Exception as exc:  # noqa: BLE001
        message = friendly_error(exc)
        logger.warning("job %s: cannot prepare pages: %s", job_id, exc)
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            if job is not None:
                job.status = "failed"
                job.error = message
                job.message = "فشلت الترجمة"
                job.finished_at = models.utcnow()
            chapter = s.get(models.Chapter, chapter_id)
            if chapter is not None:
                chapter.status = "failed"
                chapter.error = message
        _clear_control(job_id)
        _notify_translation_failed(chapter_id, message)
        return
    total = len(pages)

    with session_scope() as s:
        rows = {
            p.index: p
            for p in s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id))
        }
    pending: list[tuple[int, str]] = []
    for idx, filename in pages:
        row = rows.get(idx)
        ar_path = cdir / row.ar_filename if row is not None and row.ar_filename else None
        ar_ok = bool(ar_path is not None and ar_path.exists() and ar_path.stat().st_size > 500)
        if not ar_ok:
            pending.append((idx, filename))
    if not pending:
        _finish_ready(job_id, chapter_id, total)
        return

    with session_scope() as s:
        for idx in [i for i, _ in pending]:
            page = s.scalar(
                select(models.Page).where(models.Page.chapter_id == chapter_id, models.Page.index == idx)
            )
            if page is not None:
                page.error = None

    done_count = total - len(pending)
    _update_job(job_id, progress=max(2, min(99, int(100 * done_count / max(1, total)))), message=f"ترجمة {done_count} من {total} صفحة")

    def process_one(idx: int, filename: str) -> tuple[int, str, str | None]:
        if _get_control(job_id) or _stop.is_set():
            return (idx, "stopped", None)
        src = cdir / filename
        try:
            if not src.exists():
                raise FileNotFoundError(f"missing original page {idx}")
            layout = translator.analyze_page(
                src,
                lambda texts: _translate_with_cache(
                    texts, source_lang, provider, glossary_entries=entries, llm_config=llm_conf
                ),
            )
            _render_page_file(chapter_id, idx, src, layout, opts)
            return (idx, "done", None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("chapter %s page %s failed: %s", chapter_id, idx, exc)
            message = friendly_error(exc)
            try:
                with session_scope() as s:
                    page = s.scalar(
                        select(models.Page).where(
                            models.Page.chapter_id == chapter_id, models.Page.index == idx
                        )
                    )
                    if page is not None:
                        page.error = message
            except Exception:  # noqa: BLE001
                logger.exception("could not record page error")
            return (idx, "failed", message)

    results: list[tuple[int, str, str | None]] = []
    workers = max(1, min(PAGE_WORKERS, len(pending)))
    progress_lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(process_one, idx, fn): idx for idx, fn in pending}
        for fut in as_completed(futures):
            idx = futures[fut]
            if fut.cancelled():
                continue
            try:
                res = fut.result()
            except Exception as exc:  # noqa: BLE001
                res = (idx, "failed", friendly_error(exc))
            results.append(res)
            if res[1] == "done":
                with progress_lock:
                    done_count += 1
                    pct = min(99, int(100 * done_count / max(1, total)))
                    _update_job(job_id, progress=pct, message=f"ترجمة {done_count} من {total} صفحة")
            if _get_control(job_id):
                for f in futures:
                    f.cancel()

    if _stop.is_set() and not _get_control(job_id):
        # Server is shutting down or a backup is being restored: hand the job
        # back to the queue so it resumes with the remaining pages next start.
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            if job is not None and job.status == "running":
                job.status = "queued"
                job.started_at = None
                job.message = "استئناف بعد إعادة التشغيل"
            chapter = s.get(models.Chapter, chapter_id)
            if chapter is not None and chapter.status == "translating":
                chapter.status = "queued"
        _clear_control(job_id)
        return

    control = _get_control(job_id)
    if control in ("pause", "cancel"):
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            if job is not None:
                if control == "pause":
                    job.status = "paused"
                    job.message = "أُوقفت الترجمة مؤقتًا"
                else:
                    job.status = "cancelled"
                    job.message = "أُلغيت الترجمة"
                    job.finished_at = models.utcnow()
            chapter = s.get(models.Chapter, chapter_id)
            if chapter is not None:
                if control == "pause":
                    chapter.status = "paused"
                else:
                    chapter.status = "available"
                chapter.error = None
        _clear_control(job_id)
        return

    failed = [(idx, msg) for idx, status, msg in results if status == "failed"]
    if failed:
        failed.sort()
        parts = [f"الصفحة {idx + 1}: {msg}" for idx, msg in failed[:3]]
        more = f" (و{len(failed) - 3} صفحات أخرى)" if len(failed) > 3 else ""
        message = "تعذّرت ترجمة " + "، ".join(parts) + more
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            if job is not None:
                job.status = "failed"
                job.error = message[:900]
                job.message = "فشلت الترجمة"
                job.finished_at = models.utcnow()
            chapter = s.get(models.Chapter, chapter_id)
            if chapter is not None:
                chapter.status = "failed"
                chapter.error = message[:900]
                chapter.pages_count = total
        _clear_control(job_id)
        _notify_translation_failed(chapter_id, message)
        return

    _finish_ready(job_id, chapter_id, total)


def _finish_ready(job_id: int, chapter_id: int, total: int) -> None:
    manga_title = ""
    chapter_number = ""
    with session_scope() as s:
        chapter = s.get(models.Chapter, chapter_id)
        if chapter is not None:
            chapter.is_translated = True
            chapter.status = "ready"
            chapter.error = None
            chapter.pages_count = total
            chapter_number = chapter.number or ""
            manga = s.get(models.Manga, chapter.manga_id)
            if manga is not None:
                manga_title = manga.title_ar or manga.title or ""
        job = s.get(models.Job, job_id)
        if job is not None:
            job.status = "done"
            job.progress = 100
            job.error = None
            job.message = "اكتملت الترجمة"
            job.finished_at = models.utcnow()
    _clear_control(job_id)
    if manga_title:
        notify(
            "translation_done",
            f"اكتملت الترجمة في «{manga_title}»",
            f"الفصل {chapter_number} جاهز للقراءة.",
            chapter_id=chapter_id,
        )


def _notify_translation_failed(chapter_id: int, message: str) -> None:
    try:
        with session_scope() as s:
            chapter = s.get(models.Chapter, chapter_id)
            manga = s.get(models.Manga, chapter.manga_id) if chapter is not None else None
            manga_title = (manga.title_ar or manga.title) if manga is not None else ""
            number = chapter.number if chapter is not None else ""
        if manga_title:
            notify(
                "translation_failed",
                f"تعذّرت الترجمة في «{manga_title}»",
                f"الفصل {number}: {str(message)[:200]}",
                manga_id=manga.id if manga is not None else None,
                chapter_id=chapter_id,
            )
    except Exception:  # noqa: BLE001
        logger.warning("could not record failure notification", exc_info=True)


def _worker_loop() -> None:
    logger.info("translation worker started")
    while not _stop.is_set():
        job_id = None
        try:
            job_id = _claim_next_job()
        except Exception:  # noqa: BLE001
            logger.exception("failed claiming job")
        if job_id is None:
            _wake.wait(2.5)
            _wake.clear()
            continue
        try:
            _run_translation_job(job_id)
            logger.info("job %s finished", job_id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("job %s failed", job_id)
            message = friendly_error(exc)
            _clear_control(job_id)
            with session_scope() as s:
                job = s.get(models.Job, job_id)
                if job is not None:
                    job.status = "failed"
                    job.error = message[:800]
                    job.message = "فشلت الترجمة"
                    job.finished_at = models.utcnow()
                    chapter = s.get(models.Chapter, job.chapter_id)
                    if chapter is not None:
                        chapter.status = "failed"
                        chapter.error = message[:800]
    logger.info("translation worker stopped")


# ---------------------------------------------------------------------------
# Library sync / watcher
# ---------------------------------------------------------------------------

def _pick_feed(candidates: dict[str, list[dict]]) -> list[dict]:
    rank = {"ar": 0, "en": 1}
    picked: list[dict] = []
    for items in candidates.values():
        items = [c for c in items if not c.get("external_url") and int(c.get("pages") or 0) > 0]
        if not items:
            continue
        items.sort(
            key=lambda c: (
                rank.get(c.get("language") or "", 9),
                -int(c.get("pages") or 0),
                -(c.get("publish_at") or datetime.min).timestamp() if c.get("publish_at") else 0,
            )
        )
        picked.append(items[0])
    picked.sort(key=lambda c: (number_value(c.get("number")), c.get("number") or ""), reverse=True)
    return picked


def _add_chapter_row(session, manga_id: str, ch: dict, *, is_new: bool):
    lang = ch.get("language") or "en"
    is_ar = lang == "ar"
    chapter = models.Chapter(
        manga_id=manga_id,
        source_id=ch["source_id"],
        number=ch.get("number") or "0",
        number_key=ch.get("number_key") or "0",
        title=ch.get("title"),
        volume=ch.get("volume"),
        language=lang,
        pages_count=int(ch.get("pages") or 0),
        group_name=ch.get("group_name"),
        publish_at=ch.get("publish_at"),
        is_new=is_new,
        status="ready" if is_ar else "available",
        is_translated=is_ar,
        source_hash=None,
        source_base_url=ch.get("source_base_url"),
    )
    session.add(chapter)
    session.flush()
    return chapter


def _cancel_chapter_jobs(session, chapter_id: int, message: str) -> list[int]:
    running: list[int] = []
    jobs = session.scalars(
        select(models.Job).where(
            models.Job.chapter_id == chapter_id,
            models.Job.status.in_(("queued", "paused", "running")),
        )
    )
    for job in jobs:
        if job.status == "running":
            running.append(job.id)
        else:
            job.status = "cancelled"
            job.message = message
            job.finished_at = models.utcnow()
    return running


def _upgrade_chapter_to_arabic(manga_id: str, ch: dict) -> bool:
    """Replace an English chapter with its Arabic scanlation once one appears."""
    key = ch.get("number_key") or "0"
    old_id = None
    running: list[int] = []
    with session_scope() as s:
        old = s.scalar(
            select(models.Chapter).where(models.Chapter.manga_id == manga_id, models.Chapter.number_key == key)
        )
        if old is None or old.language == "ar":
            return False
        existing = s.scalar(select(models.Chapter).where(models.Chapter.source_id == ch["source_id"]))
        if existing is not None and existing.id != old.id:
            return False
        old_id = old.id
        running = _cancel_chapter_jobs(s, old_id, "استُبدل الفصل بنسخة عربية")
        old.source_id = ch["source_id"]
        old.language = "ar"
        old.status = "ready"
        old.is_translated = True
        old.error = None
        old.title = ch.get("title") or old.title
        old.group_name = ch.get("group_name") or old.group_name
        old.pages_count = int(ch.get("pages") or 0)
        old.source_base_url = ch.get("source_base_url")
        old.source_hash = None
        old.last_page = 0
        if ch.get("publish_at") is not None:
            old.publish_at = ch["publish_at"]
    for job_id in running:
        _set_control(job_id, "cancel")
    # Drop the old English pages (files + DB rows) so the Arabic original is fetched fresh.
    try:
        with session_scope() as s:
            s.execute(delete(models.Page).where(models.Page.chapter_id == old_id))
        shutil.rmtree(CHAPTERS_DIR / str(old_id), ignore_errors=True)
        blobstore.delete_prefix(f"chapters/{old_id}")
    except Exception:  # noqa: BLE001
        logger.warning("could not clean old pages of chapter %s after Arabic upgrade", old_id, exc_info=True)
    return True


def _record_sync_meta(manga_id: str, genuinely_new: int = 0) -> None:
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is not None:
            manga.last_checked_at = models.utcnow()
            manga.last_error = None
            if genuinely_new:
                manga.last_new_chapter_at = models.utcnow()


def sync_manga(manga_id: str, initial: bool = False) -> dict:
    """Fetch the feed of a library manga and add chapters that aren't stored yet."""
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise ValueError("manga not found")
        source = _manga_source(manga)
        manga_title = manga.title_ar or manga.title or ""
        existing_rows = list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == manga_id)))
        existing_keys = {c.number_key for c in existing_rows}
        existing_lang = {c.number_key: c.language for c in existing_rows}
        auto_translate = bool(manga.auto_translate)
        first_sync = len(existing_keys) == 0
        # Chapters published before we started watching are backfill: add them
        # quietly (no "new" badge, no automatic translation). Only chapters
        # released after this moment count as genuinely new arrivals.
        watch_started = manga.watch_started_at or manga.added_at or models.utcnow()

    treat_as_initial = initial or first_sync

    if source == "asq":
        return _sync_asq_manga(manga_id, manga_title, initial=treat_as_initial, existing_keys=existing_keys)

    feed = md.get_feed(manga_id, MANGADEX_LANGS, limit=max(POLL_PAGE_LIMIT, INITIAL_CHAPTER_LIMIT + 5))
    by_key: dict[str, list[dict]] = {}
    for ch in feed:
        key = ch.get("number_key") or "0"
        by_key.setdefault(key, []).append(ch)
    picked = _pick_feed(by_key)

    # Arabic scanlations that appear after the English chapter was imported
    # replace it instead of being ignored as a duplicate chapter number.
    upgraded = 0
    for ch in picked:
        key = ch.get("number_key") or "0"
        if key in existing_keys and ch.get("language") == "ar" and existing_lang.get(key) != "ar":
            try:
                if _upgrade_chapter_to_arabic(manga_id, ch):
                    upgraded += 1
                    existing_lang[key] = "ar"
            except Exception:  # noqa: BLE001
                logger.warning("arabic upgrade failed for %s chapter %s", manga_id, key, exc_info=True)

    new_items = [c for c in picked if c["number_key"] not in existing_keys]
    if treat_as_initial:
        new_items = new_items[:INITIAL_CHAPTER_LIMIT]

    added = 0
    queued = 0
    genuinely_new = 0
    chapter_ids: list[int] = []
    if new_items:
        with session_scope() as s:
            for ch in new_items:
                lang = ch.get("language") or "en"
                is_ar = lang == "ar"
                publish_at = ch.get("publish_at")
                is_new = not treat_as_initial and publish_at is not None and publish_at > watch_started
                chapter = _add_chapter_row(s, manga_id, ch, is_new=is_new)
                chapter_ids.append(chapter.id)
                added += 1
                if is_new:
                    genuinely_new += 1
                if not is_ar and is_new and auto_translate:
                    chapter.status = "queued"
                    s.add(
                        models.Job(
                            chapter_id=chapter.id, status="queued", progress=0, message="في قائمة الانتظار"
                        )
                    )
                    queued += 1
    _record_sync_meta(manga_id, genuinely_new)
    if queued:
        _wake.set()
    if genuinely_new:
        notify(
            "new_chapter",
            f"فصول جديدة في «{manga_title}»",
            f"نزل {genuinely_new} فصلًا جديدًا في «{manga_title}».",
            manga_id=manga_id,
        )
    return {
        "added": added,
        "queued": queued,
        "upgraded": upgraded,
        "chapter_ids": chapter_ids,
        "initial": treat_as_initial,
    }


def _sort_chapter_dicts(items: list[dict]) -> list[dict]:
    """Same ordering as sort_chapters() but for the plain dicts returned by source adapters."""
    return sorted(items, key=lambda c: (number_value(c.get("number")), c.get("number") or ""))


def _sync_asq_manga(manga_id: str, manga_title: str, *, initial: bool, existing_keys: set[str]) -> dict:
    items = _sort_chapter_dicts(asq.get_chapters(manga_id))
    new_items = [c for c in items if (c.get("number_key") or "0") not in existing_keys]
    if initial:
        new_items = new_items[-INITIAL_CHAPTER_LIMIT:]
    added = 0
    genuinely_new = 0
    chapter_ids: list[int] = []
    if new_items:
        with session_scope() as s:
            for ch in new_items:
                is_new = not initial
                chapter = _add_chapter_row(s, manga_id, ch, is_new=is_new)
                chapter_ids.append(chapter.id)
                added += 1
                if is_new:
                    genuinely_new += 1
    _record_sync_meta(manga_id, genuinely_new)
    if genuinely_new:
        notify(
            "new_chapter",
            f"فصول عربية جديدة في «{manga_title}»",
            f"نزل {genuinely_new} فصلًا عربيًا جديدًا في «{manga_title}».",
            manga_id=manga_id,
        )
    return {
        "added": added,
        "queued": 0,
        "upgraded": 0,
        "chapter_ids": chapter_ids,
        "initial": initial,
    }


def _import_more_asq(manga_id: str, count: int) -> dict:
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise ValueError("manga not found")
        existing_keys = set(s.scalars(select(models.Chapter.number_key).where(models.Chapter.manga_id == manga_id)))
    items = _sort_chapter_dicts(asq.get_chapters(manga_id))
    new_items = [c for c in items if (c.get("number_key") or "0") not in existing_keys][:count]
    chapter_ids: list[int] = []
    with session_scope() as s:
        for ch in new_items:
            chapter = _add_chapter_row(s, manga_id, ch, is_new=False)
            chapter_ids.append(chapter.id)
    _record_sync_meta(manga_id)
    return {"added": len(chapter_ids), "chapter_ids": chapter_ids, "offset": 0}


def _add_asq_to_library(manga_id: str, auto_translate: bool | None = None) -> dict:
    slug = asq.slug_of(manga_id)
    canonical = asq.PREFIX + slug
    info = asq.get_manga(canonical)
    if auto_translate is None:
        auto_translate = default_auto_translate()
    with session_scope() as s:
        manga = s.get(models.Manga, canonical)
        if manga is None:
            manga = models.Manga(
                id=canonical,
                title=info["title"],
                title_ar=info.get("title_ar"),
                description=info.get("description"),
                cover_remote=info.get("cover_remote"),
                year=info.get("year"),
                status=info.get("status"),
                tags=json.dumps(info.get("tags") or [], ensure_ascii=False),
                original_language=info.get("original_language") or "ja",
                source="asq",
                auto_translate=auto_translate,
            )
            s.add(manga)
        else:
            manga.source = "asq"
            manga.auto_translate = auto_translate
            manga.title = info.get("title") or manga.title
            manga.title_ar = info.get("title_ar") or manga.title_ar
            if info.get("cover_remote"):
                manga.cover_remote = info["cover_remote"]

    cover_file = None
    if info.get("cover_remote"):
        dest = COVERS_DIR / cover_cache_name(canonical)
        if asq.fetch_cover(info["cover_remote"], dest) and dest.exists() and dest.stat().st_size > 500:
            cover_file = dest.name
            blobstore.sync_file(dest)
    with session_scope() as s:
        manga = s.get(models.Manga, canonical)
        if manga is not None and cover_file:
            manga.cover_file = cover_file
    try:
        result = sync_manga(canonical, initial=True)
        result["slug"] = slug
    except Exception as exc:  # noqa: BLE001
        logger.warning("initial asq sync failed for %s: %s", canonical, exc)
        with session_scope() as s:
            manga = s.get(models.Manga, canonical)
            if manga is not None:
                manga.last_error = str(exc)[:500]
                manga.last_checked_at = models.utcnow()
        result = {"added": 0, "queued": 0, "upgraded": 0, "chapter_ids": [], "initial": True, "error": str(exc)}
    return result


def add_to_library(manga_id: str, auto_translate: bool | None = None) -> dict:
    """Add a manga (MangaDex or the Arabic 3asq source) to the library, fetch its cover and import its chapters."""
    if _is_asq_manga_id(manga_id):
        return _add_asq_to_library(manga_id, auto_translate)
    info = md.get_manga(manga_id)
    if auto_translate is None:
        auto_translate = default_auto_translate()
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            manga = models.Manga(
                id=manga_id,
                title=info["title"],
                title_ar=info.get("title_ar"),
                description=info.get("description"),
                cover_remote=info.get("cover_remote"),
                year=info.get("year"),
                status=info.get("status"),
                tags=json.dumps(info.get("tags") or [], ensure_ascii=False),
                original_language=info.get("original_language"),
                source="mangadex",
                auto_translate=auto_translate,
            )
            s.add(manga)
        else:
            manga.auto_translate = auto_translate

    cover_file = None
    if info.get("cover_remote"):
        dest = COVERS_DIR / cover_cache_name(manga_id)
        try:
            md.fetch_cover(manga_id, info["cover_remote"], dest)
            if dest.exists() and dest.stat().st_size > 500:
                cover_file = dest.name
                blobstore.sync_file(dest)
        except Exception as exc:  # noqa: BLE001
            logger.warning("cover failed: %s", exc)
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is not None and cover_file:
            manga.cover_file = cover_file

    try:
        result = sync_manga(manga_id, initial=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("initial sync failed for %s: %s", manga_id, exc)
        with session_scope() as s:
            manga = s.get(models.Manga, manga_id)
            if manga is not None:
                manga.last_error = str(exc)[:500]
                manga.last_checked_at = models.utcnow()
        result = {"added": 0, "queued": 0, "upgraded": 0, "chapter_ids": [], "initial": True, "error": str(exc)}
    return result


def sync_all() -> dict:
    """Check every library manga once (used by the watcher and the external cron endpoint)."""
    with session_scope() as s:
        records = [(m.id, m.title_ar or m.title or "") for m in s.scalars(select(models.Manga))]
    added = 0
    upgraded = 0
    queued = 0
    failed = 0
    checked = 0
    errors: list[dict] = []
    for mid, title in records:
        if _stop.is_set():
            break
        checked += 1
        try:
            res = sync_manga(mid)
            added += int(res.get("added") or 0)
            upgraded += int(res.get("upgraded") or 0)
            queued += int(res.get("queued") or 0)
            if res.get("added"):
                logger.info("sync_all: %s -> +%d chapters (%d queued)", mid, res["added"], res.get("queued", 0))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            message = friendly_error(exc)
            logger.warning("sync_all: sync failed for %s: %s", mid, exc)
            errors.append({"manga_id": mid, "title": title, "error": message[:300]})
            try:
                with session_scope() as s:
                    manga = s.get(models.Manga, mid)
                    if manga is not None:
                        manga.last_checked_at = models.utcnow()
                        manga.last_error = str(exc)[:500]
            except Exception:  # noqa: BLE001
                pass
    return {
        "checked": checked,
        "added": added,
        "upgraded": upgraded,
        "queued": queued,
        "failed": failed,
        "errors": errors[:10],
    }


def cron_poll() -> dict:
    """External scheduler entry point: sync, then nudge the worker to process queued jobs."""
    result = sync_all()
    _wake.set()
    return result


def _watcher_loop() -> None:
    logger.info("watcher started")
    while not _stop.is_set():
        try:
            minutes = float(get_setting("poll_minutes", str(POLL_INTERVAL_MINUTES)) or POLL_INTERVAL_MINUTES)
        except ValueError:
            minutes = float(POLL_INTERVAL_MINUTES)
        interval = max(120.0, minutes * 60.0)
        if _stop.wait(interval):
            break
        logger.info("watcher: checking library")
        try:
            sync_all()
        except Exception:  # noqa: BLE001
            logger.exception("watcher: sync failed")
    logger.info("watcher stopped")


def import_more_chapters(manga_id: str, count: int = 50) -> dict:
    """Fetch chapters beyond the recent window (quiet backfill, no auto-translation)."""
    count = max(1, min(int(count), 200))
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise ValueError("manga not found")
        if _manga_source(manga) == "asq":
            return _import_more_asq(manga_id, count)
        existing_keys = set(
            s.scalars(select(models.Chapter.number_key).where(models.Chapter.manga_id == manga_id))
        )

    added = 0
    chapter_ids: list[int] = []
    offset = POLL_PAGE_LIMIT
    pages_scanned = 0
    while added < count and offset < 3000 and pages_scanned < 8:
        feed = md.get_feed(manga_id, MANGADEX_LANGS, limit=100, offset=offset)
        pages_scanned += 1
        if not feed:
            break
        by_key: dict[str, list[dict]] = {}
        for ch in feed:
            key = ch.get("number_key") or "0"
            by_key.setdefault(key, []).append(ch)
        picked = _pick_feed(by_key)
        new_items = [c for c in picked if c["number_key"] not in existing_keys]
        if new_items:
            with session_scope() as s:
                for ch in new_items:
                    if added >= count:
                        break
                    lang = ch.get("language") or "en"
                    is_ar = lang == "ar"
                    chapter = models.Chapter(
                        manga_id=manga_id,
                        source_id=ch["source_id"],
                        number=ch.get("number") or "0",
                        number_key=ch.get("number_key") or "0",
                        title=ch.get("title"),
                        volume=ch.get("volume"),
                        language=lang,
                        pages_count=int(ch.get("pages") or 0),
                        group_name=ch.get("group_name"),
                        publish_at=ch.get("publish_at"),
                        is_new=False,
                        status="ready" if is_ar else "available",
                        is_translated=is_ar,
                    )
                    s.add(chapter)
                    s.flush()
                    chapter_ids.append(chapter.id)
                    existing_keys.add(chapter.number_key)
                    added += 1
        offset += 100
        if len(feed) < 100:
            break
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is not None:
            manga.last_checked_at = models.utcnow()
            manga.last_error = None
    return {"added": added, "chapter_ids": chapter_ids, "offset": offset}


# ---------------------------------------------------------------------------
# Offline downloads & storage management
# ---------------------------------------------------------------------------

def _dir_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def chapter_has_offline(chapter_id: int) -> bool:
    """True when every original page file of the chapter is cached on disk."""
    with session_scope() as s:
        pages = list(s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id)))
    if not pages:
        return False
    cdir = CHAPTERS_DIR / str(chapter_id)
    return all((cdir / p.filename).exists() and (cdir / p.filename).stat().st_size > 200 for p in pages)


def download_chapter_offline(chapter_id: int) -> dict:
    """Cache every original page (and keep existing Arabic pages) for offline reading."""
    pages = ensure_original_pages(chapter_id)
    return {"pages": len(pages), "offline": chapter_has_offline(chapter_id)}


def storage_info() -> dict:
    from .config import DB_PATH, DATA_DIR

    db_size = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(DB_PATH) + suffix)
        if p.exists():
            db_size += p.stat().st_size
    return {
        "data_bytes": _dir_size(DATA_DIR),
        "chapters_bytes": _dir_size(CHAPTERS_DIR),
        "originals_bytes": sum(_dir_size(CHAPTERS_DIR / d.name / "orig") for d in CHAPTERS_DIR.iterdir() if d.is_dir()) if CHAPTERS_DIR.exists() else 0,
        "covers_bytes": _dir_size(COVERS_DIR),
        "db_bytes": db_size,
        "data_dir": str(DATA_DIR),
    }


def cleanup_originals(keep_recent: int = 5) -> dict:
    """Delete cached original pages of already-translated chapters (except recent ones).

    Arabic pages stay intact; originals are simply re-downloaded on demand when
    the reader switches to «الأصل» or when a page is re-edited.
    """
    keep_recent = max(0, int(keep_recent))
    with session_scope() as s:
        chapters = list(
            s.scalars(
                select(models.Chapter).where(
                    models.Chapter.is_translated == True,  # noqa: E712
                    models.Chapter.language != "ar",
                )
            )
        )
        chapters.sort(
            key=lambda c: (
                c.last_read_at or datetime.min,
                c.last_page or 0,
                c.id,
            ),
            reverse=True,
        )
        keep_ids = {c.id for c in chapters[:keep_recent]}
        cleanup_ids = [c.id for c in chapters if c.id not in keep_ids]
    freed = 0
    removed = 0
    for cid in cleanup_ids:
        orig_dir = CHAPTERS_DIR / str(cid) / "orig"
        if not orig_dir.exists():
            continue
        size = _dir_size(orig_dir)
        import shutil

        shutil.rmtree(orig_dir, ignore_errors=True)
        blobstore.delete_prefix(f"chapters/{cid}/orig")
        freed += size
        removed += 1
    return {"chapters_cleaned": removed, "freed_bytes": freed}


def page_errors(chapter_id: int) -> list[dict]:
    with session_scope() as s:
        rows = list(
            s.scalars(
                select(models.Page)
                .where(models.Page.chapter_id == chapter_id, models.Page.error.is_not(None))
                .order_by(models.Page.index)
            )
        )
        return [{"index": r.index, "error": r.error} for r in rows]


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

def _recover_stuck_jobs() -> None:
    """Jobs left in 'running' by a previous shutdown/restart go back to the queue."""
    with session_scope() as s:
        jobs = list(s.scalars(select(models.Job).where(models.Job.status == "running")))
        for job in jobs:
            job.status = "queued"
            job.started_at = None
            job.message = "استئناف بعد إعادة التشغيل"
            chapter = s.get(models.Chapter, job.chapter_id)
            if chapter is not None and chapter.status == "translating":
                chapter.status = "queued"
        if jobs:
            logger.info("requeued %s interrupted job(s)", len(jobs))


def start_background() -> None:
    import os

    if os.getenv("HIBR_DISABLE_WORKER", "0") == "1":
        logger.info("background workers disabled via HIBR_DISABLE_WORKER")
        return
    with _threads_lock:
        if _threads.get("worker") and _threads["worker"].is_alive():
            return
        _stop.clear()
        try:
            _recover_stuck_jobs()
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not recover interrupted jobs: %s", exc)
        worker = threading.Thread(target=_worker_loop, name="hibr-worker", daemon=True)
        watcher = threading.Thread(target=_watcher_loop, name="hibr-watcher", daemon=True)
        _threads["worker"] = worker
        _threads["watcher"] = watcher
        worker.start()
        watcher.start()


def stop_background() -> None:
    _stop.set()
    _wake.set()
    with _threads_lock:
        for t in _threads.values():
            t.join(timeout=3)
        _threads.clear()
