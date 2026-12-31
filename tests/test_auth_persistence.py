"""Regression: accounts must survive logout/reload and DATABASE_URL must be read.

Root cause of "registered then told to register again" on Render free:
config read only HIBR_DATABASE_URL while Render/hosts provide DATABASE_URL,
so the app silently fell back to ephemeral SQLite and every deploy wiped
all accounts. These tests pin the fix plus the professional auth flow.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="hibr-auth-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


class AuthPersistenceTests(unittest.TestCase):
    def setUp(self):
        with session_scope() as s:
            for table in reversed(Base.metadata.sorted_tables):
                s.execute(table.delete())
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, username="Osama17", password="password123"):
        return self.client.post("/api/auth/register", json={
            "username": username, "password": password,
            "email": f"{username.lower()}@example.com"})

    def test_config_accepts_plain_database_url(self):
        # The exact Render bug: hosts inject DATABASE_URL, not HIBR_*.
        import importlib
        from app import config
        old = {k: os.environ.get(k) for k in ("HIBR_DATABASE_URL", "DATABASE_URL")}
        try:
            os.environ.pop("HIBR_DATABASE_URL", None)
            os.environ["DATABASE_URL"] = "postgresql://u:p@host/db"
            importlib.reload(config)
            self.assertEqual(config.DATABASE_URL, "postgresql://u:p@host/db")
            os.environ["HIBR_DATABASE_URL"] = "sqlite:///explicit.db"
            importlib.reload(config)
            self.assertEqual(config.DATABASE_URL, "sqlite:///explicit.db")
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            importlib.reload(config)

    def test_register_logout_login_reload_flow(self):
        r = self.register()
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        # auto-login + reload (auth/me) keeps the account
        self.assertEqual(self.client.get("/api/auth/me", headers=headers)
                         .json()["user"]["username"], "Osama17")
        # logout revokes
        self.assertEqual(self.client.post("/api/auth/logout", headers=headers).status_code, 200)
        self.assertIsNone(self.client.get("/api/auth/me", headers=headers).json()["user"])
        # login again: username case-insensitive, email too
        for identifier in ("Osama17", "osama17", "OSAMA17", "osama17@example.com"):
            r = self.client.post("/api/auth/login", json={
                "username": identifier, "password": "password123"})
            self.assertEqual(r.status_code, 200, (identifier, r.text))
        # wrong password: clear generic Arabic error, no account leak
        r = self.client.post("/api/auth/login", json={
            "username": "Osama17", "password": "wrong-password"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("غير صحيحة", r.json()["detail"])

    def test_duplicate_username_case_insensitive(self):
        self.assertEqual(self.register("Osama17").status_code, 200)
        r = self.client.post("/api/auth/register", json={
            "username": "osama17", "password": "password123",
            "email": "other@example.com"})
        self.assertEqual(r.status_code, 409)

    def test_auth_endpoints_no_store_and_health_reports_db(self):
        r = self.register()
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        token = r.json()["token"]
        r = self.client.get("/api/auth/me",
                            headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        health = self.client.get("/api/health").json()
        self.assertIn(health["db"], ("sqlite", "postgres"))
        self.assertEqual(health["db_persistent"], health["db"] == "postgres")

    def test_remember_me_session_duration(self):
        self.register()
        from app import models
        from sqlalchemy import select
        for remember, min_days in ((True, 80), (False, 0)):
            r = self.client.post("/api/auth/login", json={
                "username": "Osama17", "password": "password123",
                "remember": remember})
            self.assertEqual(r.status_code, 200, r.text)
            with session_scope() as s:
                row = s.scalar(select(models.UserSession)
                               .order_by(models.UserSession.id.desc()))
                days = (row.expires_at - models.utcnow()).days
            if remember:
                self.assertGreaterEqual(days, min_days)
            else:
                self.assertLessEqual(days, 1)


if __name__ == "__main__":
    unittest.main()
