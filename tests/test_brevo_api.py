"""Brevo HTTP API email path (Render free blocks outbound SMTP)."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
for _k in list(os.environ):
    if _k.startswith(("HIBR_SMTP_", "HIBR_BREVO_")) or _k == "HIBR_EMAIL_DEV_ECHO":
        del os.environ[_k]

import httpx  # noqa: E402

from app import mailer  # noqa: E402

API_ENV = {
    "HIBR_BREVO_API_KEY": "test-api-key",
    "HIBR_SMTP_FROM": "hibr.manga@gmail.com",
}


class BrevoApiTests(unittest.TestCase):
    def tearDown(self):
        mailer._http_transport = None

    def test_api_path_payload_and_headers(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["api_key"] = request.headers.get("api-key")
            seen["payload"] = json.loads(request.content)
            return httpx.Response(201, json={"messageId": "x"})

        mailer._http_transport = httpx.MockTransport(handler)
        with mock.patch.dict(os.environ, API_ENV, clear=False), \
                mock.patch.object(mailer.smtplib, "SMTP") as smtp:
            self.assertTrue(mailer.email_configured())
            sent, error = mailer.send_verification_code(
                "reader@example.com", "قارئ", "123456")
        self.assertTrue(sent)
        self.assertIsNone(error)
        smtp.assert_not_called()
        self.assertEqual(seen["url"], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(seen["api_key"], "test-api-key")
        payload = seen["payload"]
        self.assertEqual(payload["sender"],
                         {"name": "حبر", "email": "hibr.manga@gmail.com"})
        self.assertEqual(payload["to"], [{"email": "reader@example.com"}])
        self.assertIn("رمز تأكيد", payload["subject"])
        self.assertIn("123456", payload["textContent"])
        self.assertIn("123456", payload["htmlContent"])

    def test_api_failure_handled_gracefully_without_leaking(self):
        mailer._http_transport = httpx.MockTransport(
            lambda request: httpx.Response(
                401, json={"code": "unauthorized", "message": "bad key"}))
        with mock.patch.dict(os.environ, API_ENV, clear=False), \
                self.assertLogs("hibr.mailer", level="WARNING") as logs:
            sent, error = mailer.send_verification_code(
                "reader@example.com", "قارئ", "654321")
        self.assertFalse(sent)
        self.assertEqual(error, "brevo_api_error_401")
        joined = "\n".join(logs.output)
        self.assertNotIn("654321", joined)
        self.assertNotIn("test-api-key", joined)

    def test_api_network_error_handled(self):
        def handler(request):
            raise httpx.ConnectError("boom", request=request)

        mailer._http_transport = httpx.MockTransport(handler)
        with mock.patch.dict(os.environ, API_ENV, clear=False):
            sent, error = mailer.send_email("a@b.com", "s", "body")
        self.assertFalse(sent)
        self.assertEqual(error, "brevo_api_unreachable")

    def test_api_key_without_sender_not_configured(self):
        env = {"HIBR_BREVO_API_KEY": "k"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("HIBR_SMTP_FROM", None)
            os.environ.pop("HIBR_SMTP_USER", None)
            self.assertFalse(mailer.email_configured())
            sent, error = mailer.send_email("a@b.com", "s", "body")
        self.assertFalse(sent)
        self.assertEqual(error, "email_not_configured")

    def test_smtp_fallback_unchanged_without_api_key(self):
        env = {
            "HIBR_SMTP_HOST": "smtp.example.com",
            "HIBR_SMTP_PORT": "587",
            "HIBR_SMTP_USER": "me@example.com",
            "HIBR_SMTP_PASSWORD": "app-pass",
            "HIBR_SMTP_FROM": "hibr.manga@gmail.com",
        }
        smtp_instance = mock.MagicMock()
        with mock.patch.dict(os.environ, env, clear=False), \
                mock.patch.object(mailer.smtplib, "SMTP") as smtp_cls:
            os.environ.pop("HIBR_BREVO_API_KEY", None)
            smtp_cls.return_value.__enter__.return_value = smtp_instance
            self.assertTrue(mailer.email_configured())
            sent, error = mailer.send_email("a@b.com", "موضوع", "نص")
        self.assertTrue(sent)
        self.assertIsNone(error)
        smtp_cls.assert_called_once()
        smtp_instance.login.assert_called_once_with("me@example.com", "app-pass")
        msg = smtp_instance.send_message.call_args[0][0]
        self.assertIn("hibr.manga@gmail.com", msg["From"])
        self.assertEqual(msg["To"], "a@b.com")

    def test_unconfigured(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in list(os.environ):
                if key.startswith(("HIBR_SMTP_", "HIBR_BREVO_")):
                    del os.environ[key]
            self.assertFalse(mailer.email_configured())
            sent, error = mailer.send_email("a@b.com", "s", "body")
        self.assertFalse(sent)
        self.assertEqual(error, "email_not_configured")


if __name__ == "__main__":
    unittest.main()
