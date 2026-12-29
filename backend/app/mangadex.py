from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Iterable

import httpx

from .config import MANGADEX_API, MANGADEX_UPLOADS, REQUEST_TIMEOUT, USER_AGENT

logger = logging.getLogger("hibr.mangadex")


class MangaDexError(RuntimeError):
    pass


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:
        return None


def _pick_lang_text(mapping: dict[str, str] | None, preferred: Iterable[str] = ("ar", "en")) -> str:
    if not mapping:
        return ""
    for lang in preferred:
        val = mapping.get(lang)
        if val:
            return str(val).strip()
    for val in mapping.values():
        if val:
            return str(val).strip()
    return ""


def _headers() -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "Accept": "application/json,text/plain,*/*",
    }


def api_get(path: str, params: list[tuple[str, Any]] | dict[str, Any] | None = None) -> dict:
    url = path if path.startswith("http") else f"{MANGADEX_API}{path}"
    last_error: Exception | None = None
    for attempt in range(4):
        try:
            with httpx.Client(timeout=REQUEST_TIMEOUT, headers=_headers(), follow_redirects=False) as client:
                resp = client.get(url, params=params)
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "2") or 2)
                time.sleep(min(retry_after, 10))
                continue
            if resp.status_code in (301, 302, 303, 307, 308):
                raise MangaDexError(
                    "MangaDex طلب تحققًا من المتصفح (challenge). حاول مرة أخرى بعد قليل."
                )
            if resp.status_code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise MangaDexError(f"MangaDex رد بخطأ HTTP {resp.status_code}")
            content_type = resp.headers.get("content-type", "")
            if "json" not in content_type:
                raise MangaDexError("رد غير متوقع من MangaDex (تحقق من الاتصال).")
            data = resp.json()
            if isinstance(data, dict) and data.get("result") == "error":
                raise MangaDexError(str(data.get("errors") or "MangaDex error"))
            return data
        except MangaDexError:
            raise
        except Exception as exc:  # network errors
            last_error = exc
            time.sleep(1.2 * (attempt + 1))
    raise MangaDexError(f"تعذر الاتصال بـ MangaDex: {last_error}")


def http_download(url: str, dest_path, timeout: float = 60.0) -> None:
    """Download a file safely to dest_path (atomic replace)."""
    from pathlib import Path

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with httpx.Client(timeout=timeout, headers=_headers(), follow_redirects=True) as client:
        with client.stream("GET", url) as resp:
            if resp.status_code != 200:
                raise MangaDexError(f"فشل تحميل الصورة (HTTP {resp.status_code})")
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 64):
                    if chunk:
                        fh.write(chunk)
    tmp.replace(dest)


def normalize_manga(data: dict) -> dict:
    attrs = data.get("attributes", {})
    rels = data.get("relationships", []) or []
    cover_file = None
    for rel in rels:
        if rel.get("type") == "cover_art":
            cover_file = (rel.get("attributes") or {}).get("fileName")
            break
    manga_id = data["id"]
    cover_remote = (
        f"{MANGADEX_UPLOADS}/covers/{manga_id}/{cover_file}.512.jpg" if cover_file else None
    )
    title_map = attrs.get("title") or {}
    alt_titles = attrs.get("altTitles") or []
    title_ar = title_map.get("ar")
    if not title_ar:
        for alt in alt_titles:
            if isinstance(alt, dict) and alt.get("ar"):
                title_ar = alt["ar"]
                break
    title = _pick_lang_text(title_map, ("ar", "en", "ja-ro", "ja"))
    if not title:
        title = _pick_lang_text({"x": next((a for a in alt_titles if a), "")}, ("x",)) or "بدون عنوان"
    description = _pick_lang_text(attrs.get("description"), ("ar", "en"))
    tags: list[str] = []
    for tag in attrs.get("tags") or []:
        tattrs = tag.get("attributes") or {}
        name = _pick_lang_text(tattrs.get("name"), ("ar", "en"))
        if name:
            tags.append(name)
    return {
        "id": manga_id,
        "title": title,
        "title_ar": title_ar,
        "description": description,
        "cover_remote": cover_remote,
        "year": attrs.get("year"),
        "status": attrs.get("status"),
        "tags": tags[:12],
        "original_language": attrs.get("originalLanguage"),
        "available_languages": attrs.get("availableTranslatedLanguages") or [],
        "content_rating": attrs.get("contentRating"),
    }


def normalize_chapter(data: dict) -> dict:
    attrs = data.get("attributes") or {}
    rels = data.get("relationships") or []
    group_name = None
    for rel in rels:
        if rel.get("type") == "scanlation_group":
            gattrs = rel.get("attributes") or {}
            group_name = gattrs.get("name")
            break
    number_raw = attrs.get("chapter")
    number = str(number_raw).strip() if number_raw not in (None, "") else "0"
    volume_raw = attrs.get("volume")
    volume = str(volume_raw).strip() if volume_raw not in (None, "") else None
    title = attrs.get("title")
    if title:
        title = str(title).strip()
    return {
        "source_id": data["id"],
        "number": number,
        "number_key": number.lower(),
        "title": title,
        "volume": volume,
        "language": attrs.get("translatedLanguage") or "en",
        "pages": int(attrs.get("pages") or 0),
        "publish_at": parse_dt(attrs.get("publishAt")),
        "group_name": group_name,
        "external_url": attrs.get("externalUrl"),
    }


def search_manga(query: str | None = None, limit: int = 18) -> list[dict]:
    params: list[tuple[str, Any]] = [
        ("limit", str(min(max(limit, 1), 25))),
        ("includes[]", "cover_art"),
        ("contentRating[]", "safe"),
        ("contentRating[]", "suggestive"),
        ("hasAvailableChapters", "true"),
    ]
    if query and query.strip():
        params.append(("title", query.strip()))
        params.append(("order[relevance]", "desc"))
    else:
        params.append(("order[followedCount]", "desc"))
    data = api_get("/manga", params)
    results = []
    for item in data.get("data", []):
        normalized = normalize_manga(item)
        results.append(normalized)
    return results


def get_manga(manga_id: str) -> dict:
    data = api_get(f"/manga/{manga_id}", [("includes[]", "cover_art")])
    return normalize_manga(data["data"])


def get_feed(manga_id: str, languages: list[str], limit: int = 100, offset: int = 0) -> list[dict]:
    params: list[tuple[str, Any]] = [
        ("limit", str(min(max(limit, 1), 100))),
        ("offset", str(max(0, offset))),
        ("includes[]", "scanlation_group"),
        ("order[volume]", "desc"),
        ("order[chapter]", "desc"),
    ]
    for lang in languages:
        params.append(("translatedLanguage[]", lang))
    data = api_get(f"/manga/{manga_id}/feed", params)
    chapters = [normalize_chapter(item) for item in data.get("data", [])]
    return chapters


def get_at_home(chapter_source_id: str) -> dict:
    data = api_get(f"/at-home/server/{chapter_source_id}")
    chapter = data.get("chapter") or {}
    return {
        "base_url": data.get("baseUrl"),
        "hash": chapter.get("hash"),
        "data": chapter.get("data") or [],
        "data_saver": chapter.get("dataSaver") or [],
    }


def page_url(base_url: str, chapter_hash: str, filename: str, saver: bool = False) -> str:
    kind = "data-saver" if saver else "data"
    return f"{base_url}/{kind}/{chapter_hash}/{filename}"


def fetch_cover(manga_id: str, remote_url: str | None, dest_path) -> bool:
    if not remote_url:
        return False
    try:
        http_download(remote_url, dest_path, timeout=40)
        return True
    except Exception as exc:
        logger.warning("Cover download failed for %s: %s", manga_id, exc)
        return False
