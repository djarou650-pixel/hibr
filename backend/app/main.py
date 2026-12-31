"""FastAPI application for Hibr — light Arabic-only manga library."""
from __future__ import annotations

import hmac
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from . import asq, auth, blobstore, mailer, models, pipeline
from .config import BASE_DIR, COVERS_DIR, DATA_DIR, DB_PATH, DEFAULT_FONT_KEY, available_fonts, ensure_dirs
from .database import IS_SQLITE, Base, engine, run_migrations, session_scope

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
    pipeline.start_background()
    logger.info("Hibr backend ready (data dir: %s)", pipeline.CHAPTERS_DIR.parent)
    try:
        yield
    finally:
        pipeline.stop_background()


app = FastAPI(title="Hibr", description="مكتبة مانغا عربية خفيفة", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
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
               "/api/auth/forgot-password", "/api/auth/reset-password"}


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
        raise HTTPException(status_code=403, detail="هذا الإجراء للمشرف فقط")
    return user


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
        "cover_url": f"/api/covers/{manga.id}" if manga.cover_file else None,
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


def _cache_flags() -> dict:
    """Aggregate cached/stale info from source fetches in this request.

    The frontend shows a banner when ``stale`` is true (source unreachable,
    last saved copy served). Call after the source fetches of a handler.
    """
    metas = asq.drain_fetch_metas()
    stale = any(m.get("stale") for m in metas)
    return {
        "cached": any(m.get("cached") for m in metas),
        "stale": stale,
        "message": asq.STALE_MESSAGE if stale else None,
        "cached_at": next((m.get("cached_at") for m in metas if m.get("stale")), None),
    }


def _manga_detail(manga_id: str, request: Request | None = None) -> dict:
    with session_scope() as s:
        manga = s.get(models.Manga, manga_id)
        if manga is None or pipeline._manga_source(manga) != "asq":
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة العربية")
        chapters = list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == manga_id)))
        chapters = pipeline.sort_chapters(chapters)
        jobs = _latest_job_map(s, [c.id for c in chapters])
        user = _current_user(s, request)
        progress = _progress_map(s, user.id if user else None, [c.id for c in chapters])
        entry = _user_entry(s, user.id, manga_id) if user else None
        chapter_list = []
        for c in reversed(chapters):
            downloaded = pipeline.chapter_has_offline(c.id)
            chapter_list.append(
                _serialize_chapter(c, jobs.get(c.id), downloaded=downloaded,
                                   progress=progress.get(c.id), has_user=user is not None)
            )
        total = len(chapters)
        new_count = sum(1 for c in chapters if c.is_new)
        translating = sum(1 for c in chapters if c.status in ("queued", "translating"))
        translated = sum(1 for c in chapters if c.is_translated)
        read_ids = {cid for cid, pr in progress.items() if pr.read} if user else {c.id for c in chapters if c.read}
        unread = sum(1 for c in chapters if c.id not in read_ids)
        data = _serialize_manga_brief(manga)
        data.update(
            {
                "description": manga.description,
                "original_language": manga.original_language,
                "last_new_chapter_at": _iso(manga.last_new_chapter_at),
                "watch_started_at": _iso(manga.watch_started_at),
                "stats": {
                    "total": total,
                    "new": new_count,
                    "translating": translating,
                    "translated": translated,
                    "unread": unread,
                    "failed": sum(1 for c in chapters if c.status == "failed"),
                    "paused": sum(1 for c in chapters if c.status == "paused"),
                    "ignored": sum(1 for c in chapters if c.status == "ignored"),
                    "untranslated": sum(
                        1 for c in chapters if not c.is_translated and c.status in ("available", "ignored", "failed")
                    ),
                },
                "chapters": chapter_list,
                "in_library": entry is not None,
                "user_status": entry.status if entry else None,
                "favorite": bool(entry.favorite) if entry else False,
                "chapters_read": len(read_ids),
                # Overwritten by add/sync handlers when the source was stale.
                "cached": False,
                "stale": False,
                "message": None,
            }
        )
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
    return {"ok": True, "app": "hibr", "mode": "arabic-lite", "source": "asq"}


@app.get("/api/ping")
def ping() -> dict:
    """Lightweight keepalive probe: no DB or source calls, PIN-exempt."""
    return {"ok": True, "app": "hibr"}



# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def _send_code_for_user(session, user: models.User, *, force: bool = False) -> dict:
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
        email = auth.validate_email(body.email or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with session_scope() as s:
        if s.scalar(select(models.User).where(models.User.username == username)) is not None:
            raise HTTPException(status_code=409, detail="اسم المستخدم مستخدم بالفعل، جرّب اسمًا آخر")
        if s.scalar(select(models.User).where(models.User.email == email)) is not None:
            raise HTTPException(status_code=409, detail="هذا البريد مسجل بالفعل، سجّل الدخول به")
        first_user = s.scalar(select(models.User.id)) is None
        user = models.User(username=username, email=email,
                           password_hash=auth.hash_password(password))
        s.add(user)
        s.flush()
        claimed = auth.claim_legacy_library(s, user) if first_user else 0
        token = auth.create_session(s, user)
        verification = _send_code_for_user(s, user, force=True)
        return {"token": token, "user": _serialize_user(s, user),
                "claimed_legacy": claimed, "email_verification": verification}


@app.post("/api/auth/login")
def auth_login(body: AuthBody) -> dict:
    identifier = (body.username or body.email or "").strip()
    with session_scope() as s:
        user = s.scalar(
            select(models.User).where(
                or_(models.User.username == identifier,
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
        token = auth.create_session(s, user)
        return {"token": token, "user": _serialize_user(s, user)}


@app.post("/api/auth/logout")
def auth_logout(request: Request) -> dict:
    with session_scope() as s:
        auth.revoke_token(s, _bearer_token(request))
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict:
    with session_scope() as s:
        user = _current_user(s, request)
        return {"user": _serialize_user(s, user) if user else None}


@app.post("/api/auth/verify-email")
def auth_verify_email(body: VerifyEmailBody, request: Request) -> dict:
    # Errors are raised after the session commits so failed attempts and
    # expired/exhausted codes are persisted (attempt limit cannot be reset
    # by rolling back).
    error: str | None = None
    result: dict | None = None
    with session_scope() as s:
        user = _require_user(s, request)
        if user.email_verified:
            result = {"ok": True, "user": _serialize_user(s, user)}
        elif not user.email:
            error = "أضف بريدك الإلكتروني أولًا من ملفك الشخصي"
        else:
            try:
                ok = auth.verify_email_code(s, user, body.code)
            except ValueError as exc:
                error = str(exc)
            else:
                if ok:
                    result = {"ok": True, "user": _serialize_user(s, user)}
                else:
                    error = "رمز التأكيد غير صحيح"
    if error:
        raise HTTPException(status_code=400, detail=error)
    return result


@app.post("/api/auth/resend-code")
def auth_resend_code(request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        if not user.email:
            raise HTTPException(status_code=400, detail="أضف بريدك الإلكتروني أولًا من ملفك الشخصي")
        if user.email_verified:
            return {"ok": True, "already_verified": True}
        result = _send_code_for_user(s, user)
        if result.get("cooldown_seconds"):
            raise HTTPException(
                status_code=429,
                detail=f"انتظر {result['cooldown_seconds']} ثانية قبل طلب رمز جديد")
        return {"ok": True, "email_verification": result}


_GENERIC_RESET_MESSAGE = (
    "إن وُجد حساب بهذا الاسم أو البريد وله بريد مؤكد، "
    "فقد أرسلنا إليه رمز إعادة تعيين كلمة المرور."
)


def _user_by_identifier(session, identifier: str) -> models.User | None:
    value = (identifier or "").strip()
    if not value:
        return None
    return session.scalar(
        select(models.User).where(
            or_(models.User.username == value, models.User.email == value.lower())
        )
    )


@app.post("/api/auth/forgot-password")
def auth_forgot_password(body: ForgotPasswordBody) -> dict:
    """Request a password-reset code by email.

    Always answers with the same generic message so the endpoint cannot be
    used to discover whether an account/email exists. A code is only issued
    and sent when the account exists and has a verified email.
    """
    result: dict = {"ok": True, "message": _GENERIC_RESET_MESSAGE}
    with session_scope() as s:
        user = _user_by_identifier(s, body.identifier)
        if user is not None and user.email and user.email_verified:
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
        if user is None or not user.email or not user.email_verified:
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
def search(request: Request, q: str = Query(default="", max_length=120), source: str = Query(default="asq")) -> dict:
    """Arabic source only (the `source` parameter is kept for old clients)."""
    asq.drain_fetch_metas()
    try:
        results = asq.search(q.strip(), limit=20) if q.strip() else asq.browse(limit=20)
    except asq.AsqError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    flags = _cache_flags()
    with session_scope() as s:
        user = _current_user(s, request)
        ids = (
            set(s.scalars(select(models.UserManga.manga_id).where(models.UserManga.user_id == user.id)))
            if user else set()
        )
    for item in results:
        item["in_library"] = item["id"] in ids
        item["source"] = "asq"
        item["cover_url"] = f"/api/covers/{item['id']}" if item.get("cover_remote") else None
    return {"results": results, "source": "asq", **flags}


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
    entries = {
        e.manga_id: e
        for e in session.scalars(select(models.UserManga).where(models.UserManga.user_id == user.id))
    }
    mangas = [
        m for m in session.scalars(select(models.Manga).order_by(models.Manga.added_at.desc()))
        if m.id in entries and pipeline._manga_source(m) == "asq"
    ]
    items, continue_items = [], []
    for manga in mangas:
        entry = entries[manga.id]
        chapters = pipeline.sort_chapters(
            list(session.scalars(select(models.Chapter).where(models.Chapter.manga_id == manga.id)))
        )
        progress = _progress_map(session, user.id, [c.id for c in chapters])
        jobs = _latest_job_map(session, [c.id for c in chapters if c.status in ("queued", "translating")])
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
    with session_scope() as s:
        return _library_payload(s, _current_user(s, request))


@app.get("/api/me/history")
def my_history(request: Request) -> dict:
    """Manga this account started/read, newest activity first."""
    with session_scope() as s:
        user = _require_user(s, request)
        payload = _library_payload(s, user)
        history = [i for i in payload["items"] if i.get("last_read") or i.get("chapters_read")]
        history.sort(key=lambda i: (i.get("last_read") or {}).get("last_read_at") or "", reverse=True)
        return {"items": history, "continue": payload["continue"], "user": payload["user"]}


_GENRE_CHIPS = ["أكشن", "مغامرات", "كوميديا", "دراما", "فانتازيا", "رومانسية", "رعب", "خيال علمي", "شونين", "سينين", "غموض", "رياضة"]


def _home_items(raw: list[dict], library_ids: set) -> list[dict]:
    out = []
    for item in raw:
        item = dict(item)
        item["in_library"] = item["id"] in library_ids
        item["source"] = "asq"
        item["cover_url"] = f"/api/covers/{item['id']}" if item.get("cover_remote") else None
        out.append(item)
    return out


@app.get("/api/home")
def home(request: Request) -> dict:
    """One fast call for the professional home: featured/popular/latest + mine."""
    with session_scope() as s:
        user = _current_user(s, request)
        library = _library_payload(s, user)
        library_ids = {i["id"] for i in library["items"]}
        genres = []
        for item in library["items"]:
            for tag in item.get("tags") or []:
                if tag not in genres:
                    genres.append(tag)
    popular, latest, source_error = [], [], None
    asq.drain_fetch_metas()
    try:
        popular = _home_items(asq.browse_ordered("views", limit=18), library_ids)
    except asq.AsqError as exc:
        source_error = str(exc)
    try:
        latest = _home_items(asq.browse_ordered("latest", limit=18), library_ids)
    except asq.AsqError as exc:
        source_error = source_error or str(exc)
    if not popular:
        popular = latest
    favorites = [i for i in library["items"] if i.get("favorite")]
    return {
        "user": library["user"],
        "featured": popular[:5],
        "popular": popular,
        "latest": latest,
        "continue": library["continue"],
        "library": library["items"][:18],
        "favorites": favorites[:18],
        "genres": (genres + [g for g in _GENRE_CHIPS if g not in genres])[:14],
        "source_error": source_error,
        **_cache_flags(),
    }


@app.get("/api/library/{manga_id}")
def get_library_manga(manga_id: str, request: Request) -> dict:
    return _manga_detail(manga_id, request)


@app.patch("/api/library/{manga_id}")
def patch_library_manga(manga_id: str, body: UpdateMangaBody, request: Request) -> dict:
    with session_scope() as s:
        user = _require_user(s, request)
        manga = s.get(models.Manga, manga_id)
        if manga is None:
            raise HTTPException(status_code=404, detail="المانغا غير موجودة في المكتبة")
        if body.auto_translate is not None:
            manga.auto_translate = body.auto_translate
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
def get_chapter_page(chapter_id: int, index: int, src: str | None = None):
    try:
        # src=orig forces the untouched page even when an Arabic version exists.
        path, mime, is_ar = pipeline.page_file_for_serving(chapter_id, index, prefer_original=(src == "orig"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="الصفحة غير موجودة") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=pipeline.friendly_error(exc)) from exc
    # Arabic pages never change: let the browser/Android WebView cache them.
    headers = {"Cache-Control": "private, max-age=604800, immutable"}
    return FileResponse(path, media_type=mime, headers=headers)


@app.get("/api/covers/{manga_id}")
def get_cover(manga_id: str):
    if not _is_valid_manga_id(manga_id):
        raise HTTPException(status_code=404, detail="not found")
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
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})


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


def _profile_payload(session, user: models.User) -> dict:
    stats = _user_stats(session, user.id)
    return {"user": _serialize_user(session, user), "stats": stats,
            "level": auth.reading_level(stats["chapters_read"])}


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
    """Add/change email (existing accounts without one) and send a code."""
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
        if user.email != email:
            user.email = email
            user.email_verified = False
            s.flush()
        verification = ({"sent": False, "already_verified": True}
                        if user.email_verified else _send_code_for_user(s, user, force=True))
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
def get_avatar(user_id: int):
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
    return FileResponse(path, media_type=mime,
                        headers={"Cache-Control": "public, max-age=86400"})


# ---------------------------------------------------------------------------
# Comments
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
    return {
        "id": comment.id,
        "manga_id": comment.manga_id,
        "chapter_id": comment.chapter_id,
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
                                detail="لا يمكن حظر مشرف آخر")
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


@app.get("/privacy")
def privacy_page():
    path = FRONTEND_DIR / "privacy.html"
    if not path.exists():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, media_type="text/html; charset=utf-8")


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


# ---------------------------------------------------------------------------
# Static frontend (mounted last so /api/* wins)
# ---------------------------------------------------------------------------

if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


@app.exception_handler(404)
async def not_found(_request, exc):  # noqa: ANN001
    return JSONResponse(status_code=404, content={"detail": getattr(exc, "detail", "Not found")})
