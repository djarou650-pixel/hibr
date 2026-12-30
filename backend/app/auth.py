"""Accounts: stdlib password hashing + hashed bearer sessions. No new deps."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from datetime import timedelta

from sqlalchemy import select

from . import models

_PBKDF2_ROUNDS = 210_000
_USERNAME_RE = re.compile(r"^[\w\u0600-\u06FF][\w\u0600-\u06FF.\-]{2,39}$", re.UNICODE)
SESSION_DAYS = int(os.getenv("HIBR_SESSION_DAYS", "30"))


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


def create_session(session, user: models.User) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        models.UserSession(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=models.utcnow() + timedelta(days=SESSION_DAYS),
        )
    )
    user.last_login_at = models.utcnow()
    session.flush()
    return token


def user_for_token(session, token: str | None) -> models.User | None:
    if not token:
        return None
    row = session.scalar(
        select(models.UserSession).where(models.UserSession.token_hash == _token_hash(token.strip()))
    )
    if row is None or row.expires_at <= models.utcnow():
        return None
    return session.get(models.User, row.user_id)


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
