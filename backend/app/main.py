"""FastAPI application for Hibr — light Arabic-only manga library."""
from __future__ import annotations

import contextvars
import gzip
import hashlib
import hmac
import html as _html
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import Float, Integer, case, cast, func, literal, or_, select, union_all, update
from sqlalchemy.exc import IntegrityError

from . import asq, auth, blobstore, icons, mailer, models, pipeline, push, response_cache
from .config import BASE_DIR, COVERS_DIR, DATA_DIR, DB_PATH, DEFAULT_FONT_KEY, available_fonts, ensure_dirs
from .database import IS_SQLITE, Base, engine, read_session_scope, run_migrations, session_scope

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("hibr")

FRONTEND_DIR = BASE_DIR / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    Base.metadata.create_all(engine)
    run_migrations()
    with session_scope() as _s:
        auth.apply_owner_reset(_s)  # no-op unless owner reset vars are set
    try:
        push.ensure_vapid_keys()  # generate once, stored in settings; lazy too
    except Exception:  # noqa: BLE001 - push must never block startup
        logger.warning("VAPID key setup failed at startup", exc_info=True)
    pipeline.start_background()
    # Prewarm the public home payload in the background (delayed, single
    # thread) so the first reader after a deploy does not pay the rebuild.
    response_cache.schedule_refresh(
        "home:public", _home_public_payload, delay=3.0)
    for _period in ("weekly", "daily", "all"):
        response_cache.schedule_refresh(
            f"rankings:{_period}:50",
            lambda period=_period: _rankings_payload(period, 50, set()),
            delay=5.0)
    if IS_SQLITE and os.getenv("RENDER"):
        logger.warning(
            "DATABASE IS EPHEMERAL SQLITE on Render: accounts, library and "
            "progress will be LOST on every deploy/restart. Set DATABASE_URL "
            "(or HIBR_DATABASE_URL) to a PostgreSQL connection string "
            "(Render Postgres / Neon) to make accounts permanent.")
    logger.info("Hibr backend ready (db: %s)", "sqlite" if IS_SQLITE else "postgres")
    try:
        yield
    finally:
        pipeline.stop_background()


app = FastAPI(title="Hibr", description="مكتبة مانغا عربية خفيفة", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=512, compresslevel=6)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Optional access PIN (HIBR_ACCESS_PIN) — protects the remote server / library
# ---------------------------------------------------------------------------

_PIN_EXEMPT = {"/api/health", "/api/ping", "/api/cron/poll", "/api/auth/register", "/api/auth/login",
               "/api/auth/verify-email", "/api/auth/resend-code",
               "/api/auth/forgot-password", "/api/auth/reset-password",
               "/api/push/vapid-public-key"}


@app.middleware("http")
async def _server_timing(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        total_ms = (time.perf_counter() - started) * 1000
        parts = [f"total;dur={total_ms:.1f}"]
        cache_status = getattr(request.state, "cache_status", None)
        if cache_status:
            parts.append(f'cache;desc="{cache_status}"')
            response.headers["X-Hibr-Cache"] = cache_status
        for name, dur_ms in (getattr(request.state, "timings", None) or {}).items():
            parts.append(f"{name};dur={dur_ms:.1f}")
        response.headers["Server-Timing"] = ", ".join(parts)
    return response


@app.middleware("http")
async def _auth_no_store(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/auth/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.middleware("http")
async def _pin_guard(request: Request, call_next):
    pin = os.getenv("HIBR_ACCESS_PIN", "").strip()
    path = request.url.path
    if (
        not pin
        or request.method == "OPTIONS"
        or not path.startswith("/api/")
        or path.rstrip("/") in _PIN_EXEMPT
    ):
        return await call_next(request)
    supplied = request.headers.get("x-hibr-pin") or request.query_params.get("pin") or ""
    if supplied and hmac.compare_digest(supplied.strip(), pin):
        return await call_next(request)
    # A signed-in account also satisfies the PIN guard.
    bearer = request.headers.get("authorization", "")
    if bearer.lower().startswith("bearer "):
        with session_scope() as _s:
            if auth.user_for_token(_s, bearer[7:]) is not None:
                return await call_next(request)
    return JSONResponse(
        status_code=401,
        content={"detail": "أدخل رمز الدخول للمتابعة", "pin_required": True},
        headers={"Access-Control-Allow-Origin": "*"},
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ASQ_ID_RE = re.compile(r"^asq:[^\s/?#&]{1,200}$")


def _is_valid_manga_id(value: str) -> bool:
    return bool(_ASQ_ID_RE.match(value or ""))


def _parse_library_input(raw: str) -> str | None:
    """Turn an Arabic-source URL, id or slug into the canonical storage id."""
    text = str(raw or "").strip()
    if not text or "mangadex" in text.lower():
        return None
    try:
        return asq.PREFIX + asq.slug_of(text)
    except asq.AsqError:
        return None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def _bearer_token(request: Request | None) -> str | None:
    if request is None:
        return None
    header = request.headers.get("authorization", "")
    return header[7:].strip() if header.lower().startswith("bearer ") else None


def _current_user(session, request: Request | None) -> models.User | None:
    return auth.user_for_token(session, _bearer_token(request))


def _require_user(session, request: Request | None) -> models.User:
    user = _current_user(session, request)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail="سجّل الدخول أولًا لحفظ مكتبتك وتقدم القراءة",
        )
    return user


def _require_admin(session, request: Request | None) -> models.User:
    user = _require_user(session, request)
    if not auth.is_admin(session, user):
        raise HTTPException(status_code=403, detail="هذا الإجراء لمدير الموقع فقط")
    return user


def _etag_matches(request: Request | None, etag: str) -> bool:
    """True when If-None-Match already holds ``etag`` (weak comparison)."""
    if request is None:
        return False
    header = request.headers.get("if-none-match") or ""
    for candidate in header.split(","):
        candidate = candidate.strip()
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate == "*" or candidate == etag:
            return True
    return False


def _cached_file_response(request: Request | None, path: Path, media_type: str,
                          cache_control: str):
    """FileResponse with a cheap ETag (mtime+size) and 304 handling, so
    covers/pages/avatars revalidate without re-downloading the image."""
    try:
        stat = path.stat()
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    except OSError:
        etag = None
    headers = {"Cache-Control": cache_control}
    if etag:
        headers["ETag"] = etag
        if _etag_matches(request, etag):
            return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type=media_type, headers=headers)


def _cached_bytes_response(request: Request | None, content: bytes,
                           media_type: str, cache_control: str):
    """Same ETag/304 treatment for in-memory bytes (generated icons)."""
    etag = f'"{hashlib.sha256(content).hexdigest()[:32]}"'
    headers = {"Cache-Control": cache_control, "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=content, media_type=media_type, headers=headers)


def _user_entry(session, user_id: int, manga_id: str) -> models.UserManga | None:
    return session.scalar(
        select(models.UserManga).where(
            models.UserManga.user_id == user_id, models.UserManga.manga_id == manga_id
        )
    )


def _ensure_user_entry(session, user_id: int, manga_id: str, status: str = "reading") -> models.UserManga:
    entry = _user_entry(session, user_id, manga_id)
    if entry is None:
        entry = models.UserManga(user_id=user_id, manga_id=manga_id, status=status)
        session.add(entry)
        session.flush()
    return entry


def _progress_map(session, user_id: int | None, chapter_ids: list[int]) -> dict[int, models.UserProgress]:
    if not user_id or not chapter_ids:
        return {}
    rows = session.scalars(
        select(models.UserProgress).where(
            models.UserProgress.user_id == user_id,
            models.UserProgress.chapter_id.in_(chapter_ids),
        )
    )
    return {r.chapter_id: r for r in rows}


def _avatar_url(user: models.User) -> str | None:
    return f"/api/users/{user.id}/avatar?v={user.avatar_file}" if user.avatar_file else None


def _serialize_user(session, user: models.User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "email_verified": bool(user.email_verified),
        "avatar_url": _avatar_url(user),
        "notify_email": bool(user.notify_email),
        "is_admin": auth.is_admin(session, user),
        "is_banned": bool(user.is_banned),
        "created_at": _iso(user.created_at),
    }


def _parse_tags(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return [str(x) for x in val] if isinstance(val, list) else []
    except Exception:  # noqa: BLE001
        return []


def _serialize_job(job: models.Job | None) -> dict | None:
    if job is None:
        return None
    return {
        "id": job.id,
        "status": job.status,
        "progress": job.progress,
        "message": job.message,
        "error": job.error,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "finished_at": _iso(job.finished_at),
    }


def _latest_job_map(session, chapter_ids: list[int]) -> dict[int, models.Job]:
    if not chapter_ids:
        return {}
    jobs = list(
        session.scalars(
            select(models.Job).where(models.Job.chapter_id.in_(chapter_ids)).order_by(models.Job.id)
        )
    )
    latest: dict[int, models.Job] = {}
    for job in jobs:
        latest[job.chapter_id] = job
    return latest


def _serialize_chapter(
    ch: models.Chapter,
    job: models.Job | None = None,
    downloaded: bool | None = None,
    progress: models.UserProgress | None = None,
    has_user: bool = False,
) -> dict:
    data = {
        "id": ch.id,
        "manga_id": ch.manga_id,
        "number": ch.number,
        "title": ch.title,
        "volume": ch.volume,
        "language": ch.language,
        "status": ch.status,
        "is_translated": ch.is_translated,
        "pages_count": ch.pages_count,
        "is_new": ch.is_new,
        # With an account, progress is per-user; guests see a clean slate.
        "read": bool(progress.read) if progress else (False if has_user else ch.read),
        "last_page": int(progress.last_page) if progress else (0 if has_user else ch.last_page),
        "last_read_at": _iso(progress.last_read_at) if progress else (None if has_user else _iso(ch.last_read_at)),
        "error": ch.error,
        "publish_at": _iso(ch.publish_at),
        "group_name": ch.group_name,
        "created_at": _iso(ch.created_at),
    }
    if job is not None:
        data["job"] = _serialize_job(job)
    if downloaded is not None:
        data["downloaded"] = downloaded
    return data


def _serialize_manga_brief(manga: models.Manga) -> dict:
    return {
        "id": manga.id,
        "title": manga.title,
        "title_ar": manga.title_ar,
        "source": pipeline._manga_source(manga),
        "cover_url": f"/api/covers/{manga.id}"
        if (manga.cover_file or manga.cover_remote) else None,
        "catalog_only": bool(getattr(manga, "catalog_only", False)),
        "latest_chapter_number": getattr(manga, "latest_chapter_number", None),
        "year": manga.year,
        "status": manga.status,
        "author": getattr(manga, "author", None),
        "artist": getattr(manga, "artist", None),
        "tags": _parse_tags(manga.tags),
        "auto_translate": manga.auto_translate,
        "last_error": manga.last_error,
        "last_checked_at": _iso(manga.last_checked_at),
        "added_at": _iso(manga.added_at),
    }


# ---------------------------------------------------------------------------
# Views + ratings (aggregate counters; no per-user view tracking)
# ---------------------------------------------------------------------------

def _today_utc() -> date:
    return datetime.now(timezone.utc).date()


def _record_view(manga_id: str) -> int | None:
    """Increment today's counter; return live total (detail payload is cached)."""
    day = _today_utc()
    try:
        with session_scope() as s:
            updated = s.execute(
                update(models.MangaView)
                .where(models.MangaView.manga_id == manga_id,
                       models.MangaView.day == day)
                .values(count=models.MangaView.count + 1)
            ).rowcount
            if not updated:
                s.add(models.MangaView(manga_id=manga_id, day=day, count=1))
                s.flush()
            return int(s.scalar(select(func.sum(models.MangaView.count)).where(
                models.MangaView.manga_id == manga_id)) or 0)
    except IntegrityError:
        # Concurrent first view of the day won the insert; count ours too.
        try:
            with session_scope() as s:
                s.execute(
                    update(models.MangaView)
                    .where(models.MangaView.manga_id == manga_id,
                           models.MangaView.day == day)
                    .values(count=models.MangaView.count + 1)
                )
        except Exception:  # noqa: BLE001
            logger.warning("view count retry failed for %s", manga_id, exc_info=True)
    except Exception:  # noqa: BLE001
        logger.warning("view count failed for %s", manga_id, exc_info=True)
    return None


def _rating_map(session, manga_ids) -> dict[str, tuple[float | None, int]]:
    """{manga_id: (average|None, count)} for the given ids (one query)."""
    ids = [i for i in dict.fromkeys(manga_ids or []) if i]
    if not ids:
        return {}
    rows = session.execute(
        select(models.Rating.manga_id, func.avg(models.Rating.score),
               func.count(models.Rating.id))
        .where(models.Rating.manga_id.in_(ids))
        .group_by(models.Rating.manga_id)
    )
    return {mid: (round(float(avg), 2) if avg is not None else None, int(n))
            for mid, avg, n in rows}


def _views_map(session, manga_ids, since_day: date | None = None) -> dict[str, int]:
    ids = [i for i in dict.fromkeys(manga_ids or []) if i]
    if not ids:
        return {}
    query = (
        select(models.MangaView.manga_id, func.sum(models.MangaView.count))
        .where(models.MangaView.manga_id.in_(ids))
        .group_by(models.MangaView.manga_id)
    )
    if since_day is not None:
        query = query.where(models.MangaView.day >= since_day)
    return {mid: int(total or 0) for mid, total in session.execute(query)}


def _rating_summary(session, manga_id: str, user_id: int | None = None) -> dict:
    average, count = _rating_map(session, [manga_id]).get(manga_id, (None, 0))
    my_rating = None
    if user_id:
        my_rating = session.scalar(
            select(models.Rating.score).where(
                models.Rating.user_id == user_id,
                models.Rating.manga_id == manga_id,
            )
        )
    return {"average": average, "count": count,
            "my_rating": int(my_rating) if my_rating is not None else None}


def _card_stats_map(session, manga_ids) -> dict[str, dict]:
    """{manga_id: {rating_average, rating_count, views}} in ONE query.

    Ratings and views used to be two sequential Neon round-trips on every
    home/discover/rankings build; a UNION ALL halves that.
    """
    ids = [i for i in dict.fromkeys(manga_ids or []) if i]
    if not ids:
        return {}
    ratings_q = (
        select(models.Rating.manga_id.label("manga_id"),
               func.avg(models.Rating.score).label("average"),
               func.count(models.Rating.id).label("rating_count"),
               cast(literal(None), Integer).label("views"))
        .where(models.Rating.manga_id.in_(ids))
        .group_by(models.Rating.manga_id)
    )
    views_q = (
        select(models.MangaView.manga_id.label("manga_id"),
               cast(literal(None), Float).label("average"),
               cast(literal(None), Integer).label("rating_count"),
               func.sum(models.MangaView.count).label("views"))
        .where(models.MangaView.manga_id.in_(ids))
        .group_by(models.MangaView.manga_id)
    )
    stats: dict[str, dict] = {}
    for mid, average, rating_count, views in session.execute(
            union_all(ratings_q, views_q)):
        row = stats.setdefault(mid, {"rating_average": None,
                                     "rating_count": 0, "views": 0})
        if average is not None:
            row["rating_average"] = round(float(average), 2)
            row["rating_count"] = int(rating_count or 0)
        if views is not None:
            row["views"] = int(views or 0)
    return stats


def _attach_card_stats(session, items: list[dict],
                       stats: dict[str, dict] | None = None) -> list[dict]:
    """Add rating_average / rating_count / views to card dicts in place."""
    if stats is None:
        ids = [i.get("id") for i in items if isinstance(i, dict) and i.get("id")]
        stats = _card_stats_map(session, ids)
    for item in items:
        row = stats.get(item.get("id")) or {}
        item["rating_average"] = row.get("rating_average")
        item["rating_count"] = row.get("rating_count", 0)
        item.setdefault("views", row.get("views", 0))
    return items


def _chapter_count_map(session, manga_ids) -> dict[str, int]:
    ids = [i for i in dict.fromkeys(manga_ids or []) if i]
    if not ids:
        return {}
    rows = session.execute(
        select(models.Chapter.manga_id, func.count(models.Chapter.id))
        .where(models.Chapter.manga_id.in_(ids))
        .group_by(models.Chapter.manga_id)
    )
    return {mid: int(n) for mid, n in rows}


def _known_manga(session) -> list[models.Manga]:
    """Every manga row we know about (library + catalog pool), asq only."""
    return list(session.scalars(
        select(models.Manga).where(
            or_(models.Manga.source == "asq",
                models.Manga.id.like("asq:%")))))


def _catalog_counts(session) -> dict:
    total, catalog = session.execute(
        select(func.count(models.Manga.id),
               func.coalesce(func.sum(case(
                   (models.Manga.catalog_only == True, 1), else_=0)), 0))  # noqa: E712
        .select_from(models.Manga)).one()
    total, catalog = int(total or 0), int(catalog or 0)
    return {"catalog_total": total, "catalog_only_total": catalog,
            "library_manga_total": total - catalog}


def _should_ingest(metas) -> bool:
    """Only freshly fetched listings need catalog ingest in-request.

    Cached/refreshing listings were (or will be, on the refresh thread)
    ingested when fetched; re-ingesting them on every home/discover hit
    was dozens of Neon round-trips competing with the reader.
    """
    return not any(m.get("cached") or m.get("refreshing") for m in metas or [])


def _card_from_manga(manga: models.Manga, library_ids: set,
                     chapters_count: int | None = None) -> dict:
    card = _serialize_manga_brief(manga)
    card["in_library"] = manga.id in library_ids
    card["known"] = True
    if chapters_count is not None:
        card["chapters_count"] = chapters_count
    return card


def _cache_flags() -> dict:
    """Aggregate cached/stale info from source fetches in this request.

    The frontend shows a banner when ``stale`` is true (source unreachable,
    last saved copy served). Call after the source fetches of a handler.
    """
    metas = asq.drain_fetch_metas()
    stale = any(m.get("stale") for m in metas)
    refreshing = any(m.get("refreshing") for m in metas)
    return {
        "cached": any(m.get("cached") for m in metas),
        "stale": stale,
        "refreshing": refreshing,
        "message": (asq.REFRESH_MESSAGE if refreshing
                    else asq.STALE_MESSAGE if stale else None),
        "cached_at": next((m.get("cached_at") for m in metas if m.get("stale")), None),
    }


def _public_payload(payload: dict) -> dict:
    """Strip internal cache-only keys (``_stats_by_id`` etc.) for output."""
    return {k: v for k, v in payload.items() if not k.startswith("_")}


def _cached_json(request: Request, payload: dict, cache_status: str,
                 timings: dict | None = None) -> JSONResponse:
    request.state.cache_status = cache_status
    if timings:
        request.state.timings = timings
    return JSONResponse(content=_public_payload(payload))


def _overlay_library_ids(payload: dict, library_ids: set,
                         sections: tuple[str, ...]) -> dict:
    """Mark in_library on cached public cards for a signed-in reader."""
    for section in sections:
        for item in payload.get(section) or []:
            if isinstance(item, dict) and "id" in item:
                item["in_library"] = item["id"] in library_ids
            elif isinstance(item, dict) and "manga_id" in item:
                item["in_library"] = item["manga_id"] in library_ids
    return payload


def _library_ids_for_request(request: Request) -> set:
    """Library ids for the bearer user (2 queries), empty for guests."""
    if not _bearer_token(request):
        return set()
    with read_session_scope() as s:
        user = _current_user(s, request)
        if user is None:
            return set()
        return set(s.scalars(
            select(models.UserManga.manga_id)
            .where(models.UserManga.user_id == user.id)))


def _manga_detail_public(manga_id: str) -> dict:
    """Guest-shaped detail payload (cacheable): no per-user fields."""
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None or pipeline._manga_source(manga) != "asq":
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة العربية")
        chapters = pipeline.sort_chapters(
            list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == manga_id))))
        jobs = _latest_job_map(s, [c.id for c in chapters])
        offline = pipeline.chapters_offline_map([c.id for c in chapters])
        chapter_list = [
            _serialize_chapter(c, jobs.get(c.id), downloaded=offline.get(c.id, False))
            for c in reversed(chapters)
        ]
        read_ids = {c.id for c in chapters if c.read}
        data = _serialize_manga_brief(manga)
        rating = _rating_summary(s, manga_id)
        data.update({
            "rating": rating,
            "rating_average": rating["average"],
            "rating_count": rating["count"],
            "views": _views_map(s, [manga_id]).get(manga_id, 0),
            "description": manga.description,
            "original_language": manga.original_language,
            "last_new_chapter_at": _iso(manga.last_new_chapter_at),
            "watch_started_at": _iso(manga.watch_started_at),
            "stats": {
                "total": len(chapters),
                "new": sum(1 for c in chapters if c.is_new),
                "translating": sum(1 for c in chapters if c.status in ("queued", "translating")),
                "translated": sum(1 for c in chapters if c.is_translated),
                "unread": sum(1 for c in chapters if c.id not in read_ids),
                "failed": sum(1 for c in chapters if c.status == "failed"),
                "paused": sum(1 for c in chapters if c.status == "paused"),
                "ignored": sum(1 for c in chapters if c.status == "ignored"),
                "untranslated": sum(1 for c in chapters if not c.is_translated
                                    and c.status in ("available", "ignored", "failed")),
            },
            "chapters": chapter_list,
            "in_library": False,
            "user_status": None,
            "favorite": False,
            "chapters_read": len(read_ids),
            "cached": False,
            "stale": False,
            "message": None,
        })
        return data


def _manga_detail(manga_id: str, request: Request | None = None) -> dict:
    """Detail via response cache (SWR); per-user overlay stays live/light.

    Before: every view rebuilt everything and ran one DB session per
    chapter for the offline flag. Now repeat views do zero DB work for
    guests, and signed-in views add only auth+progress+entry+my-rating.
    """
    data, _status = response_cache.get_or_build(
        f"detail:{manga_id}", lambda: _manga_detail_public(manga_id))
    if request is None or not _bearer_token(request):
        return data
    with session_scope() as s:
        user = _current_user(s, request)
        if user is None:
            return data
        chapter_ids = [c["id"] for c in data.get("chapters") or []]
        progress = _progress_map(s, user.id, chapter_ids)
        entry = _user_entry(s, user.id, manga_id)
        my_rating = s.scalar(select(models.Rating.score).where(
            models.Rating.user_id == user.id,
            models.Rating.manga_id == manga_id))
    read_count = 0
    for c in data.get("chapters") or []:
        pr = progress.get(c["id"])
        c["read"] = bool(pr.read) if pr else False
        c["last_page"] = int(pr.last_page) if pr else 0
        c["last_read_at"] = _iso(pr.last_read_at) if pr else None
        if c["read"]:
            read_count += 1
    data["in_library"] = entry is not None
    data["user_status"] = entry.status if entry else None
    data["favorite"] = bool(entry.favorite) if entry else False
    data["chapters_read"] = read_count
    if data.get("stats"):
        data["stats"]["unread"] = max(0, data["stats"]["total"] - read_count)
    if isinstance(data.get("rating"), dict):
        data["rating"]["my_rating"] = int(my_rating) if my_rating is not None else None
    return data


def _asq_page_count(chapter_id: int, asq_url: str) -> int:
    """Look up the page count of an Arabic-source chapter (cached in chapters.pages_count)."""
    try:
        urls = asq.get_chapter_pages(asq_url)
    except Exception:  # noqa: BLE001
        logger.warning("could not count pages of asq chapter %s", chapter_id, exc_info=True)
        return 0
    if urls:
        try:
            with session_scope() as s:
                row = s.get(models.Chapter, chapter_id)
                if row is not None and not row.pages_count:
                    row.pages_count = len(urls)
        except Exception:  # noqa: BLE001
            logger.warning("could not store page count of asq chapter %s", chapter_id, exc_info=True)
    return len(urls)


def _chapter_detail(chapter_id: int, request: Request | None = None) -> dict:
    with session_scope() as s:
        ch = s.get(models.Chapter, chapter_id)
        if ch is None:
            raise HTTPException(status_code=404, detail="الفصل غير موجود")
        manga = s.get(models.Manga, ch.manga_id)
        siblings = pipeline.sort_chapters(
            list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == ch.manga_id)))
        )
        idx = next((i for i, c in enumerate(siblings) if c.id == ch.id), None)
        prev_id = siblings[idx - 1].id if idx is not None and idx > 0 else None
        next_id = siblings[idx + 1].id if idx is not None and idx < len(siblings) - 1 else None
        jobs = _latest_job_map(s, [ch.id])
        user = _current_user(s, request)
        progress = _progress_map(s, user.id if user else None, [ch.id])
        data = _serialize_chapter(ch, jobs.get(ch.id), downloaded=pipeline.chapter_has_offline(ch.id),
                                  progress=progress.get(ch.id), has_user=user is not None)
        pages_count = ch.pages_count or 0
        if not pages_count:
            pages_count = len(
                list(s.scalars(select(models.Page.id).where(models.Page.chapter_id == ch.id)))
            )
        asq_chapter = asq.is_asq_chapter(ch.source_id, ch.source_base_url)
        asq_url = ch.source_base_url or ch.source_id
        manga_brief = (
            {
                "id": manga.id,
                "title": manga.title,
                "title_ar": manga.title_ar,
                "source": pipeline._manga_source(manga),
                "cover_url": f"/api/covers/{manga.id}" if manga.cover_file else None,
            }
            if manga
            else None
        )
    if not pages_count and asq_chapter:
        # Arabic-source chapters get their page count lazily from the chapter page.
        pages_count = _asq_page_count(chapter_id, asq_url)
    data.update(
        {
            "pages_count": pages_count,
            "failed_pages": pipeline.page_errors(chapter_id),
            "manga": manga_brief,
            "prev_id": prev_id,
            "next_id": next_id,
            "position": (idx + 1) if idx is not None else None,
            "chapters_total": len(siblings),
        }
    )
    return data


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class AuthBody(BaseModel):
    username: str = ""
    password: str = ""
    email: Optional[str] = None
    remember: bool = True


class VerifyEmailBody(BaseModel):
    code: str


class ForgotPasswordBody(BaseModel):
    identifier: str = ""  # username or email


class ResetPasswordBody(BaseModel):
    identifier: str = ""
    code: str = ""
    new_password: str = ""


class EmailBody(BaseModel):
    email: str


class ProfileBody(BaseModel):
    notify_email: Optional[bool] = None


class CommentBody(BaseModel):
    body: str
    chapter_id: Optional[int] = None


class ReadingListBody(BaseModel):
    title: str = ""
    description: Optional[str] = None
    is_public: bool = True


class ReadingListPatchBody(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    is_public: Optional[bool] = None


class ReadingListItemBody(BaseModel):
    manga_id: str = ""


class RatingBody(BaseModel):
    score: Optional[int] = None
    rating: Optional[int] = None  # alias accepted for convenience


class ReportBody(BaseModel):
    reason: Optional[str] = None


class BanBody(BaseModel):
    reason: Optional[str] = None


class ResolveReportBody(BaseModel):
    action: str = "dismiss"  # dismiss | delete_comment


class AddLibraryBody(BaseModel):
    manga_id: str
    auto_translate: Optional[bool] = None
    source: Optional[str] = None


class ImportBody(BaseModel):
    items: list[str] = []


class NotifyReadBody(BaseModel):
    ids: list[int] = []
    all: bool = False


class PushKeysBody(BaseModel):
    p256dh: str = ""
    auth: str = ""


class PushSubscribeBody(BaseModel):
    endpoint: str = ""
    keys: PushKeysBody = PushKeysBody()


class PushUnsubscribeBody(BaseModel):
    endpoint: str = ""


class LlmTestBody(BaseModel):
    base_url: Optional[str] = None
    model: Optional[str] = None
    api_key: Optional[str] = None


class UpdateMangaBody(BaseModel):
    auto_translate: Optional[bool] = None
    status: Optional[str] = None  # reading | completed | plan_to_read
    favorite: Optional[bool] = None


class ProgressBody(BaseModel):
    last_page: int = 0
    read: Optional[bool] = None


class SettingsBody(BaseModel):
    auto_translate_new: Optional[bool] = None
    poll_minutes: Optional[float] = None
    translation_provider: Optional[str] = None
    arabic_font: Optional[str] = None
    text_scale: Optional[float] = None
    min_font_size: Optional[int] = None
    caption_style: Optional[str] = None
    llm_base_url: Optional[str] = None
    llm_model: Optional[str] = None
    llm_api_key: Optional[str] = None


class LayoutBody(BaseModel):
    blocks: list[dict] = []


class GlossaryBody(BaseModel):
    entries: list[dict] = []


class MoreBody(BaseModel):
    count: int = 50


class BulkBody(BaseModel):
    limit: int = 50
    include_failed: bool = False


class CleanupBody(BaseModel):
    keep_recent: int = 5


class AutostartBody(BaseModel):
    enabled: bool = True


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict:
    persistent = not IS_SQLITE
    return {"ok": True, "app": "hibr", "mode": "arabic-lite", "source": "asq",
            "db": "postgres" if persistent else "sqlite",
            "db_persistent": persistent,
            "response_cache": response_cache.status()}


@app.get("/api/ping")
def ping() -> dict:
    """Keepalive probe: returns instantly, PIN-exempt.

    The 14-minute keepalive also schedules a delayed background refresh
    of the public home payload when it is missing/stale, so readers
    almost never pay the rebuild themselves.
    """
    response_cache.schedule_refresh(
        "home:public", _home_public_payload, delay=1.0)
    for _period in ("weekly", "daily", "all"):
        response_cache.schedule_refresh(
            f"rankings:{_period}:50",
            lambda period=_period: _rankings_payload(period, 50, set()),
            delay=2.0)
    return {"ok": True, "app": "hibr"}



# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def _send_code_for_user(session, user: models.User, *, force: bool = False) -> dict:
    """Dormant: email verification was removed at the owner's request.

    Kept for compatibility; never sends a verification code anymore.
    The mailer itself stays in place for password-reset attempts.
    """
    return {"sent": False, "required": False, "email": user.email}
    # pragma: no cover - legacy body below is unreachable
    """Issue + email a verification code; report delivery state honestly."""
    code, cooldown = auth.issue_email_code(session, user, force=force)
    if code is None:
        return {"sent": False, "configured": mailer.email_configured(),
                "cooldown_seconds": cooldown, "email": user.email}
    sent, error = mailer.send_verification_code(user.email, user.username, code)
    result = {"sent": sent, "configured": mailer.email_configured(), "email": user.email}
    if error:
        result["error"] = error
    if mailer.dev_echo():
        result["dev_code"] = code  # local development only (HIBR_EMAIL_DEV_ECHO=1)
    return result


@app.post("/api/auth/register")
def auth_register(body: AuthBody) -> dict:
    try:
        username = auth.validate_username(body.username)
        password = auth.validate_password(body.password)
        email = auth.validate_email(body.email) if (body.email or "").strip() else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with session_scope() as s:
        if s.scalar(select(models.User).where(func.lower(models.User.username) == username.lower())) is not None:
            raise HTTPException(status_code=409, detail="اسم المستخدم مستخدم بالفعل، جرّب اسمًا آخر")
        if email and s.scalar(select(models.User).where(models.User.email == email)) is not None:
            raise HTTPException(status_code=409, detail="هذا البريد مسجل بالفعل، سجّل الدخول به")
        first_user = s.scalar(select(models.User.id)) is None
        # No email verification: an optional email is accepted as-is.
        user = models.User(username=username, email=email, email_verified=True,
                           password_hash=auth.hash_password(password))
        s.add(user)
        s.flush()
        claimed = auth.claim_legacy_library(s, user) if first_user else 0
        token = auth.create_session(s, user)
        verification = {"sent": False, "required": False, "email": email}
        return {"token": token, "user": _serialize_user(s, user),
                "claimed_legacy": claimed, "email_verification": verification}


@app.post("/api/auth/login")
def auth_login(body: AuthBody) -> dict:
    identifier = (body.username or body.email or "").strip()
    with session_scope() as s:
        user = s.scalar(
            select(models.User).where(
                or_(func.lower(models.User.username) == identifier.lower(),
                    models.User.email == identifier.lower())
            )
        )
        if user is None or not auth.verify_password(body.password or "", user.password_hash):
            raise HTTPException(status_code=401, detail="اسم المستخدم/البريد أو كلمة المرور غير صحيحة")
        if user.is_banned:
            detail = auth.BANNED_MESSAGE
            if user.ban_reason:
                detail += f" السبب: {user.ban_reason}"
            raise HTTPException(status_code=403, detail=detail)
        token = auth.create_session(s, user, days=90 if body.remember else 1)
        return {"token": token, "user": _serialize_user(s, user)}


@app.post("/api/auth/logout")
def auth_logout(request: Request) -> dict:
    with session_scope() as s:
        auth.revoke_token(s, _bearer_token(request))
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict:
    with read_session_scope() as s:
        user = _current_user(s, request)
        return {"user": _serialize_user(s, user) if user else None}


@app.post("/api/auth/verify-email")
def auth_verify_email(body: VerifyEmailBody, request: Request) -> dict:
    """Dormant: verification removed; any logged-in user is already fine."""
    with session_scope() as s:
        user = _require_user(s, request)
        if not user.email_verified:
            user.email_verified = True
            s.flush()
        return {"ok": True, "required": False, "user": _serialize_user(s, user)}


@app.post("/api/auth/resend-code")
def auth_resend_code(request: Request) -> dict:
    """Dormant: no verification codes are sent anymore."""
    with session_scope() as s:
        user = _require_user(s, request)
        if not user.email_verified:
            user.email_verified = True
            s.flush()
        return {"ok": True, "required": False, "already_verified": True,
                "email_verification": {"sent": False, "required": False}}


_GENERIC_RESET_MESSAGE = (
    "إن وُجد حساب بهذا الاسم أو البريد وله بريد مسجل، سنحاول إرسال رمز "
    "إعادة تعيين كلمة المرور إليه. إن لم يصلك الرمز، تواصل مع مدير الموقع."
)


def _user_by_identifier(session, identifier: str) -> models.User | None:
    value = (identifier or "").strip()
    if not value:
        return None
    return session.scalar(
        select(models.User).where(
            or_(func.lower(models.User.username) == value.lower(), models.User.email == value.lower())
        )
    )


@app.post("/api/auth/forgot-password")
def auth_forgot_password(body: ForgotPasswordBody) -> dict:
    """Request a password-reset code by email.

    Always answers with the same generic message so the endpoint cannot be
    used to discover whether an account/email exists. A code is attempted
    only when the account exists and has an email on file (verification is
    no longer required); delivery is not guaranteed and the copy says so.
    """
    result: dict = {"ok": True, "message": _GENERIC_RESET_MESSAGE}
    with session_scope() as s:
        user = _user_by_identifier(s, body.identifier)
        if user is not None and user.email:
            code, _cooldown = auth.issue_email_code(s, user, purpose="password_reset")
            if code is not None:
                mailer.send_password_reset_code(user.email, user.username, code)
                if mailer.dev_echo():
                    result["dev_code"] = code  # local development only
    return result


@app.post("/api/auth/reset-password")
def auth_reset_password(body: ResetPasswordBody) -> dict:
    try:
        new_password = auth.validate_password(body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    error: str | None = None
    with session_scope() as s:
        user = _user_by_identifier(s, body.identifier)
        if user is None or not user.email:
            error = "الرمز غير صحيح أو انتهت صلاحيته، اطلب رمزًا جديدًا"
        else:
            try:
                ok = auth.check_email_code(s, user, body.code, purpose="password_reset")
            except ValueError:
                error = "الرمز غير صحيح أو انتهت صلاحيته، اطلب رمزًا جديدًا"
            else:
                if not ok:
                    error = "الرمز غير صحيح أو انتهت صلاحيته، اطلب رمزًا جديدًا"
                else:
                    user.password_hash = auth.hash_password(new_password)
                    auth.revoke_all_sessions(s, user.id)
                    s.flush()
    if error:
        raise HTTPException(status_code=400, detail=error)
    return {"ok": True, "message": "تم تغيير كلمة المرور، سجّل الدخول الآن بكلمتك الجديدة."}


@app.get("/api/search")
def search(request: Request, q: str = Query(default="", max_length=120),
           source: str = Query(default="asq"),
           limit: int = Query(default=40, ge=1, le=80)) -> dict:
    """Arabic source only (the `source` parameter is kept for old clients).

    Source results (with spelling variants) are merged with matches from
    the local catalog pool, and fetched cards are ingested into the pool.
    ``total`` is the number of distinct works returned (honest count of
    this result set, not a claim about the whole source).
    """
    query = q.strip()
    asq.drain_fetch_metas()
    source_error = None
    try:
        results = asq.search(query, limit=limit) if query else asq.browse(limit=42)
    except asq.AsqError as exc:
        if not query:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        results, source_error = [], str(exc)
    metas = asq.drain_fetch_metas()
    for meta in metas:
        asq._record_meta(meta)
    flags = _cache_flags()
    if results and _should_ingest(metas):
        pipeline.ingest_catalog_items(results)
    with session_scope() as s:
        user = _current_user(s, request)
        ids = (
            set(s.scalars(select(models.UserManga.manga_id).where(models.UserManga.user_id == user.id)))
            if user else set()
        )
        counts = _catalog_counts(s)
        if query and len(results) < limit:
            # Local pool matches (title / Arabic title / tags), so works
            # already catalogued are findable even if the source search
            # spelling missed them.
            needle = query.casefold()
            seen_ids = {r["id"] for r in results}
            local = []
            for manga in _known_manga(s):
                if manga.id in seen_ids:
                    continue
                haystacks = [manga.title or "", manga.title_ar or "",
                             " ".join(_parse_tags(manga.tags))]
                if any(needle in h.casefold() for h in haystacks):
                    card = _card_from_manga(manga, ids)
                    card["cover_remote"] = manga.cover_remote
                    local.append(card)
            local.sort(key=lambda c: (c["id"] not in ids,
                                      (c.get("title") or "").casefold()))
            results = results + local[:limit - len(results)]
        _attach_card_stats(s, results)
    if source_error and not results:
        raise HTTPException(status_code=502, detail=source_error)
    for item in results:
        item["in_library"] = item["id"] in ids
        item["source"] = "asq"
        if item.get("cover_remote"):
            item["cover_url"] = f"/api/covers/{item['id']}"
    return {"results": results, "total": len(results), "source": "asq",
            "source_error": source_error, **counts, **flags}

@app.post("/api/library")
def add_library(body: AddLibraryBody, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        user_id = user.id
    manga_id = _parse_library_input(body.manga_id)
    if not manga_id:
        raise HTTPException(status_code=400, detail="ابحث عن العمل بالعربية أو الصق رابطه")
    asq.drain_fetch_metas()
    try:
        result = pipeline.add_to_library(manga_id, auto_translate=False)
    except asq.AsqError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    with session_scope() as s:
        _ensure_user_entry(s, user_id, manga_id)
    response_cache.invalidate(f"detail:{manga_id}")
    detail = _manga_detail(manga_id, request)
    detail["sync_result"] = result
    detail.update(_cache_flags())
    return detail


@app.post("/api/library/import")
def import_library(body: ImportBody, request: Request) -> dict:
    """Add several Arabic manga at once from ids, slugs or URLs."""
    with session_scope() as s:
        user_id = _require_user(s, request).id
    raw_items = [str(x).strip() for x in body.items if str(x).strip()][:50]
    if not raw_items:
        raise HTTPException(status_code=400, detail="ألصق رابطًا واحدًا على الأقل")
    results: list[dict] = []
    imported = 0
    existing = 0
    for raw in raw_items:
        mid = _parse_library_input(raw)
        if not mid:
            results.append({"input": raw, "status": "error", "error": "رابط أو معرّف غير صالح"})
            continue
        with session_scope() as s:
            exists = s.get(models.Manga, mid) is not None
        if exists:
            with session_scope() as s:
                _ensure_user_entry(s, user_id, mid)
            existing += 1
            results.append({"input": raw, "id": mid, "title": _manga_title(mid), "status": "exists"})
            continue
        try:
            res = pipeline.add_to_library(mid)
        except asq.AsqError as exc:
            results.append({"input": raw, "id": mid, "status": "error", "error": str(exc)[:300]})
            continue
        except Exception as exc:  # noqa: BLE001
            logger.warning("import failed for %s", mid, exc_info=True)
            results.append(
                {"input": raw, "id": mid, "status": "error", "error": pipeline.friendly_error(exc)[:300]}
            )
            continue
        with session_scope() as s:
            _ensure_user_entry(s, user_id, mid)
        imported += 1
        results.append(
            {
                "input": raw,
                "id": mid,
                "title": _manga_title(mid),
                "status": "imported",
                "added": int(res.get("added") or 0),
                "queued": int(res.get("queued") or 0),
            }
        )
    return {"imported": imported, "existing": existing, "results": results}


def _manga_title(manga_id: str) -> str:
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            return ""
        return manga.title_ar or manga.title or manga_id


def _library_payload(session, user: models.User | None) -> dict:
    """Per-account library + continue-reading (guests get empty lists)."""
    if user is None:
        return {"items": [], "continue": [], "user": None}
    # One joined query for entries+mangas, then light-column batched
    # queries for chapters/progress (full ORM rows for a 1000-chapter
    # library were needless Neon transfer on every home load).
    pairs = list(session.execute(
        select(models.UserManga, models.Manga)
        .join(models.Manga, models.Manga.id == models.UserManga.manga_id)
        .where(models.UserManga.user_id == user.id)
        .order_by(models.Manga.added_at.desc())))
    entries = {e.manga_id: e for e, _m in pairs}
    mangas = [m for _e, m in pairs if pipeline._manga_source(m) == "asq"]
    chapters_by_manga: dict[str, list] = {}
    if mangas:
        for row in session.execute(
                select(models.Chapter.id, models.Chapter.manga_id,
                       models.Chapter.number, models.Chapter.status,
                       models.Chapter.is_new, models.Chapter.pages_count)
                .where(models.Chapter.manga_id.in_([m.id for m in mangas]))):
            ch = SimpleNamespace(
                id=row.id, manga_id=row.manga_id, number=row.number,
                status=row.status, is_new=row.is_new,
                pages_count=row.pages_count)
            chapters_by_manga.setdefault(ch.manga_id, []).append(ch)
    all_progress = {}
    if mangas:
        for row in session.execute(
                select(models.UserProgress.chapter_id,
                       models.UserProgress.read,
                       models.UserProgress.last_page,
                       models.UserProgress.last_read_at)
                .where(models.UserProgress.user_id == user.id,
                       models.UserProgress.manga_id.in_(
                           [m.id for m in mangas]))):
            all_progress[row.chapter_id] = SimpleNamespace(
                read=row.read, last_page=row.last_page,
                last_read_at=row.last_read_at)
    translating_ids = [
        c.id for cs in chapters_by_manga.values() for c in cs
        if c.status in ("queued", "translating")]
    all_jobs = {}
    if translating_ids:
        for row in session.execute(
                select(models.Job.chapter_id, models.Job.progress)
                .where(models.Job.chapter_id.in_(translating_ids))
                .order_by(models.Job.id)):
            all_jobs[row.chapter_id] = SimpleNamespace(progress=row.progress)
    items, continue_items = [], []
    for manga in mangas:
        entry = entries[manga.id]
        chapters = pipeline.sort_chapters(chapters_by_manga.get(manga.id, []))
        progress = {c.id: all_progress[c.id] for c in chapters if c.id in all_progress}
        jobs = all_jobs
        latest = chapters[-1] if chapters else None
        read_count = sum(1 for pr in progress.values() if pr.read)
        last = max(
            ((c, progress[c.id]) for c in chapters if c.id in progress and progress[c.id].last_read_at),
            key=lambda pair: pair[1].last_read_at, default=None,
        )
        data = _serialize_manga_brief(manga)
        data.update({
            "in_library": True,
            "user_status": entry.status,
            "favorite": bool(entry.favorite),
            "chapters_count": len(chapters),
            "chapters_read": read_count,
            "new_count": sum(1 for c in chapters if c.is_new),
            "translating_count": sum(1 for c in chapters if c.status in ("queued", "translating")),
            "failed_count": sum(1 for c in chapters if c.status == "failed"),
            "translating": next(
                ({"chapter_id": c.id, "number": c.number, "status": c.status,
                  "progress": (jobs[c.id].progress if c.id in jobs else 0)}
                 for c in reversed(chapters) if c.status in ("queued", "translating")), None),
            "last_read": {
                "chapter_id": last[0].id, "number": last[0].number,
                "last_page": last[1].last_page, "pages_count": last[0].pages_count,
                "read": bool(last[1].read), "last_read_at": _iso(last[1].last_read_at),
            } if last else None,
            "latest_chapter": {
                "id": latest.id, "number": latest.number, "status": latest.status,
                "is_new": latest.is_new,
                "read": bool(progress[latest.id].read) if latest.id in progress else False,
            } if latest else None,
        })
        items.append(data)
        if last is not None:
            ch, pr = last
            continue_items.append({
                "manga_id": manga.id, "manga_title": manga.title,
                "manga_title_ar": manga.title_ar, "cover_url": data.get("cover_url"),
                "chapter_id": ch.id, "number": ch.number, "last_page": pr.last_page,
                "pages_count": ch.pages_count, "read": bool(pr.read),
                "last_read_at": _iso(pr.last_read_at),
                "total_chapters": len(chapters), "chapters_read": read_count,
            })
    continue_items.sort(key=lambda x: x.get("last_read_at") or "", reverse=True)
    return {"items": items, "continue": continue_items[:12], "user": _serialize_user(session, user)}


@app.get("/api/library")
def list_library(request: Request) -> dict:
    with read_session_scope() as s:
        return _library_payload(s, _current_user(s, request))


@app.get("/api/me/history")
def my_history(request: Request) -> dict:
    """Manga this account started/read, newest activity first."""
    with read_session_scope() as s:
        user = _require_user(s, request)
        payload = _library_payload(s, user)
        history = [i for i in payload["items"] if i.get("last_read") or i.get("chapters_read")]
        history.sort(key=lambda i: (i.get("last_read") or {}).get("last_read_at") or "", reverse=True)
        return {"items": history, "continue": payload["continue"], "user": payload["user"]}


_GENRE_CHIPS = ["أكشن", "مغامرات", "كوميديا", "دراما", "فانتازيا", "رومانسية", "رعب", "خيال علمي", "شونين", "سينين", "غموض", "رياضة"]


def _home_items(raw: list[dict], library_ids: set) -> list[dict]:
    out = []
    for item in raw:
        cover_remote = item.get("cover_remote")
        item = {k: v for k, v in item.items()
                if k not in ("cover_remote", "description", "original_language") and v not in (None, "", [])}
        item["in_library"] = item["id"] in library_ids
        item["source"] = "asq"
        item["cover_url"] = f"/api/covers/{item['id']}" if cover_remote else None
        out.append(item)
    return out


def _home_public_payload() -> dict:
    """Anonymous home sections, built once and response-cached.

    Query budget on a build: source listings (SWR memory/DB cache), then
    ONE read session with 3 queries (tag/catalog aggregates, completed
    with chapter counts joined, card stats UNION). Fresh/stale cache
    hits do none of this. ``_stats_by_id`` is cache-internal and lets
    signed-in merges attach library stats without another query.
    """
    started = time.perf_counter()
    asq.drain_fetch_metas()

    def _browse(order):
        asq.drain_fetch_metas()
        try:
            return asq.browse_ordered(order, limit=36), None, asq.drain_fetch_metas()
        except asq.AsqError as exc:
            return None, exc, asq.drain_fetch_metas()

    source_error = None
    raws = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {order: pool.submit(contextvars.copy_context().run, _browse, order)
                   for order in ("views", "latest")}
        for order, future in futures.items():
            raw, exc, metas = future.result()
            for meta in metas:
                asq._record_meta(meta)
            if exc is not None:
                source_error = source_error or str(exc)
            elif raw is not None:
                raws[order] = raw
                if raw and _should_ingest(metas):
                    pipeline.schedule_ingest_catalog_items(raw)
    source_ms = (time.perf_counter() - started) * 1000
    popular = _home_items(raws.get("views") or [], set())
    latest = _home_items(raws.get("latest") or [], set())
    if not popular:
        popular = latest

    db_started = time.perf_counter()
    views_sq = (
        select(models.MangaView.manga_id,
               func.sum(models.MangaView.count).label("views"))
        .group_by(models.MangaView.manga_id).subquery())
    chapter_sq = (
        select(models.Chapter.manga_id,
               func.count(models.Chapter.id).label("chapters"))
        .group_by(models.Chapter.manga_id).subquery())
    with read_session_scope() as s:
        # Tags + catalog counts in one scan of two light columns.
        tag_counts: dict[str, int] = {}
        total = catalog = 0
        for tags_json, catalog_only in s.execute(
                select(models.Manga.tags, models.Manga.catalog_only)):
            total += 1
            catalog += 1 if catalog_only else 0
            for tag in _parse_tags(tags_json):
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
        counts = {"catalog_total": total, "catalog_only_total": catalog,
                  "library_manga_total": total - catalog}
        genres = [tag for tag, _n in sorted(
            tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
        # Completed section: SQL-ordered top 18, chapter count joined.
        completed = [
            _card_from_manga(m, set(), int(chapters or 0))
            for m, chapters in s.execute(
                select(models.Manga, chapter_sq.c.chapters)
                .outerjoin(views_sq, views_sq.c.manga_id == models.Manga.id)
                .outerjoin(chapter_sq,
                           chapter_sq.c.manga_id == models.Manga.id)
                .where(models.Manga.status == "completed",
                       or_(models.Manga.source == "asq",
                           models.Manga.id.like("asq:%")))
                .order_by(func.coalesce(views_sq.c.views, 0).desc(),
                          func.coalesce(models.Manga.last_new_chapter_at,
                                        models.Manga.added_at).desc())
                .limit(18))
        ]
        if not popular or not latest:
            # No saved listing yet (first fetch refreshing in background)
            # or source down: serve catalog rows, SQL-limited.
            if not popular:
                popular = [
                    _card_from_manga(m, set(), int(chapters or 0))
                    for m, chapters in s.execute(
                        select(models.Manga, chapter_sq.c.chapters)
                        .outerjoin(views_sq,
                                   views_sq.c.manga_id == models.Manga.id)
                        .outerjoin(chapter_sq,
                                   chapter_sq.c.manga_id == models.Manga.id)
                        .where(or_(models.Manga.source == "asq",
                                   models.Manga.id.like("asq:%")))
                        .order_by(func.coalesce(views_sq.c.views, 0).desc(),
                                  func.coalesce(models.Manga.catalog_seen_at,
                                                models.Manga.added_at).desc())
                        .limit(36))
                ]
            if not latest:
                latest = [
                    _card_from_manga(m, set(), int(chapters or 0))
                    for m, chapters in s.execute(
                        select(models.Manga, chapter_sq.c.chapters)
                        .outerjoin(chapter_sq,
                                   chapter_sq.c.manga_id == models.Manga.id)
                        .where(or_(models.Manga.source == "asq",
                                   models.Manga.id.like("asq:%")))
                        .order_by(func.coalesce(
                            models.Manga.last_new_chapter_at,
                            models.Manga.catalog_seen_at,
                            models.Manga.added_at).desc())
                        .limit(36))
                ]
        stats = _card_stats_map(
            s, [i.get("id") for i in completed + popular + latest])
        _attach_card_stats(s, completed + popular + latest, stats=stats)
    db_ms = (time.perf_counter() - db_started) * 1000
    logger.info("home public build: source=%.0fms db=%.0fms total=%.0fms",
                source_ms, db_ms, (time.perf_counter() - started) * 1000)
    flags = _cache_flags()
    payload = {
        "featured": [],  # frontend falls back to popular[:5]
        "popular": popular,
        "latest": latest,
        "completed": completed,
        "genres": (genres + [g for g in _GENRE_CHIPS if g not in genres])[:14],
        **counts,
        "source_error": source_error,
        "_stats_by_id": stats,
        **flags,
    }
    if source_error or flags.get("refreshing") or flags.get("stale"):
        # Degraded/refreshing payload: keep it only briefly so recovered
        # source data surfaces within seconds, not after the full TTL.
        return payload, 10.0, 120.0
    return payload


@app.get("/api/home")
def home(request: Request):
    """Professional home: cached public sections + light per-user merge.

    Anonymous fresh/stale hits do zero DB/source work. Signed-in readers
    reuse the same public payload and only pay their private library
    queries; in_library flags and library stats are overlaid in memory.
    """
    started = time.perf_counter()
    public, cache_status = response_cache.get_or_build(
        "home:public", _home_public_payload)
    timings = {"public": (time.perf_counter() - started) * 1000}

    library = {"items": [], "continue": [], "user": None}
    if _bearer_token(request):
        private_started = time.perf_counter()
        with read_session_scope() as s:
            user = _current_user(s, request)
            library = _library_payload(s, user)
            # Stats for library works outside the public sections: one
            # UNION query, only when actually needed.
            stats = public.get("_stats_by_id") or {}
            missing = [i["id"] for i in library["items"]
                       if i["id"] not in stats]
            if missing:
                stats = {**stats, **_card_stats_map(s, missing)}
            _attach_card_stats(s, library["items"], stats=stats)
        timings["private"] = (time.perf_counter() - private_started) * 1000

    library_ids = {i["id"] for i in library["items"]}
    _overlay_library_ids(public, library_ids,
                         ("popular", "latest", "completed"))
    genres = []
    for item in library["items"]:
        for tag in item.get("tags") or []:
            if tag not in genres:
                genres.append(tag)
    for tag in public.get("genres") or []:
        if tag not in genres:
            genres.append(tag)
    favorites = [i for i in library["items"] if i.get("favorite")]
    payload = {
        "user": library["user"],
        "featured": public.get("featured", []),
        "popular": public.get("popular", []),
        "latest": public.get("latest", []),
        "completed": public.get("completed", []),
        "continue": library["continue"],
        "library": library["items"][:18],
        "favorites": favorites[:18],
        "genres": genres[:14],
        "catalog_total": public.get("catalog_total", 0),
        "catalog_only_total": public.get("catalog_only_total", 0),
        "library_manga_total": public.get("library_manga_total", 0),
        "source_error": public.get("source_error"),
        "cached": public.get("cached", False),
        "stale": public.get("stale", False),
        "refreshing": public.get("refreshing", False),
        "message": public.get("message"),
        "cached_at": public.get("cached_at"),
    }
    return _cached_json(request, payload, cache_status, timings)


# ---------------------------------------------------------------------------
# Rankings, ratings, discovery, latest chapters, similar, admin stats
# ---------------------------------------------------------------------------

_RANKING_PERIODS = {"daily": 0, "weekly": 6, "all": None}  # days back, inclusive


def _rankings_payload(period: str, limit: int, library_ids: set) -> dict:
    """Rankings builder (public part is response-cached by the handler)."""
    days_back = _RANKING_PERIODS[period]
    since = None if days_back is None else _today_utc() - timedelta(days=days_back)
    with read_session_scope() as s:
        query = (
            select(models.MangaView.manga_id,
                   func.sum(models.MangaView.count).label("views"))
            .join(models.Manga, models.Manga.id == models.MangaView.manga_id)
            .group_by(models.MangaView.manga_id)
            .order_by(func.sum(models.MangaView.count).desc())
            .limit(limit)
        )
        if since is not None:
            query = query.where(models.MangaView.day >= since)
        ranked = [(mid, int(v or 0)) for mid, v in s.execute(query) if v]
        items: list[dict] = []
        if ranked:
            mangas = {m.id: m for m in s.scalars(
                select(models.Manga).where(
                    models.Manga.id.in_([mid for mid, _ in ranked])))}
            counts = _chapter_count_map(s, list(mangas))
            totals = _views_map(s, list(mangas))
            for mid, views in ranked:
                manga = mangas.get(mid)
                if manga is None or pipeline._manga_source(manga) != "asq":
                    continue
                card = _card_from_manga(manga, library_ids, counts.get(mid, 0))
                card["views"] = views
                card["views_total"] = totals.get(mid, views)
                items.append(card)
            _attach_card_stats(s, items)  # keeps period views (setdefault)
            for rank, card in enumerate(items, 1):
                card["rank"] = rank
            return {"period": period, "items": items, "fallback": False,
                    "source": "views"}
    # No views in this period yet: popular ordering from the source.
    asq.drain_fetch_metas()
    source_error = None
    ingest_queued = False
    try:
        raw = asq.browse_ordered("views", limit=limit)
        metas = asq.drain_fetch_metas()
        for meta in metas:
            asq._record_meta(meta)
        if _should_ingest(metas):
            ingest_queued = pipeline.schedule_ingest_catalog_items(raw)
            if not ingest_queued:
                # Background worker disabled: ingest inline so the cards
                # are genuinely known, as before.
                pipeline.ingest_catalog_items(raw)
                ingest_queued = True
        items = _home_items(raw, library_ids)
    except asq.AsqError as exc:
        source_error = str(exc)
        items = []
    if not items:
        with read_session_scope() as s:
            known = _known_manga(s)
            totals = _views_map(s, [m.id for m in known])
            known.sort(key=lambda m: (totals.get(m.id, 0),
                                      m.added_at or datetime.min), reverse=True)
            counts = _chapter_count_map(s, [m.id for m in known[:limit]])
            items = [_card_from_manga(m, library_ids, counts.get(m.id, 0))
                     for m in known[:limit]]
    with read_session_scope() as s:
        _attach_card_stats(s, items)
        known_ids = set(s.scalars(select(models.Manga.id).where(
            models.Manga.id.in_([i["id"] for i in items])))) if items else set()
        period_views = {}
        if since is not None:
            period_views = _views_map(s, [i["id"] for i in items], since_day=since)
    for rank, card in enumerate(items, 1):
        card["rank"] = rank
        card.setdefault("known", ingest_queued or card["id"] in known_ids)
        card["views_total"] = card.get("views", 0)
        card["views"] = period_views.get(card["id"], 0) if since is not None \
            else card["views_total"]
    payload = {"period": period, "items": items, "fallback": True,
               "source": "popular", "source_error": source_error, **_cache_flags()}
    if source_error or payload.get("refreshing") or payload.get("stale") or not items:
        return payload, 10.0, 120.0
    return payload

@app.get("/api/rankings")
def rankings(request: Request, period: str = Query(default="daily"),
             limit: int = Query(default=20, ge=1, le=50)):
    """Most-viewed manga for today / last 7 days / all time.

    Falls back to the source's popular ordering (then to known manga)
    when nothing has been viewed in the period yet; ``fallback`` says so.
    The public payload is response-cached; signed-in readers only pay
    the library-ids overlay.
    """
    period = (period or "daily").strip().lower()
    if period not in _RANKING_PERIODS:
        raise HTTPException(status_code=400,
                            detail="الفترة يجب أن تكون daily أو weekly أو all")
    payload, cache_status = response_cache.get_or_build(
        f"rankings:{period}:{limit}",
        lambda: _rankings_payload(period, limit, set()))
    if _bearer_token(request):
        _overlay_library_ids(payload, _library_ids_for_request(request),
                             ("items",))
    return _cached_json(request, payload, cache_status)

def _rating_payload(session, manga_id: str, user_id: int | None) -> dict:
    summary = _rating_summary(session, manga_id, user_id)
    return {"manga_id": manga_id, **summary, "rating": summary}


@app.get("/api/manga/{manga_id}/rating")
def get_rating(manga_id: str, request: Request) -> dict:
    with session_scope() as s:
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة")
        user = _current_user(s, request)
        return _rating_payload(s, manga_id, user.id if user else None)


@app.post("/api/manga/{manga_id}/rating")
def post_rating(manga_id: str, body: RatingBody, request: Request) -> dict:
    score = body.score if body.score is not None else body.rating
    if isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 5:
        raise HTTPException(status_code=400,
                            detail="التقييم يجب أن يكون عددًا من 1 إلى 5 نجوم")
    with session_scope() as s:
        user = _require_user(s, request)
        if user.is_banned:
            raise HTTPException(status_code=403, detail=auth.BANNED_MESSAGE)
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة")
        row = s.scalar(select(models.Rating).where(
            models.Rating.user_id == user.id,
            models.Rating.manga_id == manga_id))
        if row is None:
            s.add(models.Rating(user_id=user.id, manga_id=manga_id, score=score))
        else:
            row.score = score
            row.updated_at = models.utcnow()
        s.flush()
        return _rating_payload(s, manga_id, user.id)


@app.delete("/api/manga/{manga_id}/rating")
def delete_rating(manga_id: str, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        row = s.scalar(select(models.Rating).where(
            models.Rating.user_id == user.id,
            models.Rating.manga_id == manga_id))
        if row is not None:
            s.delete(row)
            s.flush()
        return _rating_payload(s, manga_id, user.id)


_STATUS_ALIASES = {
    "ongoing": "ongoing", "مستمرة": "ongoing", "مستمر": "ongoing",
    "completed": "completed", "complete": "completed",
    "مكتملة": "completed", "مكتمل": "completed", "منتهية": "completed",
    "hiatus": "hiatus", "متوقفة": "hiatus", "متوقف": "hiatus",
}
_STATUS_LABELS = {"ongoing": "مستمرة", "completed": "مكتملة", "hiatus": "متوقفة"}
_DISCOVER_SORTS = {"popular", "latest", "az", "rating"}
_DISCOVER_SOURCE_ORDER = {"popular": "views", "latest": "latest", "az": "alphabet"}


def _discover_payload(genre: str, status_norm: str | None, sort: str,
                      year: int | None, page: int, per_page: int,
                      library_ids: set) -> dict:
    """Discover builder; first page public part is response-cached."""
    filtered = bool(genre or status_norm or year)

    with read_session_scope() as s:
        known = _known_manga(s)
        genre_counts: dict[str, int] = {}
        for manga in known:
            for tag in _parse_tags(manga.tags):
                genre_counts[tag] = genre_counts.get(tag, 0) + 1
        years = sorted({m.year for m in known if m.year}, reverse=True)
        status_counts = {key: sum(1 for m in known if m.status == key)
                         for key in _STATUS_LABELS}

        def matches(manga: models.Manga) -> bool:
            if status_norm and manga.status != status_norm:
                return False
            if year and manga.year != year:
                return False
            if genre:
                wanted = genre.casefold()
                if not any(wanted == tag.casefold() or wanted in tag.casefold()
                           for tag in _parse_tags(manga.tags)):
                    return False
            return True

        chosen = [m for m in known if matches(m)]
        # Chapter counts/ratings are attached to the returned page only
        # (below); sorting needs views (+ratings for rating/popular).
        cards = {m.id: _card_from_manga(m, library_ids) for m in chosen}
        known_by_id = {m.id: m for m in chosen}
        if sort in ("rating", "popular"):
            _attach_card_stats(s, list(cards.values()))
        else:
            views = _views_map(s, [m.id for m in chosen])
            for card in cards.values():
                card["views"] = views.get(card["id"], 0)
        library_counts = {
            mid: int(n) for mid, n in s.execute(
                select(models.UserManga.manga_id, func.count(models.UserManga.id))
                .where(models.UserManga.manga_id.in_([m.id for m in chosen]))
                .group_by(models.UserManga.manga_id))
        } if chosen else {}
        catalog_counts = _catalog_counts(s)

    source_items: list[dict] = []
    source_error = None
    source_depth = 0
    source_may_have_more = False
    genre_only = bool(genre and not status_norm and not year)
    if sort in _DISCOVER_SOURCE_ORDER and (not filtered or genre_only):
        # Depth buckets (84/168/252/336/420) so paging reuses one cached
        # fetch instead of storming the source with a new limit per page.
        needed = page * per_page + asq.SOURCE_PAGE_SIZE * 2
        source_depth = min(420, max(84, -(-needed // 84) * 84))
        asq.drain_fetch_metas()
        try:
            if genre_only:
                raw_items = asq.browse_genre(
                    genre, order=_DISCOVER_SOURCE_ORDER[sort],
                    limit=source_depth)
            else:
                raw_items = asq.browse_ordered(
                    _DISCOVER_SOURCE_ORDER[sort], limit=source_depth)
            metas = asq.drain_fetch_metas()
            for meta in metas:
                asq._record_meta(meta)
            if _should_ingest(metas):
                ingest = pipeline.ingest_catalog_items(
                    raw_items, genre=genre if genre_only else None)
                inserted = int(ingest.get("inserted") or 0)
                if inserted:
                    catalog_counts["catalog_total"] += inserted
                    catalog_counts["catalog_only_total"] += inserted
            source_may_have_more = len(raw_items) >= source_depth
            source_items = _home_items(raw_items, library_ids)
        except asq.AsqError as exc:
            source_error = str(exc)

    items: list[dict] = []
    seen: set[str] = set()
    for raw in source_items:
        mid = raw.get("id")
        if not mid or mid in seen:
            continue
        seen.add(mid)
        if mid in cards:
            card = cards[mid]
            if not card.get("cover_url") and raw.get("cover_remote"):
                card["cover_url"] = f"/api/covers/{mid}"
            items.append(card)
        else:
            raw = dict(raw)
            raw["known"] = False
            raw["chapters_count"] = None
            items.append(raw)
    rest = [cards[mid] for mid in cards if mid not in seen]

    def title_key(card: dict) -> str:
        return (card.get("title_ar") or card.get("title") or "").casefold()

    if sort == "az":
        items = sorted(items + rest, key=title_key)
    elif sort == "rating":
        items = sorted(
            rest + [i for i in items if i["id"] not in cards],
            key=lambda c: (c.get("rating_average") is not None,
                           c.get("rating_average") or 0,
                           c.get("rating_count") or 0,
                           c.get("views") or 0),
            reverse=True,
        )
    elif source_items:
        # Source order first (its popular/latest ranking), then the rest
        # of the known manga by our own views / recency.
        if sort == "popular":
            rest.sort(key=lambda c: (c.get("views") or 0,
                                     library_counts.get(c["id"], 0)), reverse=True)
        else:
            rest.sort(key=lambda c: (known_by_id[c["id"]].last_new_chapter_at
                                     or known_by_id[c["id"]].added_at
                                     or datetime.min), reverse=True)
        items = items + rest
    elif sort == "popular":
        items = sorted(rest, key=lambda c: (c.get("views") or 0,
                                            library_counts.get(c["id"], 0),
                                            c.get("rating_count") or 0),
                       reverse=True)
    else:  # latest, known only
        items = sorted(rest, key=lambda c: (known_by_id[c["id"]].last_new_chapter_at
                                            or known_by_id[c["id"]].added_at
                                            or datetime.min), reverse=True)

    total = len(items)
    total_pages = (total + per_page - 1) // per_page if total else 0
    start = (page - 1) * per_page
    page_items = items[start:start + per_page]
    with read_session_scope() as s:
        _attach_card_stats(s, page_items)
        counts = _chapter_count_map(
            s, [i["id"] for i in page_items if i.get("known")])
        for item in page_items:
            if item.get("known"):
                item["chapters_count"] = counts.get(item["id"], 0)
    lower_bound = bool(source_may_have_more)
    payload = {
        "items": page_items,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_is_lower_bound": lower_bound,
        "total_pages": total_pages,
        "has_next": page < total_pages or (lower_bound and page >= total_pages
                                           and total > 0),
        "has_prev": page > 1 and total_pages > 0,
        "sort": sort,
        "filters": {"genre": genre or None, "status": status_norm, "year": year},
        "scope": "known+source" if source_items else "known",
        "source_depth": source_depth,
        **catalog_counts,
        "genres": [{"name": name, "count": n} for name, n in
                   sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "genre_names": sorted(genre_counts, key=lambda g: (-genre_counts[g], g)),
        "years": years,
        "statuses": [{"value": key, "label": label,
                      "count": status_counts.get(key, 0)}
                     for key, label in _STATUS_LABELS.items()],
        "source_error": source_error,
        **_cache_flags(),
    }
    if source_error or payload.get("refreshing") or payload.get("stale"):
        return payload, 10.0, 120.0
    return payload

@app.get("/api/discover")
def discover(request: Request,
             genre: str = Query(default="", max_length=60),
             status: str = Query(default="", max_length=30),
             sort: str = Query(default="popular"),
             year: int | None = Query(default=None, ge=1900, le=2100),
             page: int = Query(default=1, ge=1, le=100),
             per_page: int = Query(default=24, ge=1, le=60)):
    """Browse/filter manga: catalog pool plus deeper source listings.

    First page is response-cached (anonymous hits do no DB/source work);
    signed-in readers overlay in_library. Deeper pages build directly.
    """
    sort = (sort or "popular").strip().lower()
    if sort not in _DISCOVER_SORTS:
        raise HTTPException(status_code=400,
                            detail="الترتيب يجب أن يكون popular أو latest أو az أو rating")
    genre = (genre or "").strip()
    status_norm = _STATUS_ALIASES.get((status or "").strip().lower())
    if (status or "").strip() and status_norm is None:
        raise HTTPException(status_code=400,
                            detail="الحالة يجب أن تكون ongoing أو completed أو hiatus")
    if page == 1:
        key = f"discover:{genre.casefold()}:{status_norm}:{sort}:{year}:{per_page}"
        payload, cache_status = response_cache.get_or_build(
            key, lambda: _discover_payload(
                genre, status_norm, sort, year, page, per_page, set()))
        if _bearer_token(request):
            _overlay_library_ids(
                payload, _library_ids_for_request(request), ("items",))
        return _cached_json(request, payload, cache_status)
    library_ids = _library_ids_for_request(request)
    built = _discover_payload(
        genre, status_norm, sort, year, page, per_page, library_ids)
    payload = built[0] if isinstance(built, tuple) else built
    return _cached_json(request, payload, "bypass")

def _time_ago_ar(dt: datetime | None) -> tuple[str | None, int | None]:
    if dt is None:
        return None, None
    seconds = max(0, int((models.utcnow() - dt).total_seconds()))

    def unit(value: int, one: str, two: str, few: str, many: str) -> str:
        if value == 1:
            return f"منذ {one}"
        if value == 2:
            return f"منذ {two}"
        if 3 <= value <= 10:
            return f"منذ {value} {few}"
        return f"منذ {value} {many}"

    if seconds < 60:
        return "الآن", seconds
    minutes = seconds // 60
    if minutes < 60:
        return unit(minutes, "دقيقة", "دقيقتين", "دقائق", "دقيقة"), seconds
    hours = minutes // 60
    if hours < 24:
        return unit(hours, "ساعة", "ساعتين", "ساعات", "ساعة"), seconds
    days = hours // 24
    if days < 7:
        return unit(days, "يوم", "يومين", "أيام", "يومًا"), seconds
    if days < 30:
        return unit(days // 7, "أسبوع", "أسبوعين", "أسابيع", "أسبوعًا"), seconds
    if days < 365:
        return unit(days // 30, "شهر", "شهرين", "أشهر", "شهرًا"), seconds
    return unit(days // 365, "سنة", "سنتين", "سنوات", "سنة"), seconds


def _latest_chapters_payload(limit: int, offset: int,
                             library_ids: set) -> dict:
    """Latest-chapters builder; first window is response-cached."""
    with read_session_scope() as s:
        when = func.coalesce(models.Chapter.publish_at, models.Chapter.created_at)
        # Fetch enough chapter rows to fill the requested window after
        # merging; catalog pseudo-entries are bounded by the pool size.
        fetch_n = offset + limit + 50
        rows = list(s.execute(
            select(models.Chapter, models.Manga)
            .join(models.Manga, models.Manga.id == models.Chapter.manga_id)
            .where(or_(models.Manga.source == "asq",
                       models.Manga.id.like("asq:%")))
            .order_by(when.desc(), models.Chapter.id.desc())
            .limit(fetch_n)
        ))
        entries: list[tuple[datetime, dict]] = []
        represented: set[tuple[str, str]] = set()
        chapter_total = 0
        for chapter, manga in rows:
            if pipeline._manga_source(manga) != "asq":
                continue
            chapter_total += 1
            represented.add((manga.id, str(chapter.number)))
            stamp = chapter.publish_at or chapter.created_at or datetime.min
            time_ago, seconds_ago = _time_ago_ar(stamp)
            entries.append((stamp, {
                "chapter_id": chapter.id,
                "manga_id": manga.id,
                "manga_title": manga.title,
                "manga_title_ar": manga.title_ar,
                "cover_url": f"/api/covers/{manga.id}"
                if (manga.cover_file or manga.cover_remote) else None,
                "number": chapter.number,
                "title": chapter.title,
                "is_new": bool(chapter.is_new),
                "in_library": manga.id in library_ids,
                "catalog_only": False,
                "publish_at": _iso(chapter.publish_at),
                "created_at": _iso(chapter.created_at),
                "timestamp": _iso(stamp),
                "time_ago": time_ago,
                "seconds_ago": seconds_ago,
            }))
        catalog_entries = 0
        catalog_rows = list(s.scalars(
            select(models.Manga)
            .where(models.Manga.catalog_only == True,  # noqa: E712
                   models.Manga.latest_chapter_number.is_not(None),
                   models.Manga.last_new_chapter_at.is_not(None),
                   or_(models.Manga.source == "asq",
                       models.Manga.id.like("asq:%")))
            .order_by(models.Manga.last_new_chapter_at.desc())
            .limit(fetch_n)))
        for manga in catalog_rows:
            if (manga.id, str(manga.latest_chapter_number)) in represented:
                continue
            catalog_entries += 1
            stamp = manga.last_new_chapter_at
            time_ago, seconds_ago = _time_ago_ar(stamp)
            entries.append((stamp, {
                "chapter_id": None,
                "manga_id": manga.id,
                "manga_title": manga.title,
                "manga_title_ar": manga.title_ar,
                "cover_url": f"/api/covers/{manga.id}"
                if (manga.cover_file or manga.cover_remote) else None,
                "number": manga.latest_chapter_number,
                "title": None,
                "is_new": False,
                "in_library": manga.id in library_ids,
                "catalog_only": True,
                "publish_at": _iso(stamp),
                "created_at": _iso(manga.catalog_seen_at),
                "timestamp": _iso(stamp),
                "time_ago": time_ago,
                "seconds_ago": seconds_ago,
            }))
        entries.sort(key=lambda pair: pair[0], reverse=True)
        chapter_count, catalog_eligible = s.execute(select(
            select(func.count(models.Chapter.id))
            .join(models.Manga, models.Manga.id == models.Chapter.manga_id)
            .where(or_(models.Manga.source == "asq",
                       models.Manga.id.like("asq:%"))).scalar_subquery(),
            select(func.count(models.Manga.id)).where(
                models.Manga.catalog_only == True,  # noqa: E712
                models.Manga.latest_chapter_number.is_not(None),
                models.Manga.last_new_chapter_at.is_not(None),
                or_(models.Manga.source == "asq",
                    models.Manga.id.like("asq:%"))).scalar_subquery(),
        )).one()
        overlap = len(catalog_rows) - catalog_entries
        total = max(len(entries),
                    int(chapter_count or 0) + int(catalog_eligible or 0) - overlap)
        total_lower = (int(chapter_count or 0) > chapter_total
                       or int(catalog_eligible or 0) > len(catalog_rows))
        page_items = [item for _stamp, item in entries[offset:offset + limit]]
        return {
            "items": page_items,
            "total": total,
            "total_is_lower_bound": total_lower,
            "limit": limit,
            "offset": offset,
            "has_next": offset + len(page_items) < total,
            **_catalog_counts(s),
        }

@app.get("/api/latest-chapters")
def latest_chapters(request: Request,
                    limit: int = Query(default=30, ge=1, le=100),
                    offset: int = Query(default=0, ge=0, le=1000)):
    """Newest chapters across the pool, with time-ago data + pagination.

    Synced chapter rows merge with catalog latest-update info. The first
    window (offset=0) is response-cached; signed-in readers overlay
    in_library. Catalog entries have ``chapter_id: null``.
    """
    if offset == 0:
        payload, cache_status = response_cache.get_or_build(
            f"latest:{limit}",
            lambda: _latest_chapters_payload(limit, 0, set()))
        if _bearer_token(request):
            _overlay_library_ids(
                payload, _library_ids_for_request(request), ("items",))
        return _cached_json(request, payload, cache_status)
    payload = _latest_chapters_payload(
        limit, offset, _library_ids_for_request(request))
    return _cached_json(request, payload, "bypass")

@app.get("/api/manga/{manga_id}/similar")
def similar_manga(manga_id: str, request: Request,
                  limit: int = Query(default=12, ge=1, le=24)) -> dict:
    """Recommendations by shared tags among known manga; popular fallback."""
    with session_scope() as s:
        user = _current_user(s, request)
        library_ids = (
            set(s.scalars(select(models.UserManga.manga_id)
                          .where(models.UserManga.user_id == user.id)))
            if user else set()
        )
        target = s.get(models.Manga, manga_id)
        target_tags = {t.casefold(): t for t in _parse_tags(target.tags)} \
            if target is not None else {}
        known = [m for m in _known_manga(s) if m.id != manga_id]
        scored: list[tuple[int, models.Manga, list[str]]] = []
        if target_tags:
            for manga in known:
                shared = [target_tags[t.casefold()]
                          for t in _parse_tags(manga.tags)
                          if t.casefold() in target_tags]
                if shared:
                    scored.append((len(shared), manga, shared))
        views = _views_map(s, [m.id for m in known])
        if scored:
            scored.sort(key=lambda row: (row[0], views.get(row[1].id, 0)),
                        reverse=True)
            chosen = scored[:limit]
            counts = _chapter_count_map(s, [m.id for _, m, _ in chosen])
            items = []
            for score, manga, shared in chosen:
                card = _card_from_manga(manga, library_ids, counts.get(manga.id, 0))
                card["shared_tags"] = shared
                card["score"] = score
                items.append(card)
            _attach_card_stats(s, items)
            return {"manga_id": manga_id, "basis": "tags", "items": items}
        # Fallback: most-viewed known manga, then source popular.
        known.sort(key=lambda m: (views.get(m.id, 0),
                                  m.added_at or datetime.min), reverse=True)
        counts = _chapter_count_map(s, [m.id for m in known[:limit]])
        items = [_card_from_manga(m, library_ids, counts.get(m.id, 0))
                 for m in known[:limit]]
        _attach_card_stats(s, items)
    if len(items) < limit:
        asq.drain_fetch_metas()
        try:
            raw_extra = asq.browse_ordered("views", limit=limit)
            metas = asq.drain_fetch_metas()
            for meta in metas:
                asq._record_meta(meta)
            if _should_ingest(metas):
                pipeline.ingest_catalog_items(raw_extra)
            extra = _home_items(raw_extra, library_ids)
        except asq.AsqError:
            extra = []
        seen = {i["id"] for i in items} | {manga_id}
        for raw in extra:
            if raw.get("id") and raw["id"] not in seen:
                raw = dict(raw)
                raw["known"] = False
                raw["chapters_count"] = None
                items.append(raw)
                seen.add(raw["id"])
            if len(items) >= limit:
                break
        with session_scope() as s:
            _attach_card_stats(s, [i for i in items if not i.get("known")])
    for card in items:
        card.setdefault("shared_tags", [])
        card.setdefault("score", 0)
    return {"manga_id": manga_id, "basis": "popular", "items": items[:limit]}


@app.get("/api/admin/stats")
def admin_stats(request: Request) -> dict:
    """Site counters for the admin (same is_admin rule as moderation)."""
    with session_scope() as s:
        _require_admin(s, request)

        def count(model, *where) -> int:
            query = select(func.count()).select_from(model)
            for clause in where:
                query = query.where(clause)
            return int(s.scalar(query) or 0)

        today = _today_utc()
        week_ago = today - timedelta(days=6)
        views_total = int(s.scalar(
            select(func.sum(models.MangaView.count))) or 0)
        views_today = int(s.scalar(
            select(func.sum(models.MangaView.count))
            .where(models.MangaView.day == today)) or 0)
        views_week = int(s.scalar(
            select(func.sum(models.MangaView.count))
            .where(models.MangaView.day >= week_ago)) or 0)
        rating_average = s.scalar(select(func.avg(models.Rating.score)))
        top_rows = list(s.execute(
            select(models.MangaView.manga_id,
                   func.sum(models.MangaView.count).label("views"))
            .group_by(models.MangaView.manga_id)
            .order_by(func.sum(models.MangaView.count).desc())
            .limit(5)
        ))
        top_manga = []
        for mid, views in top_rows:
            manga = s.get(models.Manga, mid)
            if manga is not None:
                top_manga.append({"id": mid, "title": manga.title,
                                  "title_ar": manga.title_ar,
                                  "views": int(views or 0)})
        # Readers + most-read works/chapters from per-account progress.
        week_start_dt = datetime.combine(week_ago, datetime.min.time())
        readers = int(s.scalar(
            select(func.count(func.distinct(models.UserProgress.user_id)))
            .where(models.UserProgress.read == True)) or 0)  # noqa: E712
        active_readers_week = int(s.scalar(
            select(func.count(func.distinct(models.UserProgress.user_id)))
            .where(models.UserProgress.last_read_at >= week_start_dt)) or 0)
        chapters_read_total = count(
            models.UserProgress, models.UserProgress.read == True)  # noqa: E712
        chapters_read_week = int(s.scalar(
            select(func.count()).select_from(models.UserProgress).where(
                models.UserProgress.read == True,  # noqa: E712
                models.UserProgress.last_read_at >= week_start_dt)) or 0)
        most_read_works = []
        for mid, reads in s.execute(
                select(models.UserProgress.manga_id,
                       func.count().label("reads"))
                .where(models.UserProgress.read == True)  # noqa: E712
                .group_by(models.UserProgress.manga_id)
                .order_by(func.count().desc()).limit(5)):
            manga = s.get(models.Manga, mid)
            if manga is not None:
                most_read_works.append({
                    "id": mid, "title": manga.title,
                    "title_ar": manga.title_ar, "reads": int(reads or 0)})
        most_read_chapters = []
        for cid, reads in s.execute(
                select(models.UserProgress.chapter_id,
                       func.count().label("reads"))
                .where(models.UserProgress.read == True)  # noqa: E712
                .group_by(models.UserProgress.chapter_id)
                .order_by(func.count().desc()).limit(5)):
            chapter = s.get(models.Chapter, cid)
            if chapter is None:
                continue
            manga = s.get(models.Manga, chapter.manga_id)
            most_read_chapters.append({
                "chapter_id": cid, "manga_id": chapter.manga_id,
                "number": chapter.number,
                "title": manga.title if manga else None,
                "title_ar": manga.title_ar if manga else None,
                "reads": int(reads or 0)})
        return {
            "users": count(models.User),
            "users_banned": count(models.User, models.User.is_banned == True),  # noqa: E712
            "users_email_verified": count(
                models.User, models.User.email.isnot(None)),
            "manga": count(models.Manga),
            "catalog_manga": count(
                models.Manga, models.Manga.catalog_only == True),  # noqa: E712
            "library_manga": count(
                models.Manga, models.Manga.catalog_only == False),  # noqa: E712
            "chapters": count(models.Chapter),
            "comments": count(models.Comment),
            "reports": count(models.CommentReport),
            "reports_pending": count(
                models.CommentReport, models.CommentReport.status == "pending"),
            "library_entries": count(models.UserManga),
            "favorites": count(models.UserManga,
                               models.UserManga.favorite == True),  # noqa: E712
            "ratings": count(models.Rating),
            "rating_average": round(float(rating_average), 2)
            if rating_average is not None else None,
            "views_total": views_total,
            "views_today": views_today,
            "views_week": views_week,
            "top_manga": top_manga,
            "readers": readers,
            "active_readers_week": active_readers_week,
            "chapters_read_total": chapters_read_total,
            "chapters_read_week": chapters_read_week,
            "most_read_works": most_read_works,
            "most_read_chapters": most_read_chapters,
            "reading_lists": count(models.ReadingList),
            "chapter_comments": count(
                models.Comment, models.Comment.chapter_id.isnot(None)),
        }


@app.post("/api/admin/catalog/warm")
def admin_catalog_warm(request: Request,
                       pages: int = Query(default=4, ge=1, le=12),
                       enrich: int = Query(default=8, ge=0, le=40)) -> dict:
    """Run one bounded catalog-warming chunk now (admin only)."""
    with session_scope() as s:
        _require_admin(s, request)
    return pipeline.catalog_warm_once(pages=pages, enrich=enrich)


_READING_READY: set[str] = set()


def _ensure_chapters_for_reading(manga_id: str) -> None:
    """Opening a work fetches its chapters directly — no library step.

    Catalog-only works have metadata but no chapter rows. The first reader
    to open one triggers the same import used when adding to a library,
    but WITHOUT creating a user-library entry: adding stays optional.
    Source failures are swallowed so the detail page still renders.
    """
    if manga_id in _READING_READY:
        return
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None or pipeline._manga_source(manga) != "asq":
            return
        has_chapters = s.scalar(
            select(func.count(models.Chapter.id))
            .where(models.Chapter.manga_id == manga_id)) or 0
        if has_chapters and not getattr(manga, "catalog_only", False):
            _READING_READY.add(manga_id)
            return
    try:
        asq.drain_fetch_metas()
        pipeline.add_to_library(manga_id, auto_translate=False)
        _READING_READY.add(manga_id)
        response_cache.invalidate(f"detail:{manga_id}")
    except Exception:  # noqa: BLE001 - detail must still render
        logger.warning("chapter hydrate failed for %s", manga_id, exc_info=True)


@app.get("/api/library/{manga_id}")
def get_library_manga(manga_id: str, request: Request) -> dict:
    _ensure_chapters_for_reading(manga_id)
    detail = _manga_detail(manga_id, request)  # 404s for unknown manga
    live_views = _record_view(manga_id)
    detail["views"] = live_views if live_views is not None else int(detail.get("views") or 0) + 1
    return detail


@app.patch("/api/library/{manga_id}")
def patch_library_manga(manga_id: str, body: UpdateMangaBody, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة")
        if body.auto_translate is not None:
            manga.auto_translate = body.auto_translate
            response_cache.invalidate(f"detail:{manga_id}")
        if body.status is not None or body.favorite is not None:
            entry = _ensure_user_entry(s, user.id, manga_id)
            if body.status is not None:
                if body.status not in ("reading", "completed", "plan_to_read"):
                    raise HTTPException(status_code=400, detail="حالة غير صالحة")
                entry.status = body.status
            if body.favorite is not None:
                entry.favorite = bool(body.favorite)
            entry.updated_at = models.utcnow()
    return _manga_detail(manga_id, request)


@app.delete("/api/library/{manga_id}")
def delete_library_manga(manga_id: str, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        entry = _user_entry(s, user.id, manga_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في مكتبتك")
        s.delete(entry)
    return {"ok": True}


@app.post("/api/library/{manga_id}/sync")
def sync_library_manga(manga_id: str, request: Request) -> dict:
    asq.drain_fetch_metas()
    try:
        result = pipeline.sync_manga(manga_id, initial=False)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except asq.AsqError as exc:
        with session_scope() as s:
            manga = s.get(models.Manga, manga_id)
            if manga is not None:
                manga.last_error = str(exc)[:500]
                manga.last_checked_at = models.utcnow()
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    response_cache.invalidate(f"detail:{manga_id}")
    detail = _manga_detail(manga_id, request)
    detail["sync_result"] = result
    detail.update(_cache_flags())
    return detail


@app.post("/api/library/{manga_id}/more")
def more_library_manga(manga_id: str, body: MoreBody, request: Request) -> dict:
    asq.drain_fetch_metas()
    try:
        result = pipeline.import_more_chapters(manga_id, body.count)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    response_cache.invalidate(f"detail:{manga_id}")
    detail = _manga_detail(manga_id, request)
    detail["sync_result"] = result
    detail.update(_cache_flags())
    return detail


@app.post("/api/library/{manga_id}/translate-untranslated")
def translate_untranslated(manga_id: str, body: BulkBody) -> dict:
    try:
        result = pipeline.bulk_translate(manga_id, body.limit, body.include_failed)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة") from exc
    return result


@app.post("/api/library/{manga_id}/rerender")
def rerender_library_manga(manga_id: str) -> dict:
    with session_scope() as s:
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة")
        chapters = list(
            s.scalars(
                select(models.Chapter).where(
                    models.Chapter.manga_id == manga_id,
                    models.Chapter.is_translated == True,  # noqa: E712
                    models.Chapter.language != "ar",
                )
            )
        )
        chapter_ids = [c.id for c in chapters]
    rerendered = 0
    skipped = 0
    chapters_done = 0
    for cid in chapter_ids:
        try:
            res = pipeline.rerender_chapter(cid)
        except Exception:  # noqa: BLE001
            logger.exception("rerender failed for chapter %s", cid)
            skipped += 1
            continue
        rerendered += int(res.get("rerendered") or 0)
        skipped += int(res.get("skipped") or 0)
        chapters_done += 1
    return {"chapters": chapters_done, "rerendered": rerendered, "skipped": skipped}


@app.get("/api/library/{manga_id}/glossary")
def get_glossary(manga_id: str) -> dict:
    try:
        entries = pipeline.get_glossary(manga_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة") from exc
    return {"entries": entries}


@app.put("/api/library/{manga_id}/glossary")
def put_glossary(manga_id: str, body: GlossaryBody) -> dict:
    if len(body.entries) > 500:
        raise HTTPException(status_code=400, detail="الحد الأقصى 500 مصطلح في القاموس")
    try:
        entries = pipeline.replace_glossary(manga_id, body.entries)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة") from exc
    return {"entries": entries}


@app.get("/api/chapters/{chapter_id}")
def get_chapter(chapter_id: int, request: Request) -> dict:
    return _chapter_detail(chapter_id, request)


@app.post("/api/chapters/{chapter_id}/translate")
def translate_chapter(chapter_id: int) -> dict:
    try:
        pipeline.enqueue_translation(chapter_id, priority=100)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _chapter_detail(chapter_id)


def _chapter_action(chapter_id: int, fn, *args) -> dict:
    try:
        fn(chapter_id, *args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _chapter_detail(chapter_id)


@app.post("/api/chapters/{chapter_id}/pause")
def pause_chapter(chapter_id: int) -> dict:
    return _chapter_action(chapter_id, pipeline.pause_chapter)


@app.post("/api/chapters/{chapter_id}/cancel")
def cancel_chapter(chapter_id: int) -> dict:
    return _chapter_action(chapter_id, pipeline.cancel_chapter)


@app.post("/api/chapters/{chapter_id}/resume")
def resume_chapter(chapter_id: int) -> dict:
    return _chapter_action(chapter_id, pipeline.resume_chapter)


@app.post("/api/chapters/{chapter_id}/ignore")
def ignore_chapter(chapter_id: int) -> dict:
    return _chapter_action(chapter_id, pipeline.ignore_chapter)


@app.post("/api/chapters/{chapter_id}/pages/{index}/retry")
def retry_chapter_page(chapter_id: int, index: int) -> dict:
    def _retry(cid: int, idx: int) -> None:
        try:
            pipeline.retry_page(cid, idx)
        except ValueError as exc:
            msg = str(exc)
            if msg == "chapter not found":
                raise ValueError("الفصل غير موجود") from exc
            raise

    return _chapter_action(chapter_id, _retry, index)


@app.post("/api/chapters/{chapter_id}/rerender")
def rerender_chapter(chapter_id: int) -> dict:
    try:
        result = pipeline.rerender_chapter(chapter_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الفصل غير موجود") from exc
    return result


@app.post("/api/chapters/{chapter_id}/download")
def download_chapter(chapter_id: int) -> dict:
    try:
        result = pipeline.download_chapter_offline(chapter_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الفصل غير موجود") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    detail = _chapter_detail(chapter_id)
    detail["download_result"] = result
    return detail


@app.get("/api/chapters/{chapter_id}/pages/{index}/layout")
def get_page_layout(chapter_id: int, index: int) -> dict:
    try:
        layout = pipeline.get_page_layout(chapter_id, index)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الصفحة غير موجودة") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    return {"layout": layout, "index": index, "chapter_id": chapter_id}


@app.put("/api/chapters/{chapter_id}/pages/{index}/layout")
def put_page_layout(chapter_id: int, index: int, body: LayoutBody) -> dict:
    try:
        result = pipeline.update_page_layout(chapter_id, index, body.blocks)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الصفحة غير موجودة") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    return {
        "layout": result["layout"],
        "drawn": result["drawn"],
        "rendered": True,
        "index": index,
        "chapter_id": chapter_id,
    }


@app.post("/api/chapters/{chapter_id}/progress")
def update_progress(chapter_id: int, body: ProgressBody, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        ch = s.get(models.Chapter, chapter_id)
        if ch is None:
            raise HTTPException(status_code=404, detail="الفصل غير موجود")
        pr = s.scalar(select(models.UserProgress).where(
            models.UserProgress.user_id == user.id,
            models.UserProgress.chapter_id == chapter_id))
        if pr is None:
            pr = models.UserProgress(user_id=user.id, chapter_id=chapter_id, manga_id=ch.manga_id)
            s.add(pr)
        pr.last_page = max(0, int(body.last_page))
        pr.last_read_at = models.utcnow()
        if body.read is not None:
            pr.read = bool(body.read)
            if pr.read:
                ch.is_new = False
        _ensure_user_entry(s, user.id, ch.manga_id)  # started reading => in my library
        s.flush()
        return _serialize_chapter(ch, progress=pr, has_user=True)


@app.get("/api/chapters/{chapter_id}/pages/{index}")
def get_chapter_page(chapter_id: int, index: int, request: Request,
                     src: str | None = None):
    try:
        # src=orig forces the untouched page even when an Arabic version exists.
        path, mime, is_ar = pipeline.page_file_for_serving(chapter_id, index, prefer_original=(src == "orig"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الصفحة غير موجودة") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    # Arabic pages never change: let the browser/Android WebView cache them.
    return _cached_file_response(request, path, mime,
                                 "private, max-age=604800, immutable")


_COVER_MEM: dict[str, bytes] = {}
_COVER_MEM_BYTES = 0
_COVER_MEM_MAX = 24 * 1024 * 1024
_COVER_MEM_LOCK = threading.Lock()


def _cover_mem_get(manga_id: str) -> bytes | None:
    with _COVER_MEM_LOCK:
        data = _COVER_MEM.pop(manga_id, None)
        if data is not None:
            _COVER_MEM[manga_id] = data  # LRU touch
        return data


def _cover_mem_put(manga_id: str, data: bytes) -> None:
    global _COVER_MEM_BYTES
    if not data or len(data) > 2 * 1024 * 1024:
        return
    with _COVER_MEM_LOCK:
        old = _COVER_MEM.pop(manga_id, None)
        if old:
            _COVER_MEM_BYTES -= len(old)
        _COVER_MEM[manga_id] = data
        _COVER_MEM_BYTES += len(data)
        while _COVER_MEM_BYTES > _COVER_MEM_MAX and _COVER_MEM:
            _k, _v = next(iter(_COVER_MEM.items()))
            del _COVER_MEM[_k]
            _COVER_MEM_BYTES -= len(_v)


@app.get("/api/covers/{manga_id}")
def get_cover(manga_id: str, request: Request):
    if not _is_valid_manga_id(manga_id):
        raise HTTPException(status_code=404, detail="not found")
    # Fast path: memory, then local disk — NO database round-trip.
    # (Every cover used to query Neon; dozens in parallel = heavy page.)
    mem = _cover_mem_get(manga_id)
    if mem:
        return _cached_bytes_response(
            request, mem, "image/jpeg",
            "public, max-age=31536000, immutable")
    _fast = COVERS_DIR / pipeline.cover_cache_name(manga_id)
    try:
        if _fast.exists() and _fast.stat().st_size > 0:
            _cover_mem_put(manga_id, _fast.read_bytes())
            return _cached_file_response(
                request, _fast, "image/jpeg",
                "public, max-age=31536000, immutable")
    except OSError:
        pass
    is_asq = asq.is_asq_id(manga_id)
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        cover_file = manga.cover_file if manga is not None else None
        cover_remote = manga.cover_remote if manga is not None else None
        in_library = manga is not None
    path = COVERS_DIR / cover_file if cover_file else None
    cache_path = COVERS_DIR / pipeline.cover_cache_name(manga_id)
    if path is not None and not path.exists():
        blobstore.restore_file(path)
    if path is None or not path.exists():
        if cache_path.exists() or blobstore.restore_file(cache_path):
            path = cache_path
        else:
            path = None
    if path is None and not cover_remote and not in_library:
        # Search results (not in library yet): look up the cover on demand.
        try:
            if is_asq:
                cover_remote = asq.get_manga(manga_id).get("cover_remote")
        except Exception:  # noqa: BLE001
            cover_remote = None
    if path is None and is_asq and cover_remote and not str(cover_remote).startswith("http"):
        # Library rows of the Arabic source store the manga page URL; resolve the og:image.
        try:
            cover_remote = asq.get_manga(manga_id).get("cover_remote")
        except Exception:  # noqa: BLE001
            cover_remote = None
    if path is None and cover_remote:
        try:
            asq.fetch_cover(cover_remote, cache_path)
            if cache_path.exists() and cache_path.stat().st_size > 0:
                blobstore.sync_file(cache_path)
            if in_library and cache_path.exists():
                with session_scope() as s:
                    manga = s.get(models.Manga, manga_id)
                    if manga is not None:
                        manga.cover_file = cache_path.name
            path = cache_path if cache_path.exists() else None
        except Exception:  # noqa: BLE001
            path = None
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="cover not found")
    try:
        _cover_mem_put(manga_id, path.read_bytes())
    except OSError:
        pass
    return _cached_file_response(request, path, "image/jpeg",
                                 "public, max-age=31536000, immutable")


@app.get("/api/settings")
def get_settings() -> dict:
    try:
        poll = float(pipeline.get_setting("poll_minutes", str(pipeline.POLL_INTERVAL_MINUTES)))
    except ValueError:
        poll = float(pipeline.POLL_INTERVAL_MINUTES)
    llm = pipeline.llm_config()
    return {
        "auto_translate_new": False,
        "poll_minutes": poll,
        "translation_provider": pipeline.translation_provider(),
        "arabic_font": pipeline.arabic_font_key(),
        "text_scale": pipeline.text_scale(),
        "min_font_size": pipeline.min_font_size(),
        "caption_style": pipeline.caption_style(),
        "llm_base_url": llm["base_url"],
        "llm_model": llm["model"],
        "llm_api_key_set": bool(llm["api_key"]),
        "fonts": available_fonts(),
        "storage_backend": "sqlite" if IS_SQLITE else "postgres",
        "blob_persistence": blobstore.enabled(),
        "cron_configured": bool(os.getenv("HIBR_CRON_TOKEN", "").strip()),
        "pin_required": bool(os.getenv("HIBR_ACCESS_PIN", "").strip()),
        "email_configured": mailer.email_configured(),
        "sources": [
            {"key": "asq", "label": "ترجمات عربية"},
        ],
    }


@app.put("/api/settings")
def put_settings(body: SettingsBody) -> dict:
    if body.auto_translate_new is not None:
        pipeline.set_setting("auto_translate_new", "1" if body.auto_translate_new else "0")
    if body.poll_minutes is not None:
        pipeline.set_setting("poll_minutes", str(max(2.0, float(body.poll_minutes))))
    if body.translation_provider is not None:
        provider = body.translation_provider.strip().lower()
        if provider not in ("google", "mymemory", "local", "llm"):
            raise HTTPException(status_code=400, detail="مزود الترجمة غير مدعوم")
        pipeline.set_setting("translation_provider", provider)
    if body.arabic_font is not None:
        key = body.arabic_font.strip()
        valid_keys = {f["key"] for f in available_fonts() if f.get("available")}
        if key and key not in valid_keys:
            raise HTTPException(status_code=400, detail="الخط المختار غير متاح على هذا الجهاز")
        pipeline.set_setting("arabic_font", key or DEFAULT_FONT_KEY)
    if body.text_scale is not None:
        try:
            scale = float(body.text_scale)
        except (TypeError, ValueError):
            scale = 1.0
        pipeline.set_setting("text_scale", str(max(0.75, min(1.3, round(scale, 2)))))
    if body.min_font_size is not None:
        pipeline.set_setting("min_font_size", str(max(6, min(24, int(body.min_font_size)))))
    if body.caption_style is not None:
        style = body.caption_style.strip().lower()
        if style not in ("box", "outline"):
            raise HTTPException(status_code=400, detail="نمط النصوص الخارجية غير مدعوم")
        pipeline.set_setting("caption_style", style)
    if body.llm_base_url is not None:
        pipeline.set_setting("llm_base_url", body.llm_base_url.strip()[:300] or "http://localhost:11434/v1")
    if body.llm_model is not None:
        pipeline.set_setting("llm_model", body.llm_model.strip()[:160])
    if body.llm_api_key is not None:
        pipeline.set_setting("llm_api_key", body.llm_api_key.strip()[:500])
    return get_settings()


@app.post("/api/llm/test")
def llm_test(body: LlmTestBody) -> dict:
    """Send one short line through the configured OpenAI-compatible provider."""
    saved = pipeline.llm_config()
    cfg = {
        "base_url": (body.base_url or saved["base_url"] or "").strip(),
        "model": (body.model or saved["model"] or "").strip(),
        "api_key": (body.api_key or "").strip() or saved["api_key"] or "",
    }
    if not cfg["base_url"] or not cfg["model"]:
        raise HTTPException(status_code=400, detail="أدخل عنوان الخدمة واسم النموذج أولًا")
    try:
        from . import translator as _tr
        out = _tr._llm_batch(["Good morning!"], "en", "ar", config=cfg)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    return {"ok": True, "sample": (out[0] if out else "")[:200]}


# ---------------------------------------------------------------------------
# Storage, backup/restore, auto-start
# ---------------------------------------------------------------------------

@app.get("/api/storage")
def get_storage() -> dict:
    return pipeline.storage_info()


@app.post("/api/storage/cleanup")
def cleanup_storage(body: CleanupBody) -> dict:
    result = pipeline.cleanup_originals(body.keep_recent)
    result["storage"] = pipeline.storage_info()
    return result


def _db_snapshot_bytes() -> bytes:
    tmpdir = tempfile.mkdtemp(prefix="hibr-backup-")
    dest_path = os.path.join(tmpdir, "hibr.db")
    src = sqlite3.connect(str(DB_PATH))
    dst = sqlite3.connect(dest_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    try:
        with open(dest_path, "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@app.get("/api/backup")
def backup_download():
    if not IS_SQLITE:
        raise HTTPException(
            status_code=400,
            detail="النسخ الاحتياطي المحلي متاح فقط عندما يعمل حِبْر بقاعدة SQLite المحلية (وليس PostgreSQL)",
        )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps({"app": "hibr", "created_at": _iso(models.utcnow()), "format": 1}, ensure_ascii=False))
        zf.writestr("hibr.db", _db_snapshot_bytes())
        if COVERS_DIR.exists():
            for f in COVERS_DIR.iterdir():
                if f.is_file():
                    zf.write(f, f"covers/{f.name}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    filename = f"hibr-backup-{stamp}.zip"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/backup/restore")
async def backup_restore(request: Request) -> dict:
    if not IS_SQLITE:
        raise HTTPException(
            status_code=400,
            detail="استعادة النسخ الاحتياطية المحلية متاحة فقط عندما يعمل حِبْر بقاعدة SQLite محلية",
        )
    data = await request.body()
    if not data or len(data) > 800 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="ملف النسخة الاحتياطية فارغ أو كبير جدًا")
    tmpdir = tempfile.mkdtemp(prefix="hibr-restore-")
    try:
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=400, detail="الملف ليس نسخة احتياطية صالحة (ZIP)") from exc
        with zf:
            names = zf.namelist()
            candidates = [n for n in names if n == "hibr.db" or n.endswith("/hibr.db")]
            if not candidates:
                raise HTTPException(status_code=400, detail="النسخة الاحتياطية لا تحتوي على قاعدة بيانات hibr.db")
            db_bytes = zf.read(candidates[0])
            if not db_bytes.startswith(b"SQLite format 3\x00"):
                raise HTTPException(status_code=400, detail="قاعدة البيانات داخل النسخة غير صالحة")
            tmp_db = os.path.join(tmpdir, "hibr.db")
            with open(tmp_db, "wb") as fh:
                fh.write(db_bytes)
            try:
                check = sqlite3.connect(tmp_db)
                try:
                    if str(check.execute("PRAGMA integrity_check").fetchone()[0]).lower() != "ok":
                        raise HTTPException(status_code=400, detail="قاعدة البيانات داخل النسخة تالفة")
                    tables = {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if not {"manga", "chapters"}.issubset(tables):
                        raise HTTPException(status_code=400, detail="النسخة لا تنتمي إلى تطبيق حِبْر")
                finally:
                    check.close()
            except sqlite3.DatabaseError as exc:
                raise HTTPException(status_code=400, detail="قاعدة البيانات داخل النسخة غير صالحة") from exc

            # Extract covers first (only plain image files, no paths).
            covers_tmp = os.path.join(tmpdir, "covers")
            os.makedirs(covers_tmp, exist_ok=True)
            for name in names:
                if name.startswith("covers/") and not name.endswith("/"):
                    base = os.path.basename(name)
                    if not base or base != name.split("/", 1)[1]:
                        continue
                    if not base.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                        continue
                    with open(os.path.join(covers_tmp, base), "wb") as fh:
                        fh.write(zf.read(name))

        # Swap the database: stop workers, dispose pooled connections, replace files.
        pipeline.stop_background()
        engine.dispose()
        for suffix in ("-wal", "-shm"):
            try:
                Path(str(DB_PATH) + suffix).unlink()
            except FileNotFoundError:
                pass
        os.replace(tmp_db, str(DB_PATH))
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        for f in Path(covers_tmp).iterdir():
            if f.is_file():
                shutil.copyfile(f, COVERS_DIR / f.name)
        engine.dispose()
        Base.metadata.create_all(engine)
        run_migrations()
        pipeline.start_background()
        return {"ok": True}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _autostart_command() -> str:
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        exe = pythonw
    return f'"{exe}" "{BASE_DIR / "run.py"}" --no-browser'


def _autostart_status() -> dict:
    if not sys.platform.startswith("win"):
        return {"supported": False, "enabled": False}
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ) as key:
            try:
                value, _ = winreg.QueryValueEx(key, "Hibr")
                return {"supported": True, "enabled": bool(value), "command": _autostart_command()}
            except FileNotFoundError:
                return {"supported": True, "enabled": False, "command": _autostart_command()}
    except OSError:
        return {"supported": False, "enabled": False}


@app.get("/api/autostart")
def get_autostart() -> dict:
    return _autostart_status()


@app.post("/api/autostart")
def set_autostart(body: AutostartBody) -> dict:
    if not sys.platform.startswith("win"):
        raise HTTPException(status_code=400, detail="التشغيل التلقائي مدعوم على ويندوز فقط")
    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            if body.enabled:
                winreg.SetValueEx(key, "Hibr", 0, winreg.REG_SZ, _autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "Hibr")
                except FileNotFoundError:
                    pass
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"تعذّر تحديث إعدادات التشغيل التلقائي: {exc}") from exc
    return _autostart_status()


@app.get("/api/notifications")
def get_notifications(request: Request, after_id: int = 0, limit: int = 20) -> dict:
    with session_scope() as s:
        user = _current_user(s, request)
        user_id = user.id if user else None
    return pipeline.list_notifications(after_id=after_id, limit=limit, user_id=user_id)


@app.post("/api/notifications/read")
def read_notifications(body: NotifyReadBody, request: Request) -> dict:
    with session_scope() as s:
        user = _current_user(s, request)
        user_id = user.id if user else None
    changed = pipeline.mark_notifications_read(ids=body.ids, mark_all=body.all, user_id=user_id)
    return {"ok": True, "changed": changed,
            **pipeline.list_notifications(limit=20, user_id=user_id)}


# ---------------------------------------------------------------------------
# Web Push subscriptions (VAPID keys live in the settings table; see push.py)
# ---------------------------------------------------------------------------

@app.get("/api/push/vapid-public-key")
def push_vapid_public_key() -> dict:
    public_key = push.vapid_public_key()
    return {"public_key": public_key, "configured": bool(public_key)}


@app.post("/api/push/subscribe")
def push_subscribe(body: PushSubscribeBody, request: Request) -> dict:
    endpoint = (body.endpoint or "").strip()
    p256dh = (body.keys.p256dh or "").strip()
    auth_key = (body.keys.auth or "").strip()
    with session_scope() as s:
        user = _require_user(s, request)
        error = push.validate_subscription(endpoint, p256dh, auth_key)
        if error:
            raise HTTPException(status_code=400, detail=error)
        row = s.scalar(select(models.PushSubscription).where(
            models.PushSubscription.endpoint == endpoint))
        if row is None:
            row = models.PushSubscription(
                user_id=user.id, endpoint=endpoint,
                p256dh=p256dh, auth=auth_key)
            s.add(row)
        else:
            # Same device re-subscribing: hand the row to the current
            # account and refresh its keys.
            row.user_id = user.id
            row.p256dh = p256dh
            row.auth = auth_key
        row.last_seen_at = models.utcnow()
        s.flush()
        count = s.scalar(select(func.count()).select_from(models.PushSubscription)
                         .where(models.PushSubscription.user_id == user.id)) or 0
    return {"ok": True, "subscribed": True, "count": int(count)}


@app.post("/api/push/unsubscribe")
def push_unsubscribe(body: PushUnsubscribeBody, request: Request) -> dict:
    endpoint = (body.endpoint or "").strip()
    with session_scope() as s:
        user = _require_user(s, request)
        if not endpoint:
            raise HTTPException(status_code=400,
                                detail="رابط اشتراك الإشعارات غير صالح")
        row = s.scalar(select(models.PushSubscription).where(
            models.PushSubscription.endpoint == endpoint,
            models.PushSubscription.user_id == user.id))
        removed = row is not None
        if row is not None:
            s.delete(row)
            s.flush()
        count = s.scalar(select(func.count()).select_from(models.PushSubscription)
                         .where(models.PushSubscription.user_id == user.id)) or 0
    return {"ok": True, "subscribed": False, "removed": removed,
            "count": int(count)}


@app.get("/api/push/status")
def push_status(request: Request, endpoint: str | None = None) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        count = s.scalar(select(func.count()).select_from(models.PushSubscription)
                         .where(models.PushSubscription.user_id == user.id)) or 0
        if endpoint:
            subscribed = s.scalar(
                select(models.PushSubscription.id).where(
                    models.PushSubscription.endpoint == endpoint.strip(),
                    models.PushSubscription.user_id == user.id)) is not None
        else:
            subscribed = int(count) > 0
    return {"subscribed": bool(subscribed), "count": int(count)}


# ---------------------------------------------------------------------------
# Profile, avatar, reading level
# ---------------------------------------------------------------------------

_AVATARS_DIR = DATA_DIR / "avatars"
_AVATAR_MAX_BYTES = 2 * 1024 * 1024
_AVATAR_TYPES = {  # magic bytes -> (extension, mime)
    b"\x89PNG\r\n\x1a\n": (".png", "image/png"),
    b"\xff\xd8\xff": (".jpg", "image/jpeg"),
}


def _detect_avatar(data: bytes) -> tuple[str, str] | None:
    for magic, kind in _AVATAR_TYPES.items():
        if data.startswith(magic):
            return kind
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return (".webp", "image/webp")
    return None


def _user_stats(session, user_id: int) -> dict:
    entries = list(session.scalars(
        select(models.UserManga).where(models.UserManga.user_id == user_id)))
    progress = list(session.scalars(
        select(models.UserProgress).where(models.UserProgress.user_id == user_id)))
    chapters_read = sum(1 for pr in progress if pr.read)
    pages_read = 0
    if progress:
        counts = {
            c.id: int(c.pages_count or 0)
            for c in session.scalars(select(models.Chapter).where(
                models.Chapter.id.in_([pr.chapter_id for pr in progress])))
        }
        for pr in progress:
            reached = int(pr.last_page or 0) + 1 if pr.last_read_at else 0
            if pr.read:
                reached = max(reached, counts.get(pr.chapter_id, 0))
            pages_read += reached
    comments = session.scalar(
        select(func.count()).select_from(models.Comment)
        .where(models.Comment.user_id == user_id)) or 0
    return {
        "library_count": len(entries),
        "favorites_count": sum(1 for e in entries if e.favorite),
        "completed_count": sum(1 for e in entries if e.status == "completed"),
        "reading_count": sum(1 for e in entries if e.status == "reading"),
        "chapters_read": chapters_read,
        "pages_read": pages_read,
        "comments_count": int(comments),
    }


WEEKLY_CHALLENGE_GOAL = 10  # chapters read within the current week


def _weekly_challenge(session, user_id: int) -> dict:
    """Chapters finished this week (Mon-Sun, UTC) vs the weekly goal."""
    today = _today_utc()
    week_start = today - timedelta(days=today.weekday())
    start_dt = datetime.combine(week_start, datetime.min.time())
    done = int(session.scalar(
        select(func.count()).select_from(models.UserProgress).where(
            models.UserProgress.user_id == user_id,
            models.UserProgress.read == True,  # noqa: E712
            models.UserProgress.last_read_at >= start_dt)) or 0)
    return {
        "goal": WEEKLY_CHALLENGE_GOAL,
        "done": done,
        "remaining": max(0, WEEKLY_CHALLENGE_GOAL - done),
        "completed": done >= WEEKLY_CHALLENGE_GOAL,
        "progress_pct": min(100, round(100 * done / WEEKLY_CHALLENGE_GOAL)),
        "week_start": week_start.isoformat(),
        "week_end": (week_start + timedelta(days=6)).isoformat(),
    }


def _achievement_badges(stats: dict, challenge: dict) -> list[dict]:
    """Earned/locked badges computed from existing stats (no extra table)."""
    def badge(bid, icon, title, desc, earned):
        return {"id": bid, "icon": icon, "title": title,
                "description": desc, "earned": bool(earned)}
    read = stats.get("chapters_read", 0)
    return [
        badge("first_chapter", "🌱", "أول فصل", "أنهيت أول فصل لك", read >= 1),
        badge("read_10", "📖", "قارئ ناشئ", "أنهيت 10 فصول", read >= 10),
        badge("read_50", "🔥", "شغوف", "أنهيت 50 فصلًا", read >= 50),
        badge("read_100", "⚔️", "مئة فصل", "أنهيت 100 فصل", read >= 100),
        badge("read_500", "💎", "عاشق المانغا", "أنهيت 500 فصل", read >= 500),
        badge("library_5", "📚", "مكتبة صغيرة", "5 أعمال في مكتبتك",
              stats.get("library_count", 0) >= 5),
        badge("library_20", "🏛️", "مكتبة كبيرة", "20 عملًا في مكتبتك",
              stats.get("library_count", 0) >= 20),
        badge("favorites_5", "★", "ذوق رفيع", "5 أعمال في المفضلة",
              stats.get("favorites_count", 0) >= 5),
        badge("completed_1", "🏆", "أنهيت عملًا", "أكملت عملًا واحدًا",
              stats.get("completed_count", 0) >= 1),
        badge("comment_1", "💬", "أول تعليق", "كتبت أول تعليق",
              stats.get("comments_count", 0) >= 1),
        badge("comment_10", "🗣️", "صوت المجتمع", "كتبت 10 تعليقات",
              stats.get("comments_count", 0) >= 10),
        badge("weekly_challenge", "🎯", "بطل الأسبوع",
              f"أكملت تحدي الأسبوع ({WEEKLY_CHALLENGE_GOAL} فصول)",
              challenge.get("completed")),
    ]


def _profile_payload(session, user: models.User) -> dict:
    stats = _user_stats(session, user.id)
    challenge = _weekly_challenge(session, user.id)
    return {"user": _serialize_user(session, user), "stats": stats,
            "level": auth.reading_level(stats["chapters_read"]),
            "challenge": challenge,
            "badges": _achievement_badges(stats, challenge)}


@app.get("/api/me/profile")
def my_profile(request: Request) -> dict:
    with session_scope() as s:
        return _profile_payload(s, _require_user(s, request))


@app.patch("/api/me/profile")
def patch_my_profile(body: ProfileBody, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        if body.notify_email is not None:
            user.notify_email = bool(body.notify_email)
        s.flush()
        return _profile_payload(s, user)


@app.post("/api/me/email")
def set_my_email(body: EmailBody, request: Request) -> dict:
    """Add/change email. No verification code is required or sent."""
    try:
        email = auth.validate_email(body.email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with session_scope() as s:
        user = _require_user(s, request)
        other = s.scalar(select(models.User).where(
            models.User.email == email, models.User.id != user.id))
        if other is not None:
            raise HTTPException(status_code=409, detail="هذا البريد مسجل لحساب آخر")
        user.email = email
        user.email_verified = True
        s.flush()
        verification = {"sent": False, "required": False, "email": email}
        return {"user": _serialize_user(s, user), "email_verification": verification}


@app.post("/api/me/avatar")
async def upload_avatar(request: Request, file: UploadFile = File(...)) -> dict:
    data = await file.read(_AVATAR_MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="الملف فارغ")
    if len(data) > _AVATAR_MAX_BYTES:
        raise HTTPException(status_code=400, detail="الصورة أكبر من 2 ميغابايت")
    kind = _detect_avatar(data)
    if kind is None:
        raise HTTPException(status_code=400, detail="اختر صورة PNG أو JPG أو WebP")
    ext, _mime = kind
    with session_scope() as s:
        user = _require_user(s, request)
        old_file = user.avatar_file
        import secrets as _secrets
        filename = f"{user.id}-{_secrets.token_hex(4)}{ext}"
        _AVATARS_DIR.mkdir(parents=True, exist_ok=True)
        path = _AVATARS_DIR / filename
        path.write_bytes(data)
        user.avatar_file = filename
        s.flush()
        payload = _profile_payload(s, user)
    blobstore.sync_file(path)
    if old_file and old_file != filename:
        old_path = _AVATARS_DIR / old_file
        try:
            old_path.unlink(missing_ok=True)
        except OSError:
            pass
        blobstore.delete_path(old_path)
    return payload


@app.delete("/api/me/avatar")
def delete_avatar(request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        old_file = user.avatar_file
        user.avatar_file = None
        s.flush()
        payload = _profile_payload(s, user)
    if old_file:
        old_path = _AVATARS_DIR / old_file
        try:
            old_path.unlink(missing_ok=True)
        except OSError:
            pass
        blobstore.delete_path(old_path)
    return payload


@app.get("/api/users/{user_id}/avatar")
def get_avatar(user_id: int, request: Request):
    with session_scope() as s:
        user = s.get(models.User, user_id)
        filename = user.avatar_file if user else None
    if not filename:
        raise HTTPException(status_code=404, detail="لا توجد صورة شخصية")
    path = _AVATARS_DIR / Path(filename).name
    if not path.exists():
        blobstore.restore_file(path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="لا توجد صورة شخصية")
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(
        path.suffix.lower(), "application/octet-stream")
    return _cached_file_response(request, path, mime,
                                 "public, max-age=86400")


# ---------------------------------------------------------------------------
# Custom reading lists (shareable by token link)
# ---------------------------------------------------------------------------

_LIST_TITLE_MAX = 80
_LIST_DESC_MAX = 500
_LISTS_PER_USER_MAX = 50
_LIST_ITEMS_MAX = 500


def _list_card(manga: models.Manga) -> dict:
    """Light manga card for list views (source name never exposed)."""
    brief = _serialize_manga_brief(manga)
    brief.pop("source", None)
    return brief


def _serialize_list(session, lst: models.ReadingList,
                    with_items: bool = True) -> dict:
    owner = session.get(models.User, lst.user_id)
    data = {
        "id": lst.id,
        "title": lst.title,
        "description": lst.description or "",
        "is_public": bool(lst.is_public),
        "share_token": lst.share_token,
        "share_path": f"#/list/{lst.share_token}",
        "owner": {"id": owner.id if owner else None,
                  "username": owner.username if owner else "قارئ",
                  "avatar_url": _avatar_url(owner) if owner else None},
        "created_at": _iso(lst.created_at),
        "updated_at": _iso(lst.updated_at),
    }
    rows = list(session.scalars(
        select(models.ReadingListItem)
        .where(models.ReadingListItem.list_id == lst.id)
        .order_by(models.ReadingListItem.id)))
    data["items_count"] = len(rows)
    if with_items:
        items = []
        for row in rows:
            manga = session.get(models.Manga, row.manga_id)
            if manga is not None:
                items.append(_list_card(manga))
        data["items"] = items
    return data


def _own_list(session, user: models.User, list_id: int) -> models.ReadingList:
    lst = session.get(models.ReadingList, list_id)
    if lst is None or lst.user_id != user.id:
        raise HTTPException(status_code=404, detail="القائمة غير موجودة")
    return lst


def _clean_list_title(raw: str | None) -> str:
    title = (raw or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="اكتب اسمًا للقائمة")
    if len(title) > _LIST_TITLE_MAX:
        raise HTTPException(status_code=400,
                            detail=f"اسم القائمة أطول من {_LIST_TITLE_MAX} حرفًا")
    return title


def _clean_list_desc(raw: str | None) -> str | None:
    desc = (raw or "").strip() or None
    if desc and len(desc) > _LIST_DESC_MAX:
        raise HTTPException(status_code=400,
                            detail=f"وصف القائمة أطول من {_LIST_DESC_MAX} حرف")
    return desc


@app.get("/api/me/lists")
def my_lists(request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        rows = list(s.scalars(
            select(models.ReadingList)
            .where(models.ReadingList.user_id == user.id)
            .order_by(models.ReadingList.id.desc())))
        return {"items": [_serialize_list(s, lst) for lst in rows]}


@app.post("/api/me/lists")
def create_list(body: ReadingListBody, request: Request) -> dict:
    import secrets as _secrets
    title = _clean_list_title(body.title)
    desc = _clean_list_desc(body.description)
    with session_scope() as s:
        user = _require_user(s, request)
        if user.is_banned:
            raise HTTPException(status_code=403, detail=auth.BANNED_MESSAGE)
        total = s.scalar(select(func.count()).select_from(models.ReadingList)
                         .where(models.ReadingList.user_id == user.id)) or 0
        if total >= _LISTS_PER_USER_MAX:
            raise HTTPException(status_code=400,
                                detail=f"الحد الأقصى {_LISTS_PER_USER_MAX} قائمة")
        lst = models.ReadingList(
            user_id=user.id, title=title, description=desc,
            is_public=bool(body.is_public),
            share_token=_secrets.token_urlsafe(18))
        s.add(lst)
        s.flush()
        return _serialize_list(s, lst)


@app.patch("/api/me/lists/{list_id}")
def patch_list(list_id: int, body: ReadingListPatchBody,
               request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        lst = _own_list(s, user, list_id)
        if body.title is not None:
            lst.title = _clean_list_title(body.title)
        if body.description is not None:
            lst.description = _clean_list_desc(body.description)
        if body.is_public is not None:
            lst.is_public = bool(body.is_public)
        lst.updated_at = models.utcnow()
        s.flush()
        return _serialize_list(s, lst)


@app.delete("/api/me/lists/{list_id}")
def delete_list(list_id: int, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        lst = _own_list(s, user, list_id)
        s.execute(models.ReadingListItem.__table__.delete().where(
            models.ReadingListItem.list_id == lst.id))
        s.delete(lst)
    return {"ok": True}


@app.post("/api/me/lists/{list_id}/items")
def add_list_item(list_id: int, body: ReadingListItemBody,
                  request: Request) -> dict:
    manga_id = (body.manga_id or "").strip()
    with session_scope() as s:
        user = _require_user(s, request)
        lst = _own_list(s, user, list_id)
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة")
        existing = s.scalar(select(models.ReadingListItem).where(
            models.ReadingListItem.list_id == lst.id,
            models.ReadingListItem.manga_id == manga_id))
        if existing is None:
            total = s.scalar(
                select(func.count()).select_from(models.ReadingListItem)
                .where(models.ReadingListItem.list_id == lst.id)) or 0
            if total >= _LIST_ITEMS_MAX:
                raise HTTPException(
                    status_code=400,
                    detail=f"القائمة ممتلئة (الحد {_LIST_ITEMS_MAX} عملًا)")
            s.add(models.ReadingListItem(list_id=lst.id, manga_id=manga_id))
            lst.updated_at = models.utcnow()
            s.flush()
        return _serialize_list(s, lst)


@app.delete("/api/me/lists/{list_id}/items/{manga_id}")
def remove_list_item(list_id: int, manga_id: str, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        lst = _own_list(s, user, list_id)
        row = s.scalar(select(models.ReadingListItem).where(
            models.ReadingListItem.list_id == lst.id,
            models.ReadingListItem.manga_id == manga_id))
        if row is not None:
            s.delete(row)
            lst.updated_at = models.utcnow()
            s.flush()
        return _serialize_list(s, lst)


@app.get("/api/lists/{share_token}")
def public_list(share_token: str, request: Request) -> dict:
    """Shared list view: public lists for anyone, private only for owner."""
    with session_scope() as s:
        lst = s.scalar(select(models.ReadingList).where(
            models.ReadingList.share_token == share_token))
        if lst is None:
            raise HTTPException(status_code=404, detail="القائمة غير موجودة")
        viewer = _current_user(s, request)
        is_owner = bool(viewer and viewer.id == lst.user_id)
        if not lst.is_public and not is_owner:
            raise HTTPException(status_code=404, detail="القائمة غير موجودة")
        data = _serialize_list(s, lst)
        data["is_owner"] = is_owner
        return data


# ---------------------------------------------------------------------------
# Comments (per manga, optionally per chapter; same moderation for both)
# ---------------------------------------------------------------------------

_COMMENT_MAX_LEN = 1000
_COMMENT_RATE_LIMIT = 5  # per minute per account


def _serialize_comment(session, comment: models.Comment,
                       viewer: models.User | None) -> dict:
    author = session.get(models.User, comment.user_id)
    viewer_id = viewer.id if viewer else None
    viewer_is_admin = auth.is_admin(session, viewer)
    chapters_read = session.scalar(
        select(func.count()).select_from(models.UserProgress).where(
            models.UserProgress.user_id == comment.user_id,
            models.UserProgress.read == True)) or 0  # noqa: E712
    level = auth.reading_level(int(chapters_read))
    chapter = (session.get(models.Chapter, comment.chapter_id)
               if comment.chapter_id else None)
    return {
        "id": comment.id,
        "manga_id": comment.manga_id,
        "chapter_id": comment.chapter_id,
        "chapter_number": chapter.number if chapter else None,
        # Plain text only; the frontend renders it as a text node (no HTML).
        "body": comment.body,
        "created_at": _iso(comment.created_at),
        "mine": viewer_id is not None and viewer_id == comment.user_id,
        "can_delete": bool(viewer_id is not None
                           and (viewer_id == comment.user_id or viewer_is_admin)),
        "can_report": bool(viewer_id is not None and viewer_id != comment.user_id),
        "user": {
            "id": author.id if author else None,
            "username": author.username if author else "قارئ",
            "avatar_url": _avatar_url(author) if author else None,
            "level_title": level["title"],
            "level_icon": level["icon"],
            "is_admin": auth.is_admin(session, author),
            "is_banned": bool(author.is_banned) if author else False,
        },
    }


@app.get("/api/manga/{manga_id}/comments")
def list_comments(manga_id: str, request: Request,
                  chapter_id: int | None = None,
                  limit: int = Query(default=30, ge=1, le=100),
                  offset: int = Query(default=0, ge=0)) -> dict:
    with session_scope() as s:
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة")
        viewer = _current_user(s, request)
        query = select(models.Comment).where(models.Comment.manga_id == manga_id)
        if chapter_id is not None:
            query = query.where(models.Comment.chapter_id == chapter_id)
        total = s.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = list(s.scalars(query.order_by(models.Comment.id.desc())
                              .limit(limit).offset(offset)))
        return {"items": [_serialize_comment(s, c, viewer) for c in rows],
                "total": int(total), "limit": limit, "offset": offset}


@app.post("/api/manga/{manga_id}/comments")
def post_comment(manga_id: str, body: CommentBody, request: Request) -> dict:
    text = (body.body or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="اكتب تعليقًا أولًا")
    if len(text) > _COMMENT_MAX_LEN:
        raise HTTPException(status_code=400,
                            detail=f"التعليق أطول من {_COMMENT_MAX_LEN} حرف")
    with session_scope() as s:
        user = _require_user(s, request)
        if user.is_banned:
            raise HTTPException(status_code=403, detail=auth.BANNED_MESSAGE)
        if s.get(models.Manga, manga_id) is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة")
        if body.chapter_id is not None:
            ch = s.get(models.Chapter, body.chapter_id)
            if ch is None or ch.manga_id != manga_id:
                raise HTTPException(status_code=400, detail="الفصل لا ينتمي لهذه المانغا")
        from datetime import timedelta as _td
        recent = s.scalar(
            select(func.count()).select_from(models.Comment).where(
                models.Comment.user_id == user.id,
                models.Comment.created_at > models.utcnow() - _td(minutes=1))) or 0
        if recent >= _COMMENT_RATE_LIMIT:
            raise HTTPException(status_code=429, detail="تعليقات كثيرة بسرعة، انتظر دقيقة")
        comment = models.Comment(user_id=user.id, manga_id=manga_id,
                                 chapter_id=body.chapter_id, body=text)
        s.add(comment)
        s.flush()
        return _serialize_comment(s, comment, user)


@app.delete("/api/comments/{comment_id}")
def delete_comment(comment_id: int, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        comment = s.get(models.Comment, comment_id)
        if comment is None:
            raise HTTPException(status_code=404, detail="التعليق غير موجود")
        if comment.user_id != user.id and not auth.is_admin(s, user):
            raise HTTPException(status_code=403, detail="يمكنك حذف تعليقاتك فقط")
        s.delete(comment)  # reports on it cascade away with it
    return {"ok": True}


# ---------------------------------------------------------------------------
# Comment reports + admin moderation (ban/unban, report queue)
# Admin = HIBR_ADMIN_USERNAME (case-insensitive) or the first account.
# ---------------------------------------------------------------------------

_REPORT_REASON_MAX_LEN = 500


@app.post("/api/comments/{comment_id}/report")
def report_comment(comment_id: int, request: Request,
                   body: Optional[ReportBody] = None) -> dict:
    reason = ((body.reason if body else None) or "").strip() or None
    if reason and len(reason) > _REPORT_REASON_MAX_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"سبب الإبلاغ أطول من {_REPORT_REASON_MAX_LEN} حرف")
    with session_scope() as s:
        user = _require_user(s, request)
        if user.is_banned:
            raise HTTPException(status_code=403, detail=auth.BANNED_MESSAGE)
        comment = s.get(models.Comment, comment_id)
        if comment is None:
            raise HTTPException(status_code=404, detail="التعليق غير موجود")
        if comment.user_id == user.id:
            raise HTTPException(status_code=400,
                                detail="لا يمكنك الإبلاغ عن تعليقك أنت")
        existing = s.scalar(select(models.CommentReport).where(
            models.CommentReport.comment_id == comment_id,
            models.CommentReport.reporter_id == user.id))
        if existing is not None:
            return {"ok": True, "already_reported": True,
                    "report_id": existing.id, "status": existing.status}
        report = models.CommentReport(comment_id=comment_id,
                                      reporter_id=user.id, reason=reason)
        s.add(report)
        try:
            s.flush()
        except IntegrityError:  # concurrent duplicate report
            s.rollback()
            existing = s.scalar(select(models.CommentReport).where(
                models.CommentReport.comment_id == comment_id,
                models.CommentReport.reporter_id == user.id))
            return {"ok": True, "already_reported": True,
                    "report_id": existing.id if existing else None,
                    "status": existing.status if existing else "pending"}
        return {"ok": True, "already_reported": False,
                "report_id": report.id, "status": report.status}


def _serialize_report(session, report: models.CommentReport) -> dict:
    comment = session.get(models.Comment, report.comment_id)
    author = session.get(models.User, comment.user_id) if comment else None
    reporter = session.get(models.User, report.reporter_id)
    manga = session.get(models.Manga, comment.manga_id) if comment else None
    return {
        "id": report.id,
        "reason": report.reason,
        "status": report.status,
        "created_at": _iso(report.created_at),
        "reporter": {
            "id": reporter.id if reporter else None,
            "username": reporter.username if reporter else "قارئ",
            "avatar_url": _avatar_url(reporter) if reporter else None,
        },
        "comment": {
            "id": comment.id if comment else None,
            "body": comment.body if comment else "",
            "manga_id": comment.manga_id if comment else None,
            "manga_title": manga.title if manga else None,
            "chapter_id": comment.chapter_id if comment else None,
            "created_at": _iso(comment.created_at) if comment else None,
            "author": {
                "id": author.id if author else None,
                "username": author.username if author else "قارئ",
                "avatar_url": _avatar_url(author) if author else None,
                "is_admin": auth.is_admin(session, author),
                "is_banned": bool(author.is_banned) if author else False,
            },
        },
    }


@app.get("/api/admin/reports")
def admin_reports(request: Request,
                  status: str = Query(default="pending")) -> dict:
    if status not in ("pending", "dismissed", "all"):
        raise HTTPException(status_code=400, detail="حالة بلاغات غير معروفة")
    with session_scope() as s:
        _require_admin(s, request)
        query = select(models.CommentReport)
        if status != "all":
            query = query.where(models.CommentReport.status == status)
        total = s.scalar(
            select(func.count()).select_from(query.subquery())) or 0
        rows = list(s.scalars(query.order_by(models.CommentReport.id.desc())
                              .limit(100)))
        return {"items": [_serialize_report(s, r) for r in rows],
                "total": int(total), "status": status}


@app.post("/api/admin/reports/{report_id}/resolve")
def admin_resolve_report(report_id: int, request: Request,
                         body: Optional[ResolveReportBody] = None) -> dict:
    action = ((body.action if body else None) or "dismiss").strip().lower()
    action = action.replace("-", "_")
    if action == "delete":
        action = "delete_comment"
    if action not in ("dismiss", "delete_comment"):
        raise HTTPException(
            status_code=400,
            detail="إجراء غير معروف: dismiss أو delete_comment")
    with session_scope() as s:
        admin = _require_admin(s, request)
        report = s.get(models.CommentReport, report_id)
        if report is None:
            raise HTTPException(status_code=404, detail="البلاغ غير موجود")
        if report.status != "pending":
            raise HTTPException(status_code=409,
                                detail="هذا البلاغ عولج من قبل")
        comment_id = report.comment_id
        if action == "dismiss":
            report.status = "dismissed"
            report.resolution = "dismissed"
            report.resolved_at = models.utcnow()
            report.resolved_by_id = admin.id
            s.flush()
            return {"ok": True, "action": action, "report_id": report_id,
                    "comment_id": comment_id, "comment_deleted": False}
        comment = s.get(models.Comment, comment_id)
        if comment is not None:
            s.delete(comment)  # cascades to all reports on this comment
        return {"ok": True, "action": action, "report_id": report_id,
                "comment_id": comment_id, "comment_deleted": True}


def _ban_payload(user: models.User) -> dict:
    return {"id": user.id, "username": user.username,
            "is_banned": bool(user.is_banned),
            "banned_at": _iso(user.banned_at),
            "ban_reason": user.ban_reason}


@app.post("/api/admin/users/{user_id}/ban")
def admin_ban_user(user_id: int, request: Request,
                   body: Optional[BanBody] = None) -> dict:
    reason = ((body.reason if body else None) or "").strip() or None
    if reason and len(reason) > _REPORT_REASON_MAX_LEN:
        raise HTTPException(
            status_code=400,
            detail=f"سبب الحظر أطول من {_REPORT_REASON_MAX_LEN} حرف")
    with session_scope() as s:
        admin = _require_admin(s, request)
        target = s.get(models.User, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="المستخدم غير موجود")
        if target.id == admin.id:
            raise HTTPException(status_code=400,
                                detail="لا يمكنك حظر نفسك")
        if auth.is_admin(s, target):
            raise HTTPException(status_code=403,
                                detail="لا يمكن حظر مدير موقع آخر")
        already = bool(target.is_banned)
        target.is_banned = True
        target.banned_at = models.utcnow()
        target.ban_reason = reason
        auth.revoke_all_sessions(s, target.id)  # existing sessions die now
        s.flush()
        return {"ok": True, "already_banned": already,
                "user": _ban_payload(target)}


@app.post("/api/admin/users/{user_id}/unban")
def admin_unban_user(user_id: int, request: Request,
                     body: Optional[BanBody] = None) -> dict:
    with session_scope() as s:
        _require_admin(s, request)
        target = s.get(models.User, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="المستخدم غير موجود")
        was_banned = bool(target.is_banned)
        target.is_banned = False
        target.banned_at = None
        target.ban_reason = None
        s.flush()
        return {"ok": True, "was_banned": was_banned,
                "user": _ban_payload(target)}


@app.api_route("/api/cron/poll", methods=["GET", "POST"])
def cron_poll(request: Request, token: str = Query(default="")) -> dict:
    """External scheduler hook (GitHub Actions / cron-job.org). Protected by HIBR_CRON_TOKEN."""
    expected = os.getenv("HIBR_CRON_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=404, detail="المزامنة الخارجية غير مفعّلة على الخادم")
    supplied = token or request.headers.get("x-hibr-cron-token") or ""
    if not supplied or not hmac.compare_digest(supplied.strip(), expected):
        raise HTTPException(status_code=401, detail="رمز المزامنة غير صحيح")
    result = pipeline.cron_poll()
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# Static info pages (about / privacy / dmca / contact) — Arabic, dark,
# brand-consistent, inline CSS only (no extra assets to load).
# ---------------------------------------------------------------------------

_CONTACT_EMAIL = "hibr.manga@gmail.com"

_INFO_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#171410;color:#f4ede0;line-height:1.9;
 font-family:"IBM Plex Sans Arabic","Segoe UI",Tahoma,Arial,sans-serif}
a{color:#e8a08c;text-decoration:none}
a:hover{text-decoration:underline}
header{border-bottom:3px solid #c4452d;background:#1b1916}
.wrap{max-width:820px;margin:0 auto;padding:0 20px}
.bar{display:flex;align-items:center;gap:14px;padding:16px 0;flex-wrap:wrap}
.mark{width:44px;height:44px;border-radius:11px;background:#c4452d;color:#fff7ec;
 display:inline-flex;align-items:center;justify-content:center;
 font-size:30px;font-weight:700;line-height:1}
.brand{color:#f4ede0;font-size:26px;font-weight:700}
.brand small{display:block;font-size:13px;color:#c9bda6;font-weight:400}
nav{margin-inline-start:auto;display:flex;gap:16px;flex-wrap:wrap;font-size:15px}
nav a{color:#f4ede0}
main{padding:36px 0 8px}
h1{font-size:32px;margin:0 0 8px}
h2{font-size:21px;margin:30px 0 6px;color:#fff7ec}
p,li{color:#e6dcc8}
.muted{color:#c9bda6}
.card{background:#211c17;border:1px solid #3a352e;border-radius:14px;
 padding:18px 22px;margin:18px 0}
.mail{direction:ltr;unicode-bidi:embed;font-weight:700}
footer{border-top:1px solid #3a352e;margin-top:44px;padding:22px 0 34px;
 color:#c9bda6;font-size:14px}
footer nav{margin:0 0 10px}
"""

_INFO_NAV = (
    '<nav><a href="/">الرئيسية</a><a href="/about">من نحن</a>'
    '<a href="/privacy">سياسة الخصوصية</a><a href="/dmca">حقوق النشر</a>'
    '<a href="/contact">اتصل بنا</a></nav>'
)


def _info_page(title: str, heading: str, body: str, status_code: int = 200,
               cache_control: str = "public, max-age=3600") -> Response:
    page = f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="theme-color" content="#1b1916" />
<meta name="description" content="{_html.escape(title)} — حِبْر، مكتبتك من المانغا العربية." />
<link rel="icon" type="image/svg+xml" href="/favicon.svg" />
<title>{_html.escape(title)} — حِبْر</title>
<style>{_INFO_CSS}</style>
</head>
<body>
<header><div class="wrap bar">
<a href="/" class="mark" aria-label="حِبْر — الرئيسية">ح</a>
<a href="/" class="brand">حِبْر<small>مكتبتك من المانغا</small></a>
{_INFO_NAV}
</div></header>
<main class="wrap">
<h1>{_html.escape(heading)}</h1>
{body}
</main>
<footer><div class="wrap">
{_INFO_NAV}
<p>حِبْر قارئ مانغا عربي خفيف. كل الأعمال والترجمات مملوكة لأصحابها
وفرق ترجمتها، ولا يدّعي حِبْر ملكيتها.</p>
</div></footer>
</body>
</html>"""
    return Response(content=page, status_code=status_code,
                    media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": cache_control})


@app.get("/about", include_in_schema=False)
def about_page():
    return _info_page("من نحن", "من نحن", """
<p>«حِبْر» مكتبة وقارئ مانغا بالعربية، خفيف وسريع: تتصفح الأعمال
الأكثر شعبية وأحدث الفصول، وتضيف ما يعجبك إلى مكتبتك، وتكمل القراءة
من حيث توقفت، على الهاتف والحاسوب.</p>
<h2>ماذا يقدم حِبْر؟</h2>
<ul>
<li>تصفح وبحث بالعربية، واكتشاف حسب التصنيف والحالة والسنة.</li>
<li>حساب قارئ: مكتبة شخصية، مفضلة، تقدم قراءة وسجلّ، وإشعارات
عند نزول فصول جديدة.</li>
<li>تقييمات وتعليقات القرّاء، وتصنيفات يومية وأسبوعية للأكثر قراءة.</li>
<li>تجربة خفيفة تعمل كتطبيق ويب قابل للتثبيت على جهازك.</li>
</ul>
<h2>عن المحتوى</h2>
<p>الفصول والترجمات المعروضة من عمل أصحابها وفرق الترجمة العربية،
ولا يدّعي حِبْر ملكية أي عمل أو ترجمة. إن كنت صاحب حق وتريد إزالة
محتوى، راجع صفحة <a href="/dmca">حقوق النشر</a>.</p>
<p class="muted">للتواصل: <a class="mail" href="mailto:{email}">{email}</a></p>
""".format(email=_CONTACT_EMAIL))


@app.get("/privacy", include_in_schema=False)
def privacy_page():
    return _info_page("سياسة الخصوصية", "سياسة الخصوصية", """
<p class="muted">توضح هذه الصفحة ببساطة ما الذي يخزّنه حِبْر ولماذا.
لا نبيع بياناتك ولا نستخدمها للإعلانات.</p>
<h2>ما الذي نخزّنه؟</h2>
<ul>
<li><strong>حسابك:</strong> اسم المستخدم، وكلمة المرور محفوظة مجزأة
(hashed) فقط، وبريدك الإلكتروني إن أضفته (اختياري، لاسترجاع
كلمة المرور وإشعارات الفصول الجديدة إن فعّلتها).</li>
<li><strong>مكتبتك وقراءتك:</strong> الأعمال التي تضيفها، وحالتها
ومفضلتك، وتقدم قراءتك وسجلّها، حتى تكمل من حيث توقفت على أي جهاز.</li>
<li><strong>تفاعلك:</strong> تعليقاتك وتقييماتك بالنجوم، وهي ظاهرة
للزوار باسم المستخدم.</li>
<li><strong>عدادات مشاهدة مجمعة:</strong> نعدّ مرات فتح صفحة كل عمل
في اليوم كرقم إجمالي لعمل التصنيفات، دون ربطها بحسابك أو جهازك.</li>
<li><strong>على جهازك:</strong> إعدادات العرض وجلسة الدخول وفصول
حفظتها للقراءة دون اتصال، في تخزين متصفحك المحلي.</li>
</ul>
<h2>ما الذي لا نفعله؟</h2>
<ul>
<li>لا إعلانات ولا متتبّعات إعلانية من طرف ثالث.</li>
<li>لا نبيع البيانات ولا نشاركها إلا لتشغيل الخدمة (مثل إرسال
رسائل استرجاع كلمة المرور عبر مزوّد بريد).</li>
</ul>
<h2>حذف بياناتك</h2>
<p>يمكنك حذف أعمال من مكتبتك وتعليقاتك وتقييماتك بنفسك. لحذف حسابك
وبياناتك كاملة، راسلنا من بريد حسابك على
<a class="mail" href="mailto:{email}">{email}</a> وسننفذ الطلب.</p>
<h2>المحتوى وحقوقه</h2>
<p>كل الأعمال والترجمات مملوكة لأصحابها وفرق ترجمتها، ولا يدّعي
حِبْر ملكيتها. لطلبات الإزالة راجع
<a href="/dmca">صفحة حقوق النشر</a>.</p>
""".format(email=_CONTACT_EMAIL))


@app.get("/dmca", include_in_schema=False)
def dmca_page():
    return _info_page("حقوق النشر وإزالة المحتوى", "حقوق النشر وإزالة المحتوى", """
<p>يحترم «حِبْر» حقوق الملكية الفكرية. الأعمال والفصول والترجمات
المعروضة في الموقع مملوكة لأصحابها الأصليين وفرق الترجمة العربية،
<strong>ولا يدّعي حِبْر ملكية أيٍّ منها</strong>، ولا يقدّم نفسه
ناشرًا أو موزّعًا معتمدًا لها.</p>
<h2>طلب إزالة محتوى (DMCA)</h2>
<p>إن كنت صاحب حق أو وكيلًا عنه وترى أن محتوى في حِبْر ينتهك حقك،
أرسل طلب إزالة إلى
<a class="mail" href="mailto:{email}">{email}</a>
متضمنًا ما يلي:</p>
<ul>
<li>اسمك وبيانات التواصل معك (البريد الإلكتروني يكفي).</li>
<li>وصف العمل المحمي بحقوق النشر الذي تدّعي انتهاكه.</li>
<li>رابط (URL) الصفحة أو الفصول المطلوب إزالتها في حِبْر تحديدًا.</li>
<li>إقرار بأنك تعتقد بحسن نية أن الاستخدام غير مصرّح به من صاحب
الحق أو وكيله أو القانون.</li>
<li>إقرار بأن المعلومات في طلبك دقيقة، وأنك صاحب الحق أو مخوّل
بالتصرف نيابة عنه، مع توقيعك الإلكتروني (كتابة اسمك).</li>
</ul>
<p>نراجع الطلبات الجدية ونزيل المحتوى المخالف أو نعطّل الوصول إليه
في أقرب وقت ممكن بعد التحقق، وقد نتواصل معك لاستكمال أي نقص.</p>
<h2>إشعار مضاد</h2>
<p>إن أُزيل محتوى تظن أن إزالته كانت خطأً أو بسبب تعريف خاطئ،
راسلنا على البريد نفسه مع شرح موجز ورابط المحتوى، وسنراجع الأمر.</p>
""".format(email=_CONTACT_EMAIL))


@app.get("/contact", include_in_schema=False)
def contact_page():
    return _info_page("اتصل بنا", "اتصل بنا", """
<p>يسعدنا سماعك: ملاحظة، مشكلة في القراءة، اقتراح عمل، أو أي استفسار.</p>
<div class="card">
<p>البريد الإلكتروني:<br />
<a class="mail" href="mailto:{email}">{email}</a></p>
</div>
<h2>حتى نساعدك أسرع</h2>
<ul>
<li>اكتب اسم العمل ورقم الفصل إن كانت المشكلة في فصل معين، مع
رابط الصفحة إن أمكن.</li>
<li>اذكر جهازك ومتصفحك إن كانت المشكلة في العرض أو التثبيت.</li>
<li>لطلبات إزالة المحتوى وحقوق النشر استخدم
<a href="/dmca">صفحة حقوق النشر</a> واذكر «DMCA» في عنوان الرسالة.</li>
<li>لمشاكل الحساب، راسلنا من بريد حسابك نفسه إن أمكن.</li>
</ul>
<p class="muted">نرد عادة خلال أيام قليلة. لا ترسل كلمة مرورك أبدًا؛
لن نطلبها منك.</p>
""".format(email=_CONTACT_EMAIL))


def _public_base_url(request: Request) -> str:
    configured = os.getenv("HIBR_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap(request: Request):
    base = _public_base_url(request)
    entries: list[tuple[str, str | None, str]] = [
        (f"{base}/", None, "daily"),
        (f"{base}/about", None, "monthly"),
        (f"{base}/privacy", None, "monthly"),
        (f"{base}/dmca", None, "monthly"),
        (f"{base}/contact", None, "monthly"),
    ]
    with session_scope() as s:
        for manga in _known_manga(s):
            stamp = manga.last_new_chapter_at or manga.added_at
            entries.append((
                f"{base}/#/manga/{quote(manga.id, safe='')}",
                stamp.date().isoformat() if stamp else None,
                "weekly",
            ))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, changefreq in entries:
        lines.append("  <url>")
        lines.append(f"    <loc>{_html.escape(loc)}</loc>")
        if lastmod:
            lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append(f"    <changefreq>{changefreq}</changefreq>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return Response(content="\n".join(lines) + "\n",
                    media_type="application/xml; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})


@app.get("/robots.txt", include_in_schema=False)
def robots(request: Request):
    base = _public_base_url(request)
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        f"Sitemap: {base}/sitemap.xml\n"
    )
    return Response(content=body, media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=3600"})



@app.get("/api/activity")
def activity() -> dict:
    with session_scope() as s:
        jobs = list(
            s.scalars(select(models.Job).order_by(models.Job.id.desc()).limit(30))
        )
        items = []
        for job in jobs:
            ch = s.get(models.Chapter, job.chapter_id)
            manga = s.get(models.Manga, ch.manga_id) if ch is not None else None
            item = _serialize_job(job)
            item.update(
                {
                    "chapter_id": job.chapter_id,
                    "number": ch.number if ch else None,
                    "manga_id": manga.id if manga else None,
                    "manga_title": manga.title if manga else None,
                }
            )
            items.append(item)
    return {"items": items}


# ---------------------------------------------------------------------------
# Brand assets (explicit routes: correct content types on every platform)
# ---------------------------------------------------------------------------

_FAVICON_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
    "<rect width='64' height='64' rx='14' fill='#c4452d'/>"
    "<text x='32' y='46' font-size='40' font-family='serif' font-weight='700' "
    "text-anchor='middle' fill='#fff7ec'>\u062d</text></svg>"
)


@app.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest():
    path = FRONTEND_DIR / "manifest.webmanifest"
    if not path.exists():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, media_type="application/manifest+json",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/favicon.svg", include_in_schema=False)
@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(content=_FAVICON_SVG, media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=604800"})


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    path = FRONTEND_DIR / "sw.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="not found")
    # no-cache so a new deploy's worker is picked up immediately; the
    # worker itself versions its caches (see frontend/sw.js).
    return FileResponse(path, media_type="application/javascript; charset=utf-8",
                        headers={"Cache-Control": "no-cache",
                                 "Service-Worker-Allowed": "/"})


@app.get("/icon-192.png", include_in_schema=False)
@app.get("/icon-512.png", include_in_schema=False)
def pwa_icon(request: Request):
    name = Path(request.url.path).name
    sizes = {"icon-192.png": 192, "icon-512.png": 512}
    if name not in sizes:
        raise HTTPException(status_code=404, detail="not found")
    path = FRONTEND_DIR / name
    if path.exists():
        return _cached_file_response(request, path, "image/png",
                                     "public, max-age=86400")
    # Binary icons may be absent from the repo/deploy: draw the brand mark
    # in the backend (pure stdlib PNG, cached) instead of 404ing.
    return _cached_bytes_response(
        request, icons.generated_icon_png(sizes[name]), "image/png",
        "public, max-age=604800, immutable")


# ---------------------------------------------------------------------------
# Precompressed app shell assets (brotli/gzip once, cached in memory)
# ---------------------------------------------------------------------------

try:
    import brotli as _brotli
except Exception:  # noqa: BLE001 - optional; gzip still applies
    _brotli = None

_ASSET_CACHE: dict[str, tuple[float, dict[str, bytes], str]] = {}


def _minify_css(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s*([{}:;,>])\s*", r"\1", text)
    return text.replace(";}", "}").strip()


def _asset_variants(name: str) -> tuple[dict[str, bytes], str]:
    path = FRONTEND_DIR / name
    mtime = path.stat().st_mtime
    hit = _ASSET_CACHE.get(name)
    if hit and hit[0] == mtime:
        return hit[1], hit[2]
    raw = path.read_bytes()
    if name.endswith(".css"):
        raw = _minify_css(raw.decode("utf-8")).encode("utf-8")
    variants = {"identity": raw, "gzip": gzip.compress(raw, 9)}
    if _brotli is not None:
        variants["br"] = _brotli.compress(raw, quality=11)
    etag = f'"{hashlib.sha256(raw).hexdigest()[:32]}"'
    _ASSET_CACHE[name] = (mtime, variants, etag)
    return variants, etag


def _serve_asset(request: Request, name: str, media_type: str,
                 cache_control: str):
    if not (FRONTEND_DIR / name).exists():
        raise HTTPException(status_code=404, detail="not found")
    variants, etag = _asset_variants(name)
    headers = {"Cache-Control": cache_control, "ETag": etag,
               "Vary": "Accept-Encoding"}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    accept = request.headers.get("accept-encoding") or ""
    for encoding in ("br", "gzip"):
        if encoding in variants and encoding in accept:
            headers["Content-Encoding"] = encoding
            return Response(content=variants[encoding],
                            media_type=media_type, headers=headers)
    return Response(content=variants["identity"], media_type=media_type,
                    headers=headers)


@app.get("/app.js", include_in_schema=False)
def app_js(request: Request):
    # Versioned (?v=N) + immutable: repeat visits download zero JS.
    return _serve_asset(request, "app.js",
                        "application/javascript; charset=utf-8",
                        "public, max-age=31536000, immutable")


@app.get("/styles.css", include_in_schema=False)
def app_css(request: Request):
    return _serve_asset(request, "styles.css", "text/css; charset=utf-8",
                        "public, max-age=31536000, immutable")


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def app_index(request: Request):
    return _serve_asset(request, "index.html", "text/html; charset=utf-8",
                        "no-cache")


# ---------------------------------------------------------------------------
# Static frontend (mounted last so /api/* wins)
# ---------------------------------------------------------------------------

if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


@app.exception_handler(404)
async def not_found(request, exc):  # noqa: ANN001
    # API callers keep the JSON detail; a browser navigation to an unknown
    # page gets a branded Arabic 404 instead of raw JSON.
    if (request.method in ("GET", "HEAD")
            and not request.url.path.startswith("/api/")
            and "text/html" in (request.headers.get("accept") or "")):
        return _info_page(
            "الصفحة غير موجودة", "الصفحة غير موجودة",
            """
<div class="card">
<p style="font-size:44px;font-weight:700;margin:0;color:#c4452d">404</p>
<p>يبدو أن هذه الصفحة غير موجودة في حِبْر، أو أن الرابط تغيّر.
لا بأس — مكتبتك وفصولك بانتظارك في الرئيسية.</p>
<p><a href="/">العودة إلى الرئيسية</a> ·
<a href="/about">من نحن</a> · <a href="/contact">اتصل بنا</a></p>
</div>
""",
            status_code=404, cache_control="no-cache")
    return JSONResponse(status_code=404, content={"detail": (getattr(exc, "detail", None) if getattr(exc, "detail", None) not in (None, "Not Found", "Not found") else "الصفحة أو العنصر غير موجود")})


@app.exception_handler(422)
async def validation_error(request, exc):  # noqa: ANN001
    return JSONResponse(status_code=422,
                        content={"detail": "تحقق من البيانات المدخلة وحاول مرة أخرى."})
