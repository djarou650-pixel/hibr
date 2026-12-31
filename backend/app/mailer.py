"""Outbound email: Brevo HTTP API in production, SMTP as local fallback.

Production route (Render free web services block outbound SMTP ports, so
SMTP never reaches the provider there):

    HIBR_BREVO_API_KEY  Brevo API key (Settings -> SMTP & API -> API keys)
    HIBR_SMTP_FROM      verified sender address, e.g. hibr.manga@gmail.com

Fallback route (local dev / hosts that allow SMTP), used only when no
Brevo API key is set:

    HIBR_SMTP_HOST      e.g. smtp.gmail.com / smtp-relay.brevo.com
    HIBR_SMTP_PORT      587 (STARTTLS, default) or 465 (SSL)
    HIBR_SMTP_USER      login user / mailbox address
    HIBR_SMTP_PASSWORD  app password / SMTP key (never account password)
    HIBR_SMTP_FROM      optional From address (defaults to HIBR_SMTP_USER)
    HIBR_SMTP_TLS       1/0 force STARTTLS (default: on unless port 465)
    HIBR_SMTP_SSL       1 to force implicit SSL
    HIBR_PUBLIC_URL     public site URL used in notification emails

If neither route is configured nothing is sent and callers are told so;
accounts still work with an unverified email. HIBR_EMAIL_DEV_ECHO=1 is a
local-dev only flag that lets the API/log show the verification code.
Secrets and codes are never logged on the send paths.
"""
from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import ssl
from email.message import EmailMessage

import httpx

logger = logging.getLogger("hibr.mailer")

BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
SENDER_NAME = "حبر"

# Test hook: tests inject httpx.MockTransport here; None = real network.
_http_transport: httpx.BaseTransport | None = None


def dev_echo() -> bool:
    return os.getenv("HIBR_EMAIL_DEV_ECHO", "").strip() == "1"


def _sender_address() -> str:
    """Bare sender email from HIBR_SMTP_FROM (accepts 'Name <a@b>')."""
    raw = os.getenv("HIBR_SMTP_FROM", "").strip() or os.getenv("HIBR_SMTP_USER", "").strip()
    match = re.search(r"<([^>]+)>", raw)
    return (match.group(1) if match else raw).strip()


def brevo_configured() -> bool:
    return bool(os.getenv("HIBR_BREVO_API_KEY", "").strip() and _sender_address())


def smtp_configured() -> bool:
    return bool(
        os.getenv("HIBR_SMTP_HOST", "").strip()
        and os.getenv("HIBR_SMTP_USER", "").strip()
        and os.getenv("HIBR_SMTP_PASSWORD", "").strip()
    )


def email_configured() -> bool:
    return brevo_configured() or smtp_configured()


def _send_via_brevo(to: str, subject: str, body: str) -> tuple[bool, str | None]:
    api_key = os.getenv("HIBR_BREVO_API_KEY", "").strip()
    sender = _sender_address()
    if not sender:
        logger.warning("email not sent to %s: HIBR_SMTP_FROM sender is not set", to)
        return False, "email_not_configured"
    html_body = (
        '<div dir="rtl" style="font-family:sans-serif;line-height:1.7">'
        + html.escape(body).replace("\n", "<br>")
        + "</div>"
    )
    payload = {
        "sender": {"name": SENDER_NAME, "email": sender},
        "to": [{"email": to}],
        "subject": subject,
        "textContent": body,
        "htmlContent": html_body,
    }
    try:
        with httpx.Client(transport=_http_transport, timeout=20) as client:
            resp = client.post(
                BREVO_API_URL,
                headers={
                    "api-key": api_key,
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                json=payload,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("email to %s via Brevo API failed: %s", to, type(exc).__name__)
        return False, "brevo_api_unreachable"
    if resp.status_code >= 300:
        # Log status + Brevo's error code only; never the payload/key/code.
        detail = ""
        try:
            detail = str(resp.json().get("code", ""))[:60]
        except Exception:  # noqa: BLE001
            pass
        logger.warning("email to %s via Brevo API rejected: HTTP %s %s",
                       to, resp.status_code, detail)
        return False, f"brevo_api_error_{resp.status_code}"
    return True, None


def _send_via_smtp(to: str, subject: str, body: str) -> tuple[bool, str | None]:
    host = os.getenv("HIBR_SMTP_HOST", "").strip()
    port = int(os.getenv("HIBR_SMTP_PORT", "587") or 587)
    user = os.getenv("HIBR_SMTP_USER", "").strip()
    password = os.getenv("HIBR_SMTP_PASSWORD", "")
    sender = _sender_address() or user
    use_ssl = os.getenv("HIBR_SMTP_SSL", "").strip() == "1" or port == 465
    use_tls = os.getenv("HIBR_SMTP_TLS", "").strip() != "0" and not use_ssl

    msg = EmailMessage()
    msg["From"] = f"{SENDER_NAME} <{sender}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        if use_ssl:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as smtp:
                smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                if use_tls:
                    smtp.starttls(context=ssl.create_default_context())
                smtp.login(user, password)
                smtp.send_message(msg)
    except Exception as exc:  # noqa: BLE001
        logger.warning("email to %s failed: %s", to, exc)
        return False, str(exc)[:200]
    return True, None


def send_email(to: str, subject: str, body: str) -> tuple[bool, str | None]:
    """Send one email. Returns (sent, error_message).

    Brevo HTTP API when HIBR_BREVO_API_KEY is set (production on Render,
    where outbound SMTP is blocked); SMTP otherwise (local dev).
    """
    if os.getenv("HIBR_BREVO_API_KEY", "").strip():
        return _send_via_brevo(to, subject, body)
    if not smtp_configured():
        logger.warning("email not sent to %s: email is not configured "
                       "(HIBR_BREVO_API_KEY / HIBR_SMTP_*)", to)
        return False, "email_not_configured"
    return _send_via_smtp(to, subject, body)


def send_verification_code(to: str, username: str, code: str) -> tuple[bool, str | None]:
    body = (
        f"أهلًا {username}،\n\n"
        f"رمز تأكيد بريدك في حِبْر هو: {code}\n\n"
        "الرمز صالح لمدة 15 دقيقة. إن لم تطلب هذا الرمز فتجاهل هذه الرسالة.\n"
    )
    if dev_echo():
        logger.info("DEV email code for %s: %s", to, code)
    return send_email(to, "رمز تأكيد بريدك في حِبْر", body)


def send_new_chapter_email(to: str, username: str, manga_title: str, count: int) -> tuple[bool, str | None]:
    site = os.getenv("HIBR_PUBLIC_URL", "https://hibr.onrender.com").rstrip("/")
    body = (
        f"أهلًا {username}،\n\n"
        f"نزل {count} فصلًا جديدًا من «{manga_title}» في مكتبتك على حِبْر.\n"
        f"افتح الموقع للقراءة: {site}\n\n"
        "يمكنك إيقاف إشعارات البريد من ملفك الشخصي في أي وقت.\n"
    )
    return send_email(to, f"فصل جديد من «{manga_title}»", body)


def send_password_reset_code(to: str, username: str, code: str) -> tuple[bool, str | None]:
    body = (
        f"أهلًا {username}،\n\n"
        f"رمز إعادة تعيين كلمة مرورك في حِبْر هو: {code}\n\n"
        "الرمز صالح لمدة 15 دقيقة. إن لم تطلب إعادة التعيين فتجاهل هذه "
        "الرسالة، وكلمة مرورك لن تتغير.\n"
    )
    if dev_echo():
        logger.info("DEV password reset code for %s: %s", to, code)
    return send_email(to, "رمز إعادة تعيين كلمة المرور في حِبْر", body)
