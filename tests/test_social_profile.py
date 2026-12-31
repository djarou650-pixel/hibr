"""Email verification, per-user notifications, avatar, levels, comments.

Run: python -m unittest tests.test_social_profile -v
SMTP is mocked / dev-echo; no network.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-social-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
for _k in list(os.environ):
    if _k.startswith("HIBR_SMTP_"):
        del os.environ[_k]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import asq, auth, mailer, models, pipeline  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


def seed():
    with session_scope() as s:
        s.add(models.Manga(id="asq:one-piece", title="ون بيس", source="asq"))
        s.flush()
        ch = models.Chapter(
            manga_id="asq:one-piece", source_id="asq:one-piece:1", number="1",
            number_key="1", language="ar", status="ready", is_translated=True,
            pages_count=10, source_base_url="https://example.invalid/manga/one-piece/1/",
        )
        s.add(ch)
        s.flush()
        return ch.id


class SocialProfileTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.chapter_id = seed()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, username, email=None, password="password123"):
        return self.client.post("/api/auth/register", json={
            "username": username, "password": password,
            "email": f"{username}@gmail.com" if email is None else email})

    def headers(self, token):
        return {"Authorization": f"Bearer {token}"}

    # -- email -------------------------------------------------------------
    def test_register_requires_valid_unique_email_and_code_verifies(self):
        self.assertEqual(self.register("noemail", email="").status_code, 400)
        self.assertEqual(self.register("bademail", email="not-an-email").status_code, 400)
        with mock.patch.object(mailer, "send_verification_code",
                               return_value=(True, None)) as send:
            r = self.register("reader1")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertFalse(data["user"]["email_verified"])
        self.assertTrue(data["email_verification"]["sent"])
        code = data["email_verification"]["dev_code"]  # dev echo only
        self.assertEqual(len(code), 6)
        send.assert_called_once()
        self.assertEqual(self.register("other", email="reader1@gmail.com").status_code, 409)
        h = self.headers(data["token"])
        # wrong code rejected, attempts counted, code stored hashed only
        bad = self.client.post("/api/auth/verify-email", json={"code": "000000"}, headers=h)
        if code == "000000":
            bad = self.client.post("/api/auth/verify-email", json={"code": "111111"}, headers=h)
        self.assertEqual(bad.status_code, 400)
        with session_scope() as s:
            row = s.query(models.EmailCode).one()
            self.assertNotEqual(row.code_hash, code)
            self.assertEqual(row.attempts, 1)
        ok = self.client.post("/api/auth/verify-email", json={"code": code}, headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertTrue(ok.json()["user"]["email_verified"])
        # login by email works
        login = self.client.post("/api/auth/login", json={
            "username": "reader1@gmail.com", "password": "password123"})
        self.assertEqual(login.status_code, 200, login.text)

    def test_resend_cooldown_and_unconfigured_smtp_still_registers(self):
        r = self.register("reader2")  # no SMTP env -> not sent, account works
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["email_verification"]["sent"])
        self.assertFalse(r.json()["email_verification"]["configured"])
        h = self.headers(r.json()["token"])
        resend = self.client.post("/api/auth/resend-code", headers=h)
        self.assertEqual(resend.status_code, 429, resend.text)

    def test_legacy_account_without_email_can_add_and_verify(self):
        with session_scope() as s:
            user = models.User(username="legacy", password_hash=auth.hash_password("password123"))
            s.add(user)
            s.flush()
            token = auth.create_session(s, user)
        h = self.headers(token)
        me = self.client.get("/api/auth/me", headers=h).json()["user"]
        self.assertIsNone(me["email"])
        r = self.client.post("/api/me/email", json={"email": "legacy@gmail.com"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        code = r.json()["email_verification"]["dev_code"]
        ok = self.client.post("/api/auth/verify-email", json={"code": code}, headers=h)
        self.assertTrue(ok.json()["user"]["email_verified"])

    # -- notifications -----------------------------------------------------
    def test_new_chapter_notifications_per_follower_no_dupes_isolated(self):
        a = self.register("follower").json()
        b = self.register("bystander").json()
        ha, hb = self.headers(a["token"]), self.headers(b["token"])
        with session_scope() as s:
            uid = s.query(models.User).filter_by(username="follower").one().id
            entry = s.query(models.UserManga).filter_by(
                user_id=uid, manga_id="asq:one-piece").one()  # claimed legacy
            entry.favorite = True
        created = pipeline.notify_new_chapters("asq:one-piece", "ون بيس", 1, [self.chapter_id])
        self.assertEqual(created, 1)
        again = pipeline.notify_new_chapters("asq:one-piece", "ون بيس", 1, [self.chapter_id])
        self.assertEqual(again, 0)  # dedupe
        na = self.client.get("/api/notifications", headers=ha).json()
        nb = self.client.get("/api/notifications", headers=hb).json()
        self.assertEqual((len(na["items"]), na["unread"]), (1, 1))
        self.assertEqual(nb["items"], [])
        self.assertNotIn("العاشق", na["items"][0]["title"] + na["items"][0]["body"])
        # marking read is scoped to the owner
        self.client.post("/api/notifications/read", json={"all": True}, headers=hb)
        self.assertEqual(self.client.get("/api/notifications", headers=ha).json()["unread"], 1)
        self.client.post("/api/notifications/read", json={"all": True}, headers=ha)
        self.assertEqual(self.client.get("/api/notifications", headers=ha).json()["unread"], 0)

    # -- avatar + profile + levels ----------------------------------------
    def test_avatar_validation_upload_serve_delete(self):
        a = self.register("picuser").json()
        h = self.headers(a["token"])
        bad = self.client.post("/api/me/avatar", headers=h,
                               files={"file": ("x.png", b"not an image", "image/png")})
        self.assertEqual(bad.status_code, 400)
        big = self.client.post("/api/me/avatar", headers=h,
                               files={"file": ("x.png", PNG_1PX + b"\0" * (2 * 1024 * 1024), "image/png")})
        self.assertEqual(big.status_code, 400)
        ok = self.client.post("/api/me/avatar", headers=h,
                              files={"file": ("me.png", PNG_1PX, "image/png")})
        self.assertEqual(ok.status_code, 200, ok.text)
        url = ok.json()["user"]["avatar_url"]
        self.assertTrue(url.startswith("/api/users/"))
        served = self.client.get(url.split("?")[0])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served.headers["content-type"], "image/png")
        self.assertEqual(served.content, PNG_1PX)
        self.client.delete("/api/me/avatar", headers=h)
        self.assertEqual(self.client.get(url.split("?")[0]).status_code, 404)

    def test_levels_and_profile_stats(self):
        self.assertEqual(auth.reading_level(0)["title"], "مبتدئ")
        self.assertEqual(auth.reading_level(50)["title"], "شغوف")
        self.assertEqual(auth.reading_level(1499)["next_title"], "إمبراطور القراءة")
        top = auth.reading_level(1500)
        self.assertEqual((top["title"], top["progress_pct"], top["next_title"]),
                         ("إمبراطور القراءة", 100, None))
        a = self.register("leveluser").json()  # first user claims legacy manga
        h = self.headers(a["token"])
        self.client.post(f"/api/chapters/{self.chapter_id}/progress",
                         json={"last_page": 9, "read": True}, headers=h)
        profile = self.client.get("/api/me/profile", headers=h).json()
        self.assertEqual(profile["stats"]["chapters_read"], 1)
        self.assertEqual(profile["stats"]["pages_read"], 10)
        self.assertEqual(profile["stats"]["library_count"], 1)
        self.assertEqual(profile["level"]["title"], "مبتدئ")
        self.assertEqual(profile["level"]["remaining"], 9)
        patched = self.client.patch("/api/me/profile", json={"notify_email": False}, headers=h)
        self.assertFalse(patched.json()["user"]["notify_email"])

    # -- comments ----------------------------------------------------------
    def test_comments_crud_permissions_rate_and_plain_text(self):
        a = self.register("commenter").json()
        b = self.register("stranger").json()
        ha, hb = self.headers(a["token"]), self.headers(b["token"])
        url = "/api/manga/asq:one-piece/comments"
        self.assertEqual(self.client.post(url, json={"body": "hi"}).status_code, 401)
        self.assertEqual(self.client.post(url, json={"body": "  "}, headers=ha).status_code, 400)
        self.assertEqual(
            self.client.post(url, json={"body": "x" * 1001}, headers=ha).status_code, 400)
        payload = "<script>alert(1)</script> فصل رائع!"
        r = self.client.post(url, json={"body": payload, "chapter_id": self.chapter_id}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        comment = r.json()
        self.assertEqual(comment["body"], payload)  # stored/returned as plain text
        self.assertTrue(comment["mine"])
        self.assertEqual(comment["user"]["level_title"], "مبتدئ")
        listed = self.client.get(url, headers=hb).json()
        self.assertEqual(listed["total"], 1)
        self.assertFalse(listed["items"][0]["mine"])
        # only the author can delete
        self.assertEqual(
            self.client.delete(f"/api/comments/{comment['id']}", headers=hb).status_code, 403)
        # rate limit: 5/minute (1 already posted)
        for i in range(4):
            self.assertEqual(
                self.client.post(url, json={"body": f"c{i}"}, headers=ha).status_code, 200)
        self.assertEqual(
            self.client.post(url, json={"body": "too fast"}, headers=ha).status_code, 429)
        self.assertEqual(
            self.client.delete(f"/api/comments/{comment['id']}", headers=ha).status_code, 200)
        self.assertEqual(self.client.get(url).json()["total"], 4)


if __name__ == "__main__":
    unittest.main()
