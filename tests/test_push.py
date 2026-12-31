"""Web Push (VAPID) subscriptions + generated icons + branded 404 + ETags.

Run: python -m unittest tests.test_push -v
No network: the pywebpush sender (push._send_one) is mocked.
"""
import atexit
import base64
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-push-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
os.environ.pop("HIBR_ADMIN_USERNAME", None)
os.environ.pop("HIBR_PUBLIC_URL", None)
os.environ.pop("HIBR_VAPID_SUBJECT", None)
for _k in list(os.environ):
    if _k.startswith("HIBR_SMTP_") or _k.startswith("HIBR_BREVO"):
        del os.environ[_k]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import icons, main as main_module, models, pipeline, push  # noqa: E402
from app.config import COVERS_DIR  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

MANGA_ID = "asq:push-test"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


# A syntactically valid subscription: uncompressed P-256 point + 16-byte auth.
P256DH = b64url(b"\x04" + bytes(range(64)))
AUTH = b64url(bytes(range(16)))
ENDPOINT = "https://push.example.com/send/abc123"


def subscription(endpoint=ENDPOINT, p256dh=P256DH, auth=AUTH):
    return {"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}}


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())


def seed():
    with session_scope() as s:
        s.add(models.Manga(id=MANGA_ID, title="عمل الاختبار", source="asq",
                           cover_file="push-test-cover.jpg"))
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    (COVERS_DIR / "push-test-cover.jpg").write_bytes(b"\xff\xd8\xff" + b"cover" * 64)


class PushTests(unittest.TestCase):
    def setUp(self):
        reset()
        seed()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, username):
        r = self.client.post("/api/auth/register", json={
            "username": username, "password": "password123",
            "email": f"{username}@gmail.com"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    @staticmethod
    def headers(token):
        return {"Authorization": f"Bearer {token}"}

    def subscribe(self, token, **kwargs):
        return self.client.post("/api/push/subscribe",
                                json=subscription(**kwargs),
                                headers=self.headers(token))

    # -- VAPID keys ---------------------------------------------------------
    def test_vapid_keys_generated_persisted_and_reused(self):
        private1, public1 = push.ensure_vapid_keys()
        self.assertTrue(private1.startswith("-----BEGIN PRIVATE KEY-----"))
        self.assertEqual(len(push._b64url_decode(public1)), 65)
        self.assertEqual(push._b64url_decode(public1)[0], 0x04)

        private2, public2 = push.ensure_vapid_keys()
        self.assertEqual((private1, public1), (private2, public2))

        with session_scope() as s:
            self.assertEqual(s.get(models.Setting, "vapid_private_pem").value,
                             private1)
            self.assertEqual(s.get(models.Setting, "vapid_public_key").value,
                             public1)

        # Public endpoint (no auth) serves the same key.
        r = self.client.get("/api/push/vapid-public-key")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"public_key": public1, "configured": True})

    def test_vapid_public_key_repaired_from_private(self):
        _private, public = push.ensure_vapid_keys()
        with session_scope() as s:
            s.get(models.Setting, "vapid_public_key").value = "bogus"
        self.assertEqual(push.ensure_vapid_keys()[1], public)

    # -- subscribe / unsubscribe / status -----------------------------------
    def test_subscribe_status_unsubscribe_flow(self):
        user = self.register("pusher")
        h = self.headers(user["token"])

        self.assertEqual(self.client.post(
            "/api/push/subscribe", json=subscription()).status_code, 401)
        self.assertEqual(self.client.get("/api/push/status").status_code, 401)
        self.assertEqual(self.client.post(
            "/api/push/unsubscribe",
            json={"endpoint": ENDPOINT}).status_code, 401)

        status = self.client.get("/api/push/status", headers=h).json()
        self.assertEqual(status, {"subscribed": False, "count": 0})

        r = self.subscribe(user["token"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["subscribed"])

        status = self.client.get("/api/push/status", headers=h).json()
        self.assertEqual(status, {"subscribed": True, "count": 1})
        status = self.client.get("/api/push/status", headers=h,
                                 params={"endpoint": ENDPOINT}).json()
        self.assertTrue(status["subscribed"])
        status = self.client.get(
            "/api/push/status", headers=h,
            params={"endpoint": "https://push.example.com/other"}).json()
        self.assertFalse(status["subscribed"])
        self.assertEqual(status["count"], 1)

        # Re-subscribing the same endpoint upserts, never duplicates.
        self.assertEqual(self.subscribe(user["token"]).status_code, 200)
        with session_scope() as s:
            self.assertEqual(s.query(models.PushSubscription).count(), 1)

        r = self.client.post("/api/push/unsubscribe",
                             json={"endpoint": ENDPOINT}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["removed"])
        self.assertFalse(self.client.get(
            "/api/push/status", headers=h).json()["subscribed"])

    def test_subscribe_validation_and_reassignment(self):
        first = self.register("firstpush")
        second = self.register("secondpush")
        h = self.headers(first["token"])

        bad_payloads = [
            subscription(endpoint="http://push.example.com/x"),   # not https
            subscription(endpoint="not-a-url"),
            subscription(endpoint=""),
            subscription(p256dh=b64url(b"\x04" + b"x" * 10)),     # too short
            subscription(p256dh=b64url(b"\x02" + bytes(64))),     # not uncompressed
            subscription(auth=b64url(b"short")),
            subscription(p256dh="!!!not-base64!!!"),
            {"endpoint": ENDPOINT},                                # no keys
        ]
        for payload in bad_payloads:
            r = self.client.post("/api/push/subscribe", json=payload, headers=h)
            self.assertEqual(r.status_code, 400, payload)
            self.assertIn("الإشعارات", r.json()["detail"])
        with session_scope() as s:
            self.assertEqual(s.query(models.PushSubscription).count(), 0)

        # Same device, new account: the row moves to the current user.
        self.assertEqual(self.subscribe(first["token"]).status_code, 200)
        self.assertEqual(self.subscribe(second["token"]).status_code, 200)
        with session_scope() as s:
            rows = s.query(models.PushSubscription).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].user_id, second["user"]["id"])
        self.assertFalse(self.client.get(
            "/api/push/status", headers=h).json()["subscribed"])

        # Unsubscribe only deletes one's own subscription.
        r = self.client.post("/api/push/unsubscribe",
                             json={"endpoint": ENDPOINT}, headers=h)
        self.assertFalse(r.json()["removed"])
        with session_scope() as s:
            self.assertEqual(s.query(models.PushSubscription).count(), 1)

    # -- sending --------------------------------------------------------------
    def _follow(self, user_id):
        # The first account may already follow it via the legacy-library claim.
        with session_scope() as s:
            exists = s.query(models.UserManga).filter_by(
                user_id=user_id, manga_id=MANGA_ID).first()
            if exists is None:
                s.add(models.UserManga(user_id=user_id, manga_id=MANGA_ID,
                                       favorite=True))

    def test_notify_new_chapters_pushes_only_followers_and_dedupes(self):
        follower = self.register("follower")
        bystander = self.register("bystander")
        self._follow(follower["user"]["id"])
        self.assertEqual(self.subscribe(follower["token"]).status_code, 200)
        self.assertEqual(self.subscribe(
            bystander["token"],
            endpoint="https://push.example.com/send/other").status_code, 200)

        with mock.patch.object(push, "_send_one") as send:
            created = pipeline.notify_new_chapters(
                MANGA_ID, "عمل الاختبار", 2, chapter_ids=[101, 102])
            self.assertEqual(created, 1)
            deadline = time.time() + 5
            while send.call_count < 1 and time.time() < deadline:
                time.sleep(0.02)
            self.assertEqual(send.call_count, 1)
            info, payload_json, private_pem = send.call_args.args
            self.assertEqual(info["endpoint"], ENDPOINT)  # follower only
            self.assertEqual(info["keys"], {"p256dh": P256DH, "auth": AUTH})
            payload = json.loads(payload_json)
            self.assertIn("عمل الاختبار", payload["title"])
            self.assertEqual(payload["url"], f"#/manga/{MANGA_ID}")
            self.assertEqual(payload["tag"],
                             f"new_chapter:{MANGA_ID}:102")
            self.assertTrue(private_pem.startswith("-----BEGIN PRIVATE KEY-----"))

            # Same chapters again: notification dedupe also dedupes push.
            created = pipeline.notify_new_chapters(
                MANGA_ID, "عمل الاختبار", 2, chapter_ids=[101, 102])
            self.assertEqual(created, 0)
            time.sleep(0.3)
            self.assertEqual(send.call_count, 1)

    def test_dead_subscription_cleaned_up_on_410(self):
        from pywebpush import WebPushException

        user = self.register("deadpush")
        self.assertEqual(self.subscribe(user["token"]).status_code, 200)

        gone = WebPushException("gone")
        gone.response = mock.Mock(status_code=410)
        with mock.patch.object(push, "_send_one", side_effect=gone):
            sent = push.send_push_to_user(user["user"]["id"], "عنوان", "نص",
                                          url="#/manga/x", tag="t")
        self.assertEqual(sent, 0)
        with session_scope() as s:
            self.assertEqual(s.query(models.PushSubscription).count(), 0)

    def test_send_failures_never_raise_and_keep_subscription(self):
        user = self.register("flakypush")
        self.assertEqual(self.subscribe(user["token"]).status_code, 200)

        boom = RuntimeError("network down")
        with mock.patch.object(push, "_send_one", side_effect=boom):
            self.assertEqual(push.send_push_to_user(
                user["user"]["id"], "عنوان", "نص"), 0)
        with session_scope() as s:
            self.assertEqual(s.query(models.PushSubscription).count(), 1)

        # No subscriptions / unknown user: quietly zero.
        self.assertEqual(push.send_push_to_user(999999, "t", "b"), 0)

    # -- generated icons ------------------------------------------------------
    def test_generated_icon_png_magic_and_dimensions(self):
        for size in (192, 512):
            data = icons.generated_icon_png(size)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            width, height = struct.unpack(">II", data[16:24])
            self.assertEqual((width, height), (size, size))
            # Cached: same object back.
            self.assertIs(icons.generated_icon_png(size), data)

    def test_icon_served_generated_when_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(main_module, "FRONTEND_DIR", Path(tmp)):
                for size in (192, 512):
                    r = self.client.get(f"/icon-{size}.png")
                    self.assertEqual(r.status_code, 200, r.text)
                    self.assertEqual(r.headers["content-type"], "image/png")
                    self.assertTrue(r.content.startswith(b"\x89PNG\r\n\x1a\n"))
                    width, height = struct.unpack(">II", r.content[16:24])
                    self.assertEqual((width, height), (size, size))
                    etag = r.headers.get("etag")
                    self.assertTrue(etag)
                    r2 = self.client.get(f"/icon-{size}.png",
                                         headers={"If-None-Match": etag})
                    self.assertEqual(r2.status_code, 304)

    # -- branded 404 ------------------------------------------------------------
    def test_404_html_for_navigation_json_for_api(self):
        r = self.client.get("/no-such-page",
                            headers={"Accept": "text/html,application/xhtml+xml"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn('dir="rtl"', r.text)
        self.assertIn("الصفحة غير موجودة", r.text)
        self.assertIn("حِبْر", r.text)
        self.assertIn('href="/"', r.text)

        # API paths keep JSON even for browser-like Accept headers.
        r = self.client.get("/api/no-such-thing",
                            headers={"Accept": "text/html"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("application/json", r.headers["content-type"])
        self.assertIn("detail", r.json())

        # Non-navigation requests to unknown pages keep JSON too.
        r = self.client.get("/no-such-page",
                            headers={"Accept": "application/json"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("application/json", r.headers["content-type"])
        # Non-GET unknown paths are answered by the static mount (405),
        # still JSON rather than the HTML page.
        r = self.client.post("/no-such-page",
                             headers={"Accept": "text/html"})
        self.assertIn(r.status_code, (404, 405))
        self.assertIn("application/json", r.headers["content-type"])

    # -- cover ETag / 304 ---------------------------------------------------------
    def test_cover_etag_304(self):
        r = self.client.get(f"/api/covers/{MANGA_ID}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"],
                         "public, max-age=604800, immutable")
        etag = r.headers.get("etag")
        self.assertTrue(etag)

        r2 = self.client.get(f"/api/covers/{MANGA_ID}",
                             headers={"If-None-Match": etag})
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.content, b"")
        self.assertEqual(r2.headers.get("etag"), etag)

        # Weak validators and lists also match; a stale tag re-serves.
        r3 = self.client.get(f"/api/covers/{MANGA_ID}",
                             headers={"If-None-Match": f'"stale", W/{etag}'})
        self.assertEqual(r3.status_code, 304)
        r4 = self.client.get(f"/api/covers/{MANGA_ID}",
                             headers={"If-None-Match": '"stale"'})
        self.assertEqual(r4.status_code, 200)

    def test_page_and_avatar_etag_304(self):
        # Chapter page (Arabic file already on disk: no network fetch).
        with session_scope() as s:
            chapter = models.Chapter(manga_id=MANGA_ID, source_id="push-1",
                                     number="1", number_key="1",
                                     pages_count=1)
            s.add(chapter)
            s.flush()
            chapter_id = chapter.id
            s.add(models.Page(chapter_id=chapter_id, index=0,
                              filename="000.jpg", ar_filename="ar/000.jpg"))
        page_path = pipeline.chapter_dir(chapter_id) / "ar" / "000.jpg"
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_bytes(b"\xff\xd8\xff" + b"page" * 200)

        r = self.client.get(f"/api/chapters/{chapter_id}/pages/0")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["cache-control"],
                         "private, max-age=604800, immutable")
        etag = r.headers.get("etag")
        self.assertTrue(etag)
        r2 = self.client.get(f"/api/chapters/{chapter_id}/pages/0",
                             headers={"If-None-Match": etag})
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.content, b"")

        # Avatar.
        user = self.register("etagavatar")
        png_1px = bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
            "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")
        up = self.client.post("/api/me/avatar",
                              headers=self.headers(user["token"]),
                              files={"file": ("me.png", png_1px, "image/png")})
        self.assertEqual(up.status_code, 200, up.text)
        url = up.json()["user"]["avatar_url"].split("?")[0]
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["cache-control"], "public, max-age=86400")
        etag = r.headers.get("etag")
        self.assertTrue(etag)
        r2 = self.client.get(url, headers={"If-None-Match": etag})
        self.assertEqual(r2.status_code, 304)


if __name__ == "__main__":
    unittest.main()
