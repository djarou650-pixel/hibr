"""Web Push (VAPID) notifications for new chapters.

No configuration is required: the VAPID key pair is generated once and
stored in the ``settings`` table (``vapid_private_pem`` /
``vapid_public_key``), so it survives restarts on ephemeral hosts as long
as the database does. ``HIBR_VAPID_SUBJECT`` may override the VAPID
``sub`` claim (default ``mailto:hibr.manga@gmail.com``).

Everything here is best-effort: sending never raises into callers, dead
subscriptions (push service answers 404/410) are deleted, and logs never
contain keys or full endpoints (host only).

The actual network call lives in :func:`_send_one` so tests can mock it.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import models
from .database import session_scope

logger = logging.getLogger("hibr.push")

PRIVATE_KEY_SETTING = "vapid_private_pem"
PUBLIC_KEY_SETTING = "vapid_public_key"
DEFAULT_SUBJECT = "mailto:hibr.manga@gmail.com"

_PUSH_TTL_SECONDS = 24 * 60 * 60  # keep undelivered chapter alerts for a day
_PUSH_TIMEOUT_SECONDS = 10

_keys_lock = threading.Lock()


def vapid_subject() -> str:
    return (os.getenv("HIBR_VAPID_SUBJECT") or "").strip() or DEFAULT_SUBJECT


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    text = str(value or "").strip()
    text += "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text.encode("ascii"))


def _public_key_b64url(vapid) -> str:
    """Uncompressed EC point (65 bytes), base64url — what browsers expect
    as ``applicationServerKey``."""
    from cryptography.hazmat.primitives import serialization

    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url_encode(raw)


def _load_vapid(private_pem: str):
    from py_vapid import Vapid02

    return Vapid02.from_pem(private_pem.encode("utf-8"))


def ensure_vapid_keys() -> tuple[str | None, str | None]:
    """Return ``(private_pem, public_key_b64url)``, generating + persisting
    the pair on first use. Reuses the stored pair on later calls (and
    repairs a missing/mismatched public key from the private one).

    Returns ``(None, None)`` if pywebpush/py_vapid is unavailable or the
    database cannot be written — push then simply stays unconfigured.
    """
    with _keys_lock:
        try:
            with session_scope() as s:
                private_row = s.get(models.Setting, PRIVATE_KEY_SETTING)
                public_row = s.get(models.Setting, PUBLIC_KEY_SETTING)
                stored_pem = (private_row.value or "").strip() if private_row else ""
                private_pem = stored_pem + "\n" if stored_pem else ""
                public_key = (public_row.value or "").strip() if public_row else ""

                vapid = None
                if private_pem:
                    try:
                        vapid = _load_vapid(private_pem)
                    except Exception:  # noqa: BLE001 - corrupt stored key: regenerate below
                        logger.warning("stored VAPID private key is unreadable; regenerating")
                        vapid = None
                        private_pem = ""
                if vapid is None:
                    from py_vapid import Vapid02

                    vapid = Vapid02()
                    vapid.generate_keys()
                    private_pem = vapid.private_pem().decode("utf-8").strip() + "\n"
                    public_key = _public_key_b64url(vapid)
                    if private_row is None:
                        s.add(models.Setting(key=PRIVATE_KEY_SETTING, value=private_pem))
                    else:
                        private_row.value = private_pem
                    if public_row is None:
                        s.add(models.Setting(key=PUBLIC_KEY_SETTING, value=public_key))
                    else:
                        public_row.value = public_key
                    logger.info("generated and stored a new VAPID key pair")
                else:
                    derived = _public_key_b64url(vapid)
                    if public_key != derived:
                        public_key = derived
                        if public_row is None:
                            s.add(models.Setting(key=PUBLIC_KEY_SETTING, value=public_key))
                        else:
                            public_row.value = public_key
                return private_pem, public_key
        except IntegrityError:
            # Another worker generated the pair concurrently; read theirs.
            try:
                with session_scope() as s:
                    private_row = s.get(models.Setting, PRIVATE_KEY_SETTING)
                    public_row = s.get(models.Setting, PUBLIC_KEY_SETTING)
                    if private_row and private_row.value and public_row and public_row.value:
                        return (private_row.value.strip() + "\n",
                                public_row.value.strip())
            except Exception:  # noqa: BLE001
                logger.warning("could not read VAPID keys", exc_info=True)
            return None, None
        except Exception:  # noqa: BLE001 - missing pywebpush, DB down, ...
            logger.warning("VAPID keys unavailable; web push disabled", exc_info=True)
            return None, None


def vapid_public_key() -> str | None:
    """The public key for the browser, generating the pair if needed."""
    return ensure_vapid_keys()[1]


def validate_subscription(endpoint, p256dh, auth) -> str | None:
    """Return an Arabic error message, or None when the subscription is sane."""
    endpoint = str(endpoint or "").strip()
    if not endpoint or len(endpoint) > 4096:
        return "رابط اشتراك الإشعارات غير صالح"
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        return "رابط اشتراك الإشعارات غير صالح"
    if parsed.username or parsed.password:
        return "رابط اشتراك الإشعارات غير صالح"
    try:
        p256dh_raw = _b64url_decode(str(p256dh or ""))
        auth_raw = _b64url_decode(str(auth or ""))
    except Exception:  # noqa: BLE001
        return "مفاتيح اشتراك الإشعارات غير صالحة"
    # p256dh is an uncompressed P-256 point (0x04 || X || Y); auth is the
    # 16-byte authentication secret from the Push API.
    if len(p256dh_raw) != 65 or p256dh_raw[0] != 0x04:
        return "مفاتيح اشتراك الإشعارات غير صالحة"
    if len(auth_raw) != 16:
        return "مفاتيح اشتراك الإشعارات غير صالحة"
    return None


def _send_one(subscription_info: dict, payload_json: str, private_pem: str):
    """Send one push message via pywebpush. Isolated for test mocking.

    Raises ``pywebpush.WebPushException`` on a non-success response from
    the push service (its ``response.status_code`` decides cleanup).
    """
    from pywebpush import webpush

    return webpush(
        subscription_info=subscription_info,
        data=payload_json,
        # A Vapid02 instance: a bare string would be read as a raw/DER key,
        # not as the PEM we store.
        vapid_private_key=_load_vapid(private_pem),
        vapid_claims={"sub": vapid_subject()},
        ttl=_PUSH_TTL_SECONDS,
        timeout=_PUSH_TIMEOUT_SECONDS,
    )


def _endpoint_host(endpoint: str) -> str:
    try:
        return urlparse(endpoint).hostname or "?"
    except Exception:  # noqa: BLE001
        return "?"


def _delete_subscription(subscription_id: int) -> None:
    try:
        with session_scope() as s:
            row = s.get(models.PushSubscription, subscription_id)
            if row is not None:
                s.delete(row)
    except Exception:  # noqa: BLE001
        logger.warning("could not delete dead push subscription %s",
                       subscription_id, exc_info=True)


def send_push_to_user(user_id: int, title: str, body: str,
                      url: str = "/", tag: str | None = None) -> int:
    """Push to every device subscription of one account. Never raises.

    Returns how many subscriptions accepted the message. Subscriptions
    whose push service answers 404/410 (gone/unsubscribed) are deleted.
    """
    try:
        private_pem, _public = ensure_vapid_keys()
        if not private_pem:
            return 0
        with session_scope() as s:
            rows = list(s.scalars(
                select(models.PushSubscription)
                .where(models.PushSubscription.user_id == user_id)
            ))
            subscriptions = [
                (r.id, r.endpoint, r.p256dh, r.auth) for r in rows
            ]
        if not subscriptions:
            return 0
        payload_json = json.dumps(
            {
                "title": str(title or "حِبْر")[:200],
                "body": str(body or "")[:500],
                "url": str(url or "/"),
                "tag": str(tag) if tag else None,
                "icon": "/icon-192.png",
                "badge": "/icon-192.png",
            },
            ensure_ascii=False,
        )
        sent = 0
        for sub_id, endpoint, p256dh, auth in subscriptions:
            info = {"endpoint": endpoint,
                    "keys": {"p256dh": p256dh, "auth": auth}}
            try:
                _send_one(info, payload_json, private_pem)
                sent += 1
            except Exception as exc:  # noqa: BLE001 - per-device, keep going
                status = getattr(getattr(exc, "response", None),
                                 "status_code", None)
                if status in (404, 410):
                    logger.info("removing dead push subscription (host=%s, status=%s)",
                                _endpoint_host(endpoint), status)
                    _delete_subscription(sub_id)
                else:
                    logger.warning("web push failed (host=%s, status=%s): %s",
                                   _endpoint_host(endpoint), status,
                                   type(exc).__name__)
        return sent
    except Exception:  # noqa: BLE001
        logger.warning("web push to user %s failed", user_id, exc_info=True)
        return 0
