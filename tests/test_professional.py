"""Professional site features: views/rankings, ratings, discovery,
latest chapters, similar, info pages, SEO/PWA, admin stats.

Run: python -m unittest tests.test_professional -v
No network; the Arabic source browse is mocked (down by default).
"""
import atexit
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-professional-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
os.environ.pop("HIBR_ADMIN_USERNAME", None)
os.environ.pop("HIBR_PUBLIC_URL", None)
for _k in list(os.environ):
    if _k.startswith("HIBR_SMTP_") or _k.startswith("HIBR_BREVO"):
        del os.environ[_k]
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


def seed():
    now = models.utcnow()
    today = now.date()
    with session_scope() as s:
        s.add_all([
            models.Manga(id="asq:one-piece", title="ون بيس", source="asq",
                         status="ongoing", year=1999,
                         tags=json.dumps(["أكشن", "مغامرات"], ensure_ascii=False),
                         added_at=now - timedelta(days=30),
                         last_new_chapter_at=now - timedelta(hours=2)),
            models.Manga(id="asq:naruto", title="ناروتو", source="asq",
                         status="completed", year=1999,
                         tags=json.dumps(["أكشن", "شونين"], ensure_ascii=False),
                         added_at=now - timedelta(days=20),
                         last_new_chapter_at=now - timedelta(days=10)),
            models.Manga(id="asq:berserk", title="بيرسيرك", source="asq",
                         status="ongoing", year=1989,
                         tags=json.dumps(["أكشن", "رعب"], ensure_ascii=False),
                         added_at=now - timedelta(days=10)),
            models.Manga(id="asq:romance", title="حكاية رومانسية", source="asq",
                         status="completed", year=2020,
                         tags=json.dumps(["رومانسية"], ensure_ascii=False),
                         added_at=now - timedelta(days=5)),
        ])
        s.add_all([
            models.Chapter(manga_id="asq:one-piece", source_id="op-1100",
                           number="1100", number_key="1100", title="الذروة",
                           publish_at=now - timedelta(hours=2),
                           created_at=now - timedelta(hours=2), is_new=True),
            models.Chapter(manga_id="asq:one-piece", source_id="op-1099",
                           number="1099", number_key="1099",
                           publish_at=now - timedelta(days=3),
                           created_at=now - timedelta(days=3)),
            models.Chapter(manga_id="asq:naruto", source_id="na-700",
                           number="700", number_key="700",
                           publish_at=now - timedelta(days=10),
                           created_at=now - timedelta(days=10)),
        ])
        s.add_all([
            models.MangaView(manga_id="asq:one-piece", day=today, count=5),
            models.MangaView(manga_id="asq:naruto", day=today, count=3),
            models.MangaView(manga_id="asq:berserk",
                             day=today - timedelta(days=1), count=10),
            models.MangaView(manga_id="asq:romance",
                             day=today - timedelta(days=10), count=100),
        ])


def source_item(mid, title):
    return {"id": mid, "title": title, "title_ar": None, "description": "",
            "cover_remote": "https://example.invalid/cover.jpg",
            "cover_url": f"/api/covers/{mid}", "year": None, "status": None,
            "author": None, "artist": None, "tags": [],
            "original_language": "ja", "available_languages": ["ar"],
            "source": "asq"}


class ProfessionalTests(unittest.TestCase):
    def setUp(self):
        reset()
        seed()
        os.environ.pop("HIBR_ADMIN_USERNAME", None)
        # Source browse is down unless a test mocks it up.
        patcher = mock.patch.object(
            asq, "browse_ordered", side_effect=asq.AsqError("down"))
        patcher.start()
        self.addCleanup(patcher.stop)
        genre_patcher = mock.patch.object(
            asq, "browse_genre", side_effect=asq.AsqError("down"))
        genre_patcher.start()
        self.addCleanup(genre_patcher.stop)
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

    # -- view counting + rankings -----------------------------------------
    def test_detail_view_increments_daily_counter(self):
        r1 = self.client.get("/api/library/asq:one-piece")
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r1.json()["views"], 6)  # 5 seeded + this view
        r2 = self.client.get("/api/library/asq:one-piece")
        self.assertEqual(r2.json()["views"], 7)
        with session_scope() as s:
            rows = s.query(models.MangaView).filter_by(
                manga_id="asq:one-piece").all()
            self.assertEqual(len(rows), 1)  # one row per day
            self.assertEqual(rows[0].count, 7)
        missing = self.client.get("/api/library/asq:nope")
        self.assertEqual(missing.status_code, 404)

    def test_rankings_periods(self):
        daily = self.client.get("/api/rankings?period=daily").json()
        self.assertFalse(daily["fallback"])
        self.assertEqual([i["id"] for i in daily["items"]],
                         ["asq:one-piece", "asq:naruto"])
        self.assertEqual(daily["items"][0]["rank"], 1)
        self.assertEqual(daily["items"][0]["views"], 5)
        self.assertEqual(daily["items"][0]["views_total"], 5)
        self.assertIn("rating_average", daily["items"][0])

        weekly = self.client.get("/api/rankings?period=weekly").json()
        self.assertEqual([i["id"] for i in weekly["items"]],
                         ["asq:berserk", "asq:one-piece", "asq:naruto"])

        all_time = self.client.get("/api/rankings?period=all").json()
        self.assertEqual(all_time["items"][0]["id"], "asq:romance")
        self.assertEqual(all_time["items"][0]["views"], 100)

        bad = self.client.get("/api/rankings?period=monthly")
        self.assertEqual(bad.status_code, 400)

    def test_rankings_fallback_to_popular_when_no_views(self):
        with session_scope() as s:
            s.query(models.MangaView).delete()
        fake = [source_item("asq:source-hit", "عمل رائج"),
                source_item("asq:one-piece", "ون بيس")]
        with mock.patch.object(asq, "browse_ordered",
                               return_value=[dict(i) for i in fake]):
            data = self.client.get("/api/rankings?period=daily").json()
        self.assertTrue(data["fallback"])
        self.assertEqual(data["source"], "popular")
        self.assertEqual([i["id"] for i in data["items"]],
                         ["asq:source-hit", "asq:one-piece"])
        self.assertEqual(data["items"][1]["rank"], 2)
        self.assertTrue(data["items"][1]["known"])
        # Fallback cards are ingested into the catalog pool on fetch.
        self.assertTrue(data["items"][0]["known"])

        # Source down too: known manga (incl. ingested catalog) fill it.
        # Clear the response cache to simulate its TTL having passed.
        response_cache.clear()
        data = self.client.get("/api/rankings?period=daily").json()
        self.assertTrue(data["fallback"])
        self.assertEqual(len(data["items"]), 5)

    # -- ratings ------------------------------------------------------------
    def test_ratings_flow(self):
        url = "/api/manga/asq:one-piece/rating"
        guest = self.client.get(url).json()
        self.assertEqual(guest["count"], 0)
        self.assertIsNone(guest["average"])
        self.assertIsNone(guest["my_rating"])

        self.assertEqual(self.client.post(url, json={"score": 5}).status_code, 401)

        first = self.register("rater1")
        second = self.register("rater2")
        r = self.client.post(url, json={"score": 5},
                             headers=self.headers(first["token"]))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["average"], 5.0)
        self.assertEqual(r.json()["my_rating"], 5)

        r = self.client.post(url, json={"score": 3},
                             headers=self.headers(second["token"])).json()
        self.assertEqual((r["average"], r["count"], r["my_rating"]), (4.0, 2, 3))

        # Re-rating updates the same row, never duplicates.
        r = self.client.post(url, json={"score": 1},
                             headers=self.headers(first["token"])).json()
        self.assertEqual((r["average"], r["count"]), (2.0, 2))
        with session_scope() as s:
            self.assertEqual(s.query(models.Rating).count(), 2)

        for bad_score in (0, 6):
            r = self.client.post(url, json={"score": bad_score},
                                 headers=self.headers(first["token"]))
            self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/manga/asq:nope/rating", json={"score": 4},
                             headers=self.headers(first["token"]))
        self.assertEqual(r.status_code, 404)

        # Detail + home cards carry the summary.
        detail = self.client.get(
            "/api/library/asq:one-piece",
            headers=self.headers(first["token"])).json()
        self.assertEqual(detail["rating"]["average"], 2.0)
        self.assertEqual(detail["rating"]["count"], 2)
        self.assertEqual(detail["rating"]["my_rating"], 1)
        self.assertEqual(detail["rating_average"], 2.0)

        with mock.patch.object(
                asq, "browse_ordered",
                return_value=[source_item("asq:one-piece", "ون بيس")]):
            home = self.client.get("/api/home").json()
        self.assertEqual(home["popular"][0]["rating_average"], 2.0)
        self.assertEqual(home["popular"][0]["rating_count"], 2)
        completed_ids = [i["id"] for i in home["completed"]]
        self.assertEqual(set(completed_ids), {"asq:naruto", "asq:romance"})
        self.assertIn("views", home["completed"][0])

        # Deleting my rating leaves the other reader's.
        r = self.client.delete(url, headers=self.headers(first["token"])).json()
        self.assertEqual((r["average"], r["count"], r["my_rating"]),
                         (3.0, 1, None))

    # -- discovery ----------------------------------------------------------
    def test_discover_filters_and_pagination(self):
        data = self.client.get("/api/discover", params={"genre": "أكشن"}).json()
        self.assertEqual(data["scope"], "known")
        self.assertEqual(data["total"], 3)
        self.assertEqual({i["id"] for i in data["items"]},
                         {"asq:one-piece", "asq:naruto", "asq:berserk"})
        self.assertIn("أكشن", data["genre_names"])
        self.assertIn(1999, data["years"])
        statuses = {s["value"]: s["count"] for s in data["statuses"]}
        self.assertEqual(statuses, {"ongoing": 2, "completed": 2, "hiatus": 0})

        data = self.client.get(
            "/api/discover", params={"status": "completed"}).json()
        self.assertEqual({i["id"] for i in data["items"]},
                         {"asq:naruto", "asq:romance"})
        data = self.client.get(
            "/api/discover", params={"status": "مكتملة"}).json()
        self.assertEqual(data["total"], 2)

        data = self.client.get("/api/discover", params={"year": 1999}).json()
        self.assertEqual(data["total"], 2)

        # Popular with the source down: our own view totals order it.
        data = self.client.get("/api/discover?sort=popular").json()
        self.assertEqual(data["items"][0]["id"], "asq:romance")
        self.assertEqual(data["items"][0]["views"], 100)
        self.assertTrue(all(i["known"] for i in data["items"]))

        page1 = self.client.get(
            "/api/discover", params={"per_page": 2, "page": 1}).json()
        page2 = self.client.get(
            "/api/discover", params={"per_page": 2, "page": 2}).json()
        self.assertEqual((page1["total"], page1["total_pages"],
                          page1["has_next"]), (4, 2, True))
        self.assertEqual((len(page2["items"]), page2["has_next"],
                          page2["has_prev"]), (2, False, True))
        ids = [i["id"] for i in page1["items"] + page2["items"]]
        self.assertEqual(len(set(ids)), 4)

        self.assertEqual(
            self.client.get("/api/discover?sort=newest").status_code, 400)
        self.assertEqual(
            self.client.get("/api/discover?status=paused").status_code, 400)

    def test_discover_merges_source_and_rating_sort(self):
        fake = [source_item("asq:source-hit", "عمل رائج"),
                source_item("asq:one-piece", "ون بيس")]
        with mock.patch.object(asq, "browse_ordered",
                               return_value=[dict(i) for i in fake]):
            data = self.client.get("/api/discover?sort=popular").json()
        self.assertEqual(data["scope"], "known+source")
        self.assertEqual(data["total"], 5)  # 2 source + 3 remaining known
        self.assertEqual(data["items"][0]["id"], "asq:source-hit")
        self.assertFalse(data["items"][0]["known"])
        self.assertEqual(data["items"][1]["id"], "asq:one-piece")
        self.assertTrue(data["items"][1]["known"])
        self.assertEqual(data["items"][1]["tags"], ["أكشن", "مغامرات"])

        user = self.register("discoverer")
        self.client.post("/api/manga/asq:berserk/rating", json={"score": 5},
                         headers=self.headers(user["token"]))
        data = self.client.get("/api/discover?sort=rating").json()
        self.assertEqual(data["items"][0]["id"], "asq:berserk")
        self.assertEqual(data["items"][0]["rating_average"], 5.0)

        data = self.client.get("/api/discover?sort=az").json()
        titles = [i["title"] for i in data["items"]]
        self.assertEqual(titles, sorted(titles, key=str.casefold))

    # -- latest chapters + similar -----------------------------------------
    def test_latest_chapters_feed(self):
        data = self.client.get("/api/latest-chapters").json()
        self.assertEqual(
            [(i["manga_id"], i["number"]) for i in data["items"]],
            [("asq:one-piece", "1100"), ("asq:one-piece", "1099"),
             ("asq:naruto", "700")])
        first = data["items"][0]
        self.assertEqual(first["manga_title"], "ون بيس")
        self.assertTrue(first["is_new"])
        self.assertIn("منذ", first["time_ago"])
        self.assertGreaterEqual(first["seconds_ago"], 7000)
        self.assertLessEqual(first["seconds_ago"], 7300)
        self.assertTrue(first["timestamp"].endswith("Z"))
        limited = self.client.get("/api/latest-chapters?limit=1").json()
        self.assertEqual(len(limited["items"]), 1)

    def test_similar_by_shared_tags_and_fallback(self):
        data = self.client.get("/api/manga/asq:one-piece/similar").json()
        self.assertEqual(data["basis"], "tags")
        self.assertEqual({i["id"] for i in data["items"]},
                         {"asq:naruto", "asq:berserk"})
        self.assertTrue(all("أكشن" in i["shared_tags"] for i in data["items"]))
        self.assertNotIn("asq:one-piece", [i["id"] for i in data["items"]])

        # Unique genre -> popular fallback (most viewed known first).
        data = self.client.get("/api/manga/asq:romance/similar").json()
        self.assertEqual(data["basis"], "popular")
        self.assertEqual(data["items"][0]["id"], "asq:berserk")

        # Unknown manga still gets recommendations, not a 404.
        data = self.client.get("/api/manga/asq:unknown/similar").json()
        self.assertEqual(data["basis"], "popular")
        self.assertTrue(data["items"])

    # -- info pages, SEO, PWA ------------------------------------------------
    def test_info_pages(self):
        expectations = {
            "/about": "من نحن",
            "/privacy": "سياسة الخصوصية",
            "/dmca": "حقوق النشر",
            "/contact": "اتصل بنا",
        }
        for path, needle in expectations.items():
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertIn("text/html", r.headers["content-type"])
            self.assertIn('dir="rtl"', r.text)
            self.assertIn(needle, r.text)
            self.assertIn('href="/dmca"', r.text)  # footer links
        dmca = self.client.get("/dmca").text
        self.assertIn("hibr.manga@gmail.com", dmca)
        self.assertIn("لا يدّعي حِبْر ملكية", dmca)
        self.assertIn("hibr.manga@gmail.com",
                      self.client.get("/contact").text)

    def test_sitemap_and_robots(self):
        r = self.client.get("/sitemap.xml")
        self.assertEqual(r.status_code, 200)
        self.assertIn("xml", r.headers["content-type"])
        self.assertIn("/#/manga/asq%3Aone-piece", r.text)
        self.assertIn("/about", r.text)
        self.assertIn("<lastmod>", r.text)

        r = self.client.get("/robots.txt")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Disallow: /api/", r.text)
        self.assertIn("Sitemap: http", r.text)
        self.assertIn("/sitemap.xml", r.text)

    def test_sw_icons_and_manifest_served(self):
        r = self.client.get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.headers["content-type"])
        self.assertEqual(r.headers.get("cache-control"), "no-cache")
        self.assertIn("hibr-shell-", r.text)
        self.assertIn("CACHE_VERSION", r.text)
        self.assertIn("networkFirst", r.text)

        for size in (192, 512):
            r = self.client.get(f"/icon-{size}.png")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.headers["content-type"], "image/png")
            self.assertTrue(r.content.startswith(b"\x89PNG\r\n\x1a\n"))
            width, height = struct.unpack(">II", r.content[16:24])
            self.assertEqual((width, height), (size, size))

        manifest = self.client.get("/manifest.webmanifest").json()
        icons = {(i["src"], i["sizes"], i.get("purpose"))
                 for i in manifest["icons"]}
        self.assertIn(("/icon-192.png", "192x192", "any"), icons)
        self.assertIn(("/icon-512.png", "512x512", "any"), icons)
        self.assertIn(("/icon-512.png", "512x512", "maskable"), icons)
        self.assertEqual(manifest["lang"], "ar")
        self.assertEqual(manifest["dir"], "rtl")

    # -- admin stats + history ------------------------------------------------
    def test_admin_stats_permissions_and_counts(self):
        self.assertEqual(self.client.get("/api/admin/stats").status_code, 401)
        admin = self.register("boss")       # first account = admin
        reader = self.register("readerx")
        self.assertEqual(
            self.client.get("/api/admin/stats",
                            headers=self.headers(reader["token"])).status_code,
            403)

        self.client.post("/api/manga/asq:one-piece/rating", json={"score": 4},
                         headers=self.headers(reader["token"]))
        with session_scope() as s:
            comment = models.Comment(user_id=reader["user"]["id"],
                                     manga_id="asq:one-piece", body="رائع")
            s.add(comment)
            s.flush()
            s.add(models.CommentReport(comment_id=comment.id,
                                       reporter_id=admin["user"]["id"],
                                       reason="اختبار"))
            s.add(models.UserManga(user_id=reader["user"]["id"],
                                   manga_id="asq:one-piece", favorite=True))

        stats = self.client.get(
            "/api/admin/stats", headers=self.headers(admin["token"])).json()
        self.assertEqual(stats["users"], 2)
        self.assertEqual(stats["manga"], 4)
        self.assertEqual(stats["chapters"], 3)
        self.assertEqual(stats["comments"], 1)
        self.assertEqual(stats["reports_pending"], 1)
        # 4 seeded manga claimed as legacy library by the first account
        # + the reader's explicit entry.
        self.assertEqual(stats["library_entries"], 5)
        self.assertEqual(stats["favorites"], 1)
        self.assertEqual(stats["ratings"], 1)
        self.assertEqual(stats["rating_average"], 4.0)
        self.assertEqual(stats["views_total"], 118)
        self.assertEqual(stats["views_today"], 8)
        self.assertEqual(stats["views_week"], 18)
        self.assertEqual(stats["top_manga"][0]["id"], "asq:romance")

    def test_history_endpoint_shape(self):
        self.assertEqual(self.client.get("/api/me/history").status_code, 401)
        user = self.register("historian")
        data = self.client.get(
            "/api/me/history", headers=self.headers(user["token"])).json()
        self.assertIn("items", data)
        self.assertIn("continue", data)
        self.assertEqual(data["user"]["username"], "historian")


if __name__ == "__main__":
    unittest.main()
