"""Outbound email via stdlib smtplib (Gmail SMTP or any provider).

Configured purely by environment variables so the owner can plug in a
Gmail app-password on Render without code changes:

    HIBR_SMTP_HOST      e.g. smtp.gmail.com
    HIBR_SMTP_PORT      587 (STARTTLS, default) or 465 (SSL)
    HIBR_SMTP_USER      full mailbox address used to log in
    HIBR_SMTP_PASSWORD  app password (never the account password)
    HIBR_SMTP_FROM      optional From header (defaults to HIBR_SMTP_USER)
    HIBR_SMTP_TLS       1/0 force STARTTLS (default: on unless port 465)
    HIBR_SMTP_SSL       1 to force implicit SSL
    HIBR_PUBLIC_URL     public site URL used in notification emails

If SMTP is not configured nothing is sent and callers are told so; accounts
still work with an unverified email. HIBR_EMAIL_DEV_ECHO=1 is a local-dev
only flag that lets the API/log show the verification code for testing.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

logger = logging.getLogger("hibr.mailer")


def dev_echo() -> bool:
    return os.getenv("HIBR_EMAIL_DEV_ECHO", "").strip() == "1"


def smtp_configured() -> bool:
    return bool(
        os.getenv("HIBR_SMTP_HOST", "").strip()
        and os.getenv("HIBR_SMTP_USER", "").strip()
        and os.getenv("HIBR_SMTP_PASSWORD", "").strip()
    )


def send_email(to: str, subject: str, body: str) -> tuple[bool, str | None]:
    """Send one plain-text email. Returns (sent, error_message)."""
    if not smtp_configured():
        logger.warning("email not sent to %s: SMTP is not configured (HIBR_SMTP_*)", to)
        return False, "email_not_configured"
    host = os.getenv("HIBR_SMTP_HOST", "").strip()
    port = int(os.getenv("HIBR_SMTP_PORT", "587") or 587)
    user = os.getenv("HIBR_SMTP_USER", "").strip()
    password = os.getenv("HIBR_SMTP_PASSWORD", "")
    sender = os.getenv("HIBR_SMTP_FROM", "").strip() or user
    use_ssl = os.getenv("HIBR_SMTP_SSL", "").strip() == "1" or port == 465
    use_tls = os.getenv("HIBR_SMTP_TLS", "").strip() != "0" and not use_ssl

    msg = EmailMessage()
    msg["From"] = f"حِبْر <{sender}>" if "<" not in sender else sender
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
