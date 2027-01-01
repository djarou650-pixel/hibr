"""Reading lists, weekly challenge/badges, chapter comments, admin stats.

Run: python -m unittest tests.test_lists_challenge -v
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="hibr-lists-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import models  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

FRONTEND = Path(__file__).resolve().parents[1] / "frontend"


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())


def seed():
    with session_scope() as s:
        s.add(models.Manga(id="asq:one-piece", title="ون بيس", source="asq"))
        s.add(models.Manga(id="asq:bleach", title="بليتش", source="asq"))
        s.flush()
        ids = []
        for n in ("1", "2"):
            ch = models.Chapter(
                manga_id="asq:one-piece", source_id=f"asq:one-piece:{n}",
                number=n, number_key=n, language="ar", status="ready",
                is_translated=True, pages_count=10,
                source_base_url="https://example.invalid/manga/one-piece/1/")
            s.add(ch)
            s.flush()
            ids.append(ch.id)
        return ids


class ListsChallengeTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.chapter_ids = seed()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def register(self, username):
        r = self.client.post("/api/auth/register", json={
            "username": username, "password": "password123"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def test_lists_crud_share_and_privacy(self):
        h = self.register("king")          # first account = admin
        h2 = self.register("reader2")
        # guests cannot create lists
        self.assertEqual(self.client.post(
            "/api/me/lists", json={"title": "x"}).status_code, 401)
        r = self.client.post("/api/me/lists", headers=h, json={
            "title": "أفضل ما قرأت", "description": "قائمتي", "is_public": True})
        self.assertEqual(r.status_code, 200, r.text)
        lst = r.json()
        self.assertTrue(lst["share_token"])
        self.assertEqual(lst["items_count"], 0)
        # add items (idempotent), unknown manga 404
        r = self.client.post(f"/api/me/lists/{lst['id']}/items", headers=h,
                             json={"manga_id": "asq:one-piece"})
        self.assertEqual(r.json()["items_count"], 1)
        r = self.client.post(f"/api/me/lists/{lst['id']}/items", headers=h,
                             json={"manga_id": "asq:one-piece"})
        self.assertEqual(r.json()["items_count"], 1)
        self.assertEqual(self.client.post(
            f"/api/me/lists/{lst['id']}/items", headers=h,
            json={"manga_id": "asq:nope"}).status_code, 404)
        # other users cannot modify my list
        self.assertEqual(self.client.patch(
            f"/api/me/lists/{lst['id']}", headers=h2,
            json={"title": "سرقة"}).status_code, 404)
        # public share view for guests, source name hidden
        pub = self.client.get(f"/api/lists/{lst['share_token']}")
        self.assertEqual(pub.status_code, 200, pub.text)
        self.assertEqual(pub.json()["owner"]["username"], "king")
        self.assertEqual(pub.json()["items"][0]["id"], "asq:one-piece")
        self.assertNotIn("source", pub.json()["items"][0])
        # make private: guests/other users 404, owner still sees it
        self.client.patch(f"/api/me/lists/{lst['id']}", headers=h,
                          json={"is_public": False})
        self.assertEqual(self.client.get(
            f"/api/lists/{lst['share_token']}").status_code, 404)
        self.assertEqual(self.client.get(
            f"/api/lists/{lst['share_token']}", headers=h2).status_code, 404)
        own = self.client.get(f"/api/lists/{lst['share_token']}", headers=h)
        self.assertEqual(own.status_code, 200)
        self.assertTrue(own.json()["is_owner"])
        # remove item + delete list
        r = self.client.delete(
            f"/api/me/lists/{lst['id']}/items/asq:one-piece", headers=h)
        self.assertEqual(r.json()["items_count"], 0)
        self.assertEqual(self.client.delete(
            f"/api/me/lists/{lst['id']}", headers=h).status_code, 200)
        self.assertEqual(self.client.get("/api/me/lists", headers=h)
                         .json()["items"], [])

    def test_challenge_and_badges_in_profile(self):
        h = self.register("king")
        prof = self.client.get("/api/me/profile", headers=h).json()
        self.assertEqual(prof["challenge"]["goal"], 10)
        self.assertEqual(prof["challenge"]["done"], 0)
        self.assertFalse(prof["challenge"]["completed"])
        badges = {b["id"]: b for b in prof["badges"]}
        self.assertFalse(badges["first_chapter"]["earned"])
        # finish both chapters this week
        for cid in self.chapter_ids:
            r = self.client.post(f"/api/chapters/{cid}/progress", headers=h,
                                 json={"last_page": 9, "read": True})
            self.assertEqual(r.status_code, 200, r.text)
        prof = self.client.get("/api/me/profile", headers=h).json()
        self.assertEqual(prof["challenge"]["done"], 2)
        self.assertEqual(prof["challenge"]["remaining"], 8)
        badges = {b["id"]: b for b in prof["badges"]}
        self.assertTrue(badges["first_chapter"]["earned"])
        self.assertFalse(badges["read_10"]["earned"])
        # old progress does not count toward this week
        with session_scope() as s:
            for pr in s.query(models.UserProgress).all():
                pr.last_read_at = models.utcnow() - timedelta(days=30)
        prof = self.client.get("/api/me/profile", headers=h).json()
        self.assertEqual(prof["challenge"]["done"], 0)

    def test_chapter_comments_scoped_and_moderated(self):
        h = self.register("king")
        h2 = self.register("reader2")
        cid = self.chapter_ids[0]
        r = self.client.post("/api/manga/asq:one-piece/comments", headers=h2,
                             json={"body": "فصل رائع", "chapter_id": cid})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["chapter_id"], cid)
        self.assertEqual(r.json()["chapter_number"], "1")
        self.client.post("/api/manga/asq:one-piece/comments", headers=h2,
                         json={"body": "تعليق عام"})
        scoped = self.client.get(
            f"/api/manga/asq:one-piece/comments?chapter_id={cid}").json()
        self.assertEqual(scoped["total"], 1)
        self.assertEqual(scoped["items"][0]["body"], "فصل رائع")
        # chapter of another manga is rejected
        with session_scope() as s:
            other = models.Chapter(
                manga_id="asq:bleach", source_id="asq:bleach:1", number="1",
                number_key="1", language="ar", status="ready",
                is_translated=True, pages_count=5,
                source_base_url="https://example.invalid/bleach/1/")
            s.add(other)
            s.flush()
            other_id = other.id
        self.assertEqual(self.client.post(
            "/api/manga/asq:one-piece/comments", headers=h2,
            json={"body": "x", "chapter_id": other_id}).status_code, 400)
        # admin can delete a chapter comment (same moderation)
        comment_id = scoped["items"][0]["id"]
        self.assertEqual(self.client.delete(
            f"/api/comments/{comment_id}", headers=h).status_code, 200)

    def test_admin_stats_readers_and_most_read(self):
        h = self.register("king")
        h2 = self.register("reader2")
        for cid in self.chapter_ids:
            self.client.post(f"/api/chapters/{cid}/progress", headers=h2,
                             json={"last_page": 9, "read": True})
        # non-admin forbidden
        self.assertEqual(self.client.get(
            "/api/admin/stats", headers=h2).status_code, 403)
        stats = self.client.get("/api/admin/stats", headers=h).json()
        self.assertEqual(stats["readers"], 1)
        self.assertEqual(stats["chapters_read_total"], 2)
        self.assertEqual(stats["most_read_works"][0]["id"], "asq:one-piece")
        self.assertEqual(stats["most_read_works"][0]["reads"], 2)
        self.assertEqual(len(stats["most_read_chapters"]), 2)
        self.assertIn("reading_lists", stats)
        self.assertIn("chapter_comments", stats)

    def test_frontend_surfaces(self):
        js = (FRONTEND / "app.js").read_text(encoding="utf-8")
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        css = (FRONTEND / "styles.css").read_text(encoding="utf-8")
        self.assertIn("https://www.facebook.com/AnimeX111", html)
        self.assertIn("تابع ANIME X", html)
        self.assertIn("animeXBanner", js)
        self.assertIn("buildChallengeSection", js)
        self.assertIn("buildMyListsSection", js)
        self.assertIn("openAddToList", js)
        self.assertIn("renderPublicListView", js)
        self.assertIn("openChapterComments", js)
        self.assertIn("تعليقات الفصل", js)
        self.assertIn("الوضع الليلي المريح", js)
        self.assertIn("حجم الصفحة", js)
        self.assertIn("hibr.night", js)
        self.assertIn("hibr.pageSize", js)
        self.assertIn("reader-night", js)
        self.assertIn("app.js?v=25", html)
        # email verification must not come back
        self.assertNotIn("غير مؤكد", js)


if __name__ == "__main__":
    unittest.main()
