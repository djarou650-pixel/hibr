"""Accounts, per-user progress isolation, and /api/home shape.

Run: python -m unittest tests.test_accounts_home -v
Network is mocked; uses a throw-away data dir.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-accounts-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import asq, models, response_cache  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


def seed_manga():
    with session_scope() as s:
        s.add(models.Manga(id="asq:one-piece", title="ون بيس", source="asq"))
        s.flush()
        ch = models.Chapter(
            manga_id="asq:one-piece", source_id="asq:one-piece:1", number="1",
            number_key="1", language="ar", status="ready", is_translated=True,
            pages_count=10, read=True, last_page=9,
            source_base_url="https://3asq.online/manga/one-piece/1/",
        )
        s.add(ch)
        s.flush()
        return ch.id


class AccountsHomeTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.chapter_id = seed_manga()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, username, password="password123"):
        return self.client.post("/api/auth/register", json={"username": username, "password": password, "email": f"{username}@example.com"})

    def test_register_login_me_logout_and_validation(self):
        self.assertEqual(self.register("ab").status_code, 400)
        self.assertEqual(self.register("reader1", "short").status_code, 400)
        r = self.register("reader1")
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["token"]
        self.assertEqual(self.register("reader1").status_code, 409)
        # password is hashed, never stored in plaintext
        with session_scope() as s:
            user = s.query(models.User).filter_by(username="reader1").one()
            self.assertTrue(user.password_hash.startswith("pbkdf2_sha256$"))
            self.assertNotIn("password123", user.password_hash)
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get("/api/auth/me", headers=headers).json()["user"]["username"], "reader1")
        self.assertIsNone(self.client.get("/api/auth/me").json()["user"])
        bad = self.client.post("/api/auth/login", json={"username": "reader1", "password": "wrong-password"})
        self.assertEqual(bad.status_code, 401)
        ok = self.client.post("/api/auth/login", json={"username": "reader1", "password": "password123"})
        self.assertEqual(ok.status_code, 200)
        self.client.post("/api/auth/logout", headers=headers)
        self.assertIsNone(self.client.get("/api/auth/me", headers=headers).json()["user"])

    def test_first_user_claims_legacy_second_starts_clean_and_progress_isolated(self):
        first = self.register("first").json()
        self.assertEqual(first["claimed_legacy"], 1)
        h1 = {"Authorization": f"Bearer {first['token']}"}
        lib1 = self.client.get("/api/library", headers=h1).json()
        self.assertEqual([i["id"] for i in lib1["items"]], ["asq:one-piece"])
        self.assertEqual(lib1["items"][0]["chapters_read"], 1)  # legacy progress claimed

        second = self.register("second").json()
        self.assertEqual(second["claimed_legacy"], 0)
        h2 = {"Authorization": f"Bearer {second['token']}"}
        self.assertEqual(self.client.get("/api/library", headers=h2).json()["items"], [])

        # guest cannot save progress or add to library
        self.assertEqual(
            self.client.post(f"/api/chapters/{self.chapter_id}/progress", json={"last_page": 3}).status_code, 401)
        self.assertEqual(
            self.client.post("/api/library", json={"manga_id": "asq:one-piece"}).status_code, 401)

        # second user reads a little; first user's progress is untouched
        r = self.client.post(
            f"/api/chapters/{self.chapter_id}/progress",
            json={"last_page": 3, "read": False}, headers=h2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["last_page"], 3)
        detail2 = self.client.get("/api/library/asq:one-piece", headers=h2).json()
        self.assertEqual(detail2["chapters"][0]["last_page"], 3)
        self.assertFalse(detail2["chapters"][0]["read"])
        detail1 = self.client.get("/api/library/asq:one-piece", headers=h1).json()
        self.assertTrue(detail1["chapters"][0]["read"])
        # reading auto-added it to second user's library + history
        hist2 = self.client.get("/api/me/history", headers=h2).json()
        self.assertEqual([i["id"] for i in hist2["items"]], ["asq:one-piece"])
        self.assertEqual(hist2["continue"][0]["last_page"], 3)

        # status/favorite are per user
        self.client.patch("/api/library/asq:one-piece",
                          json={"status": "completed", "favorite": True}, headers=h1)
        d1 = self.client.get("/api/library/asq:one-piece", headers=h1).json()
        d2 = self.client.get("/api/library/asq:one-piece", headers=h2).json()
        self.assertEqual((d1["user_status"], d1["favorite"]), ("completed", True))
        self.assertEqual((d2["user_status"], d2["favorite"]), ("reading", False))

    def test_home_shape_with_mocked_source(self):
        fake = [{"id": "asq:one-piece", "title": "ون بيس",
                 "cover_remote": "https://cdn.example/c.jpg", "source": "asq"}]
        user = self.register("homeuser").json()
        headers = {"Authorization": f"Bearer {user['token']}"}
        with mock.patch.object(asq, "browse_ordered", return_value=[dict(fake[0])]) as browse:
            data = self.client.get("/api/home", headers=headers).json()
        self.assertEqual({c.args[0] for c in browse.call_args_list}, {"views", "latest"})
        for key in ("featured", "popular", "latest", "continue", "library", "favorites", "genres"):
            self.assertIn(key, data)
        self.assertEqual(data["popular"][0]["id"], "asq:one-piece")
        self.assertTrue(data["popular"][0]["in_library"])  # claimed legacy
        self.assertTrue(data["genres"])
        # source failure still returns a usable home (catalog pool fallback);
        # clear the response cache to simulate its TTL having passed
        response_cache.clear()
        with mock.patch.object(asq, "browse_ordered", side_effect=asq.AsqError("down")):
            data = self.client.get("/api/home").json()
        self.assertEqual([i["id"] for i in data["popular"]], ["asq:one-piece"])
        self.assertTrue(data["source_error"])


if __name__ == "__main__":
    unittest.main()
