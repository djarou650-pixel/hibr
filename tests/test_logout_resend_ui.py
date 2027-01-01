"""Logout visibility + unverified-email resend (v22).

Static UI contract (header/profile/modal logout, resend entry points,
asset version) plus backend cooldown behaviour for re-submitting the
same unverified email. Run: python -m unittest tests.test_logout_resend_ui -v
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-logout-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
for _k in list(os.environ):
    if _k.startswith(("HIBR_SMTP_", "HIBR_BREVO")):
        del os.environ[_k]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import mailer  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

ROOT = Path(__file__).resolve().parents[1]


class LogoutResendUiTests(unittest.TestCase):
    def setUp(self):
        with session_scope() as s:
            for table in reversed(Base.metadata.sorted_tables):
                s.execute(table.delete())
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def test_logout_visible_in_header_profile_and_modal(self):
        index = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
        js = (ROOT / "frontend/app.js").read_text(encoding="utf-8")
        sw = (ROOT / "frontend/sw.js").read_text(encoding="utf-8")
        # Header button (hidden until logged in, toggled by updateAccountNav)
        self.assertIn('id="nav-logout"', index)
        self.assertIn("تسجيل الخروج", index)
        self.assertIn("getElementById('nav-logout')", js)
        self.assertIn("classList.toggle('hidden', !state.user)", js)
        self.assertIn("performLogout", js)
        # Profile settings big button + profile-actions button + modal button
        self.assertIn("profile-logout-btn", js)
        self.assertIn("profile-logout-sm", js)
        self.assertIn("const logout = logoutButton();", js)
        # Verification UI removed: no resend/verify prompts anywhere
        self.assertNotIn("'/auth/resend-code'", js)
        self.assertNotIn("تأكيد البريد / إعادة إرسال الرمز", js)
        self.assertNotIn("غير مؤكد", js)
        self.assertIn("البريد الإلكتروني (اختياري)", js)
        self.assertIn("chapter-search", js)
        # Asset version bumped everywhere
        self.assertIn("/app.js?v=24", index)
        self.assertIn("/styles.css?v=24", index)
        self.assertIn("/app.js?v=24", sw)
        self.assertIn("CACHE_VERSION = 'v14'", sw)

    def test_no_verification_and_logout_revokes(self):
        with mock.patch.object(mailer, "send_verification_code") as send:
            r = self.client.post("/api/auth/register", json={
                "username": "king2", "password": "password123",
                "email": "king2@gmail.com"})
            send.assert_not_called()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["user"]["email_verified"])
        h = {"Authorization": f"Bearer {r.json()['token']}"}
        resend = self.client.post("/api/auth/resend-code", headers=h)
        self.assertEqual(resend.status_code, 200, resend.text)
        self.assertFalse(resend.json()["required"])
        # Registering without any email also works and can log in
        r2 = self.client.post("/api/auth/register", json={
            "username": "noemail2", "password": "password123"})
        self.assertEqual(r2.status_code, 200, r2.text)
        login = self.client.post("/api/auth/login", json={
            "username": "noemail2", "password": "password123"})
        self.assertEqual(login.status_code, 200, login.text)
        # Logout revokes the session
        self.assertEqual(
            self.client.post("/api/auth/logout", headers=h).status_code, 200)
        me = self.client.get("/api/auth/me", headers=h).json()
        self.assertIsNone(me["user"])

if __name__ == "__main__":
    unittest.main()
