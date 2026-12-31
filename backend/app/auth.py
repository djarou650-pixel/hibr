"""Accounts: stdlib password hashing + hashed bearer sessions. No new deps."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import timedelta

from sqlalchemy import select

from . import models

_PBKDF2_ROUNDS = 210_000
_USERNAME_RE = re.compile(r"^[\w\u0600-\u06FF][\w\u0600-\u06FF.\-]{2,39}$", re.UNICODE)
SESSION_DAYS = int(os.getenv("HIBR_SESSION_DAYS", "30"))
logger = logging.getLogger("hibr.auth")


def validate_username(username: str) -> str:
    name = (username or "").strip()
    if not _USERNAME_RE.match(name):
        raise ValueError("اسم المستخدم من 3 إلى 40 حرفًا (حروف أو أرقام أو _ . -)")
    return name


def validate_password(password: str) -> str:
    pw = password or ""
    if len(pw) < 8 or len(pw) > 128:
        raise ValueError("كلمة المرور من 8 إلى 128 حرفًا")
    return pw


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, record: str) -> bool:
    try:
        _algo, rounds, salt_hex, digest_hex = record.split("$", 3)
        digest = hashlib.pbkdf2_hmac(
            "sha256", (password or "").encode(), bytes.fromhex(salt_hex), int(rounds)
        )
    except Exception:  # noqa: BLE001
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(session, user: models.User, days: int | None = None) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        models.UserSession(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=models.utcnow() + timedelta(days=days or SESSION_DAYS),
        )
    )
    user.last_login_at = models.utcnow()
    session.flush()
    return token


BANNED_MESSAGE = (
    "حسابك محظور من إدارة حِبْر، فلا يمكنك تسجيل الدخول أو التعليق. "
    "تواصل مع الإدارة إن ظننت أن هذا خطأ."
)


def admin_username(environ=None) -> str:
    """Configured admin username (HIBR_ADMIN_USERNAME), case-folded."""
    env = os.environ if environ is None else environ
    return (env.get("HIBR_ADMIN_USERNAME") or "").strip().casefold()


def is_admin(session, user: models.User | None, environ=None) -> bool:
    """Admin = HIBR_ADMIN_USERNAME match (case-insensitive) OR first account.

    There is no claimed_legacy column: the first account created is the
    one that claimed the legacy library, i.e. the lowest users.id. The
    env var is read on every call so the owner can set/change it on the
    host (e.g. Render: HIBR_ADMIN_USERNAME=dix17) without code changes.
    """
    if user is None:
        return False
    configured = admin_username(environ)
    if configured and (user.username or "").casefold() == configured:
        return True
    if session is None:
        return False
    first_id = session.scalar(
        select(models.User.id).order_by(models.User.id.asc()).limit(1))
    return first_id is not None and user.id == first_id


def user_for_token(session, token: str | None) -> models.User | None:
    if not token:
        return None
    # One joined query (was session row + lazy user = two Neon round-trips
    # on every authenticated request). A banned account's token resolves
    # to nobody, even if a session row somehow survived revocation.
    return session.scalar(
        select(models.User)
        .join(models.UserSession,
              models.UserSession.user_id == models.User.id)
        .where(models.UserSession.token_hash == _token_hash(token.strip()),
               models.UserSession.expires_at > models.utcnow(),
               models.User.is_banned == False)  # noqa: E712
    )


def revoke_token(session, token: str | None) -> None:
    if not token:
        return
    row = session.scalar(
        select(models.UserSession).where(models.UserSession.token_hash == _token_hash(token.strip()))
    )
    if row is not None:
        session.delete(row)


def claim_legacy_library(session, user: models.User) -> int:
    """First account inherits the pre-accounts (single-user) library + progress.

    Called only for the very first registered user, so existing data is never
    lost and later accounts start with a clean library.
    """
    claimed = 0
    for manga in session.scalars(select(models.Manga)):
        if getattr(manga, "catalog_only", False):
            continue  # catalog pool is not anyone's library
        session.add(models.UserManga(user_id=user.id, manga_id=manga.id, status="reading"))
        claimed += 1
    for ch in session.scalars(
        select(models.Chapter).where(
            (models.Chapter.read == True)  # noqa: E712
            | (models.Chapter.last_page > 0)
            | (models.Chapter.last_read_at.isnot(None))
        )
    ):
        session.add(
            models.UserProgress(
                user_id=user.id,
                chapter_id=ch.id,
                manga_id=ch.manga_id,
                read=bool(ch.read),
                last_page=int(ch.last_page or 0),
                last_read_at=ch.last_read_at,
            )
        )
    session.flush()
    return claimed


# ---------------------------------------------------------------------------
# Email validation + verification codes
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
CODE_TTL_MINUTES = 15
CODE_MAX_ATTEMPTS = 5
CODE_RESEND_COOLDOWN_SECONDS = 60


def validate_email(email: str) -> str:
    value = (email or "").strip().lower()
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("أدخل بريدًا إلكترونيًا صحيحًا (مثال: name@gmail.com)")
    return value


def _code_hash(user_id: int, email: str, code: str, purpose: str = "verify_email") -> str:
    # verify_email keeps its original hash format so codes issued before
    # password-reset existed stay valid; other purposes are namespaced so a
    # verification code can never double as a reset code (or vice versa).
    if purpose == "verify_email":
        return hashlib.sha256(f"{user_id}:{email}:{code}".encode()).hexdigest()
    return hashlib.sha256(f"{purpose}:{user_id}:{email}:{code}".encode()).hexdigest()


def issue_email_code(session, user: models.User, *, force: bool = False,
                     purpose: str = "verify_email") -> tuple[str | None, int]:
    """Create a fresh 6-digit code for the user's email.

    Returns (code, cooldown_seconds_left). Code is None when the resend
    cooldown is still running (unless force, used right after registration).
    Only the hash is stored.
    """
    now = models.utcnow()
    latest = session.scalar(
        select(models.EmailCode)
        .where(models.EmailCode.user_id == user.id,
               models.EmailCode.purpose == purpose,
               models.EmailCode.consumed_at.is_(None))
        .order_by(models.EmailCode.id.desc())
    )
    if latest is not None and not force:
        elapsed = (now - latest.last_sent_at).total_seconds()
        if elapsed < CODE_RESEND_COOLDOWN_SECONDS:
            return None, int(CODE_RESEND_COOLDOWN_SECONDS - elapsed) + 1
    if latest is not None:
        latest.consumed_at = now  # supersede any previous code
    code = f"{secrets.randbelow(1_000_000):06d}"
    session.add(
        models.EmailCode(
            user_id=user.id,
            email=user.email,
            code_hash=_code_hash(user.id, user.email, code, purpose),
            purpose=purpose,
            expires_at=now + timedelta(minutes=CODE_TTL_MINUTES),
            last_sent_at=now,
        )
    )
    session.flush()
    return code, 0


def check_email_code(session, user: models.User, code: str,
                     purpose: str = "verify_email") -> bool:
    """Check (and consume) a code for one purpose. Raises ValueError with an
    Arabic message for expired/exhausted/missing codes."""
    now = models.utcnow()
    row = session.scalar(
        select(models.EmailCode)
        .where(models.EmailCode.user_id == user.id,
               models.EmailCode.purpose == purpose,
               models.EmailCode.consumed_at.is_(None))
        .order_by(models.EmailCode.id.desc())
    )
    if row is None or row.email != user.email:
        raise ValueError("لا يوجد رمز تأكيد نشط، اطلب رمزًا جديدًا")
    if row.expires_at <= now:
        row.consumed_at = now
        raise ValueError("انتهت صلاحية الرمز، اطلب رمزًا جديدًا")
    if row.attempts >= CODE_MAX_ATTEMPTS:
        row.consumed_at = now
        raise ValueError("تجاوزت عدد المحاولات، اطلب رمزًا جديدًا")
    row.attempts += 1
    candidate = _code_hash(user.id, user.email, (code or "").strip(), purpose)
    if not hmac.compare_digest(candidate, row.code_hash):
        session.flush()
        return False
    row.consumed_at = now
    session.flush()
    return True


def verify_email_code(session, user: models.User, code: str) -> bool:
    """Check a verification code; marks the email verified on success."""
    ok = check_email_code(session, user, code, purpose="verify_email")
    if ok:
        user.email_verified = True
        session.flush()
    return ok


def revoke_all_sessions(session, user_id: int) -> None:
    for row in session.scalars(
            select(models.UserSession).where(models.UserSession.user_id == user_id)):
        session.delete(row)
    session.flush()


def apply_owner_reset(session, environ=None) -> bool:
    """Emergency owner password reset via environment (startup only).

    If HIBR_OWNER_RESET_USERNAME and HIBR_OWNER_RESET_PASSWORD are both set,
    that user's password is reset (hashed) and their sessions revoked, so
    the site owner can regain access by setting the vars on the host
    (e.g. Render) himself. Runs once per startup; the vars must be removed
    afterwards or every restart resets the password again. The password is
    never logged.
    """
    env = os.environ if environ is None else environ
    username = (env.get("HIBR_OWNER_RESET_USERNAME") or "").strip()
    password = env.get("HIBR_OWNER_RESET_PASSWORD") or ""
    if not username and not password:
        return False
    if not username or not password:
        logger.warning(
            "Owner password reset NOT applied: set BOTH "
            "HIBR_OWNER_RESET_USERNAME and HIBR_OWNER_RESET_PASSWORD, "
            "then remove them after regaining access.")
        return False
    try:
        validate_password(password)
    except ValueError:
        logger.warning(
            "Owner password reset NOT applied for %r: password must be "
            "8-128 characters. Fix HIBR_OWNER_RESET_PASSWORD and restart.",
            username)
        return False
    user = session.scalar(select(models.User).where(models.User.username == username))
    if user is None:
        logger.warning(
            "Owner password reset NOT applied: no user named %r exists. "
            "Check HIBR_OWNER_RESET_USERNAME.", username)
        return False
    user.password_hash = hash_password(password)
    # Emergency owner recovery also lifts a ban, so the owner can never
    # be locked out of their own site.
    user.is_banned = False
    user.banned_at = None
    user.ban_reason = None
    revoke_all_sessions(session, user.id)
    session.flush()
    logger.warning(
        "OWNER PASSWORD RESET APPLIED for user %r via "
        "HIBR_OWNER_RESET_USERNAME/HIBR_OWNER_RESET_PASSWORD. "
        "Log in now, then REMOVE both variables from the host environment "
        "so the password is not reset on every restart.", username)
    return True


# ---------------------------------------------------------------------------
# Reading levels (based on chapters read)
# ---------------------------------------------------------------------------

READING_LEVELS = [
    (0, "مبتدئ", "🌱"),
    (10, "قارئ ناشئ", "📖"),
    (50, "شغوف", "🔥"),
    (150, "قارئ محترف", "⚔️"),
    (400, "عاشق المانغا", "💎"),
    (800, "أسطورة القراءة", "🏆"),
    (1500, "إمبراطور القراءة", "👑"),
]


def reading_level(chapters_read: int) -> dict:
    count = max(0, int(chapters_read or 0))
    idx = 0
    for i, (threshold, _title, _icon) in enumerate(READING_LEVELS):
        if count >= threshold:
            idx = i
    threshold, title, icon = READING_LEVELS[idx]
    nxt = READING_LEVELS[idx + 1] if idx + 1 < len(READING_LEVELS) else None
    if nxt:
        span = nxt[0] - threshold
        progress = round(100 * (count - threshold) / span) if span else 100
        remaining = nxt[0] - count
    else:
        progress, remaining = 100, 0
    return {
        "level": idx + 1,
        "title": title,
        "icon": icon,
        "chapters_read": count,
        "current_threshold": threshold,
        "next_title": nxt[1] if nxt else None,
        "next_icon": nxt[2] if nxt else None,
        "next_threshold": nxt[0] if nxt else None,
        "remaining": remaining,
        "progress_pct": max(0, min(100, progress)),
    }
