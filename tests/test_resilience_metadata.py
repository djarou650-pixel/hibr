"""Resilience (persistent cache + stale-if-error) and metadata enrichment.

Run: python -m unittest tests.test_resilience_metadata -v
The Arabic source is mocked with representative Madara-theme HTML; a
throw-away data dir/DB is used.
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-resilience-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import asq, models, pipeline, response_cache  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

DETAIL_HTML = """<html><head>
<title>مانجا One Piece مترجمة للعربية</title>
<meta property="og:image" content="https://cdn.example/cover.jpg" />
<meta name="description" content="اقرأ مانجا ون بيس مترجمة على مانجا العاشق" />
</head><body>
<div class="post-content_item"><div class="summary-heading"><h5>أسماء أخرى</h5></div>
<div class="summary-content">ون بيس</div></div>
<div class="post-content_item"><div class="summary-heading"><h5>المؤلف</h5></div>
<div class="summary-content"><div class="author-content">
<a href="https://3asq.online/manga-author/oda/">Eiichiro Oda</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>الرسام</h5></div>
<div class="summary-content"><div class="artist-content">
<a href="https://3asq.online/manga-artist/oda/">Eiichiro Oda</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>سنة الإصدار</h5></div>
<div class="summary-content"><a href="#">1997</a></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>الحالة</h5></div>
<div class="summary-content">مستمرة</div></div>
<div class="post-content_item"><div class="summary-heading"><h5>التصنيفات</h5></div>
<div class="summary-content"><div class="genres-content">
<a href="/g/action/">أكشن</a>, <a href="/g/adventure/">مغامرات</a>, <a href="/g/100/">100%</a>
</div></div></div>
<div class="description-summary"><div class="summary__content">
<p>يبحر لوفي وطاقمه بحثًا عن الكنز الأسطوري ون بيس في مغامرة طويلة مليئة بالقراصنة.</p>
</div></div>
</body></html>"""

CHAPTERS_HTML = """<ul class="main version-chap">
<li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/2/">2 - الثاني</a></li>
<li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/1/">1 - الأول</a></li>
</ul>"""


def browse_html(title):
    return (
        f'<a href="https://3asq.online/manga/one-piece/">'
        f'<img data-src="https://cdn.example/c.jpg">{title}</a>'
    )


class FakeResp:
    def __init__(self, text="", payload=None, status_code=200):
        self.text = text
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class FakeSource:
    """Stand-in for the pooled httpx client returned by asq._client()."""

    def __init__(self):
        self.down = False
        self.title = "ون بيس"
        self.calls = []

    def _check(self, url):
        self.calls.append(url)
        if self.down:
            raise ConnectionError("source unreachable")

    def get(self, url, headers=None, timeout=None):
        self._check(url)
        if "/manga/one-piece/" in url:
            return FakeResp(text=DETAIL_HTML)
        return FakeResp(text=browse_html(self.title))

    def post(self, url, data=None, headers=None):
        self._check(url)
        if "admin-ajax" in url:
            return FakeResp(payload={"success": True, "data": [
                {"title": self.title, "url": "https://3asq.online/manga/one-piece/",
                 "image": "https://cdn.example/c.jpg"},
            ]})
        if "/ajax/chapters/" in url:
            return FakeResp(text=CHAPTERS_HTML)
        return FakeResp(status_code=404)


def reset():
    asq.wait_for_refreshes(5)
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()  # both layers
    asq.drain_fetch_metas()


def age_cache(seconds):
    """Backdate every persistent cache row (simulate TTL passage)."""
    with session_scope() as s:
        for row in s.query(models.SourceCache).all():
            row.fetched_at = models.utcnow() - timedelta(seconds=seconds)


class ResilienceMetadataTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.source = FakeSource()
        patcher = mock.patch.object(asq, "_client", side_effect=lambda **kw: self.source)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    # -- parser ------------------------------------------------------------

    def test_parser_extracts_full_metadata(self):
        info = asq.parse_manga_page(DETAIL_HTML, "one-piece")
        self.assertEqual(info["title"], "One Piece")
        self.assertEqual(info["title_ar"], "ون بيس")
        self.assertEqual(info["author"], "Eiichiro Oda")
        self.assertEqual(info["artist"], "Eiichiro Oda")
        self.assertEqual(info["year"], 1997)
        self.assertEqual(info["status"], "ongoing")
        self.assertEqual(info["tags"], ["أكشن", "مغامرات"])
        self.assertIn("لوفي", info["description"])
        self.assertNotIn("العاشق", info["description"])
        self.assertEqual(info["cover_remote"], "https://cdn.example/cover.jpg")

    def test_parser_english_labels_and_fallbacks(self):
        page = """<html><head><title>Bleach</title></head><body>
        <div class="summary-heading"><h5>Author</h5></div>
        <div class="summary-content"><a href="#">Tite Kubo</a></div>
        <div class="summary-heading"><h5>Artist</h5></div>
        <div class="summary-content"><a href="#">Tite Kubo</a></div>
        <div class="summary-heading"><h5>سنة الإصدار</h5></div>
        <div class="summary-content">٢٠٠١</div>
        <div class="summary-heading"><h5>Status</h5></div>
        <div class="summary-content">Completed</div>
        <div class="summary-heading"><h5>التصنيفات</h5></div>
        <div class="summary-content">أكشن، خارق للطبيعة</div>
        </body></html>"""
        info = asq.parse_manga_page(page, "bleach")
        self.assertEqual(info["author"], "Tite Kubo")
        self.assertEqual(info["artist"], "Tite Kubo")
        self.assertEqual(info["year"], 2001)  # Arabic-Indic digits
        self.assertEqual(info["status"], "completed")
        self.assertEqual(info["tags"], ["أكشن", "خارق للطبيعة"])

    def test_parser_missing_fields_are_optional(self):
        info = asq.parse_manga_page("<html><body>لا شيء هنا</body></html>", "x")
        self.assertIsNone(info["author"])
        self.assertIsNone(info["artist"])
        self.assertIsNone(info["year"])
        self.assertIsNone(info["status"])
        self.assertEqual(info["tags"], [])
        self.assertEqual(info["description"], "")

    # -- stale-if-error ------------------------------------------------------

    def test_home_serves_stale_when_source_down(self):
        data = self.client.get("/api/home").json()
        self.assertEqual(data["popular"][0]["id"], "asq:one-piece")
        self.assertFalse(data["stale"])

        age_cache(asq.TTL_HOME + 60)
        asq.clear_memory_cache()  # simulate restart
        response_cache.clear()
        self.source.down = True
        data = self.client.get("/api/home").json()
        self.assertTrue(data["stale"])
        self.assertTrue(data["cached"])
        self.assertTrue(data["refreshing"])  # SWR: served now, refresh bg
        self.assertEqual(data["message"], asq.REFRESH_MESSAGE)
        self.assertTrue(asq.wait_for_refreshes(5))
        asq.clear_memory_cache()
        response_cache.clear()  # response TTL passed
        data = self.client.get("/api/home").json()
        self.assertTrue(data["stale"])
        self.assertFalse(data["refreshing"])  # cooldown after failure
        self.assertEqual(data["message"], asq.STALE_MESSAGE)
        self.assertEqual(data["popular"][0]["id"], "asq:one-piece")
        self.assertEqual(data["latest"][0]["id"], "asq:one-piece")
        self.assertIsNone(data["source_error"])


    def test_home_swr_never_waits_on_slow_source(self):
        data = self.client.get("/api/home").json()
        self.assertEqual(data["popular"][0]["id"], "asq:one-piece")
        age_cache(asq.TTL_HOME + 60)
        asq.clear_memory_cache()
        response_cache.clear()
        self.source.title = "ون بيس المحدث"
        original_get = self.source.get
        def slow_get(url, headers=None, timeout=None):
            time.sleep(1.25)
            return original_get(url, headers=headers, timeout=timeout)
        self.source.get = slow_get
        started = time.perf_counter()
        data = self.client.get("/api/home").json()
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.8)  # saved copy, not the 1.25s+ source
        self.assertTrue(data["refreshing"])
        self.assertEqual(data["popular"][0]["title"], "ون بيس")
        self.assertTrue(asq.wait_for_refreshes(10))
        response_cache.clear()  # response TTL passed; rebuild picks it up
        data = self.client.get("/api/home").json()
        self.assertFalse(data["stale"])
        self.assertEqual(data["popular"][0]["title"], "ون بيس المحدث")

    def test_home_no_listing_cache_serves_catalog_while_refreshing(self):
        with session_scope() as s:
            s.add(models.Manga(id="asq:catalogued", title="Catalogued",
                               source="asq", catalog_only=True,
                               cover_remote="https://cdn.example/c.jpg"))
        original_get = self.source.get
        def slow_get(url, headers=None, timeout=None):
            time.sleep(1.25)
            return original_get(url, headers=headers, timeout=timeout)
        self.source.get = slow_get
        started = time.perf_counter()
        data = self.client.get("/api/home").json()
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.8)
        self.assertTrue(data["refreshing"])
        self.assertEqual(data["popular"][0]["id"], "asq:catalogued")
        self.assertTrue(asq.wait_for_refreshes(10))
        response_cache.clear()  # degraded payload TTL passed
        data = self.client.get("/api/home").json()
        self.assertEqual(data["popular"][0]["id"], "asq:one-piece")

    def test_search_serves_stale_when_source_down(self):
        items, meta = asq.search_with_meta("ون بيس")
        self.assertEqual(items[0]["id"], "asq:one-piece")
        self.assertFalse(meta["stale"])

        age_cache(asq.TTL_SEARCH + 60)
        asq.clear_memory_cache()
        self.source.down = True
        items, meta = asq.search_with_meta("ون بيس")
        self.assertTrue(meta["stale"])
        self.assertEqual(meta["message"], "المصدر غير متاح مؤقتًا — نعرض نسخة محفوظة")
        self.assertEqual(items[0]["title"], "ون بيس")

        # API surfaces the same flags for the frontend banner.
        asq.clear_memory_cache()
        data = self.client.get("/api/search", params={"q": "ون بيس"}).json()
        self.assertTrue(data["stale"])
        self.assertEqual(data["results"][0]["id"], "asq:one-piece")

    def test_details_and_chapters_serve_stale_when_source_down(self):
        info, _ = asq.get_manga_with_meta("asq:one-piece")
        self.assertEqual(info["author"], "Eiichiro Oda")
        chapters, _ = asq.get_chapters_with_meta("asq:one-piece")
        self.assertEqual([c["number"] for c in chapters], ["2", "1"])

        age_cache(max(asq.TTL_DETAILS, asq.TTL_CHAPTERS) + 60)
        asq.clear_memory_cache()
        self.source.down = True

        info, meta = asq.get_manga_with_meta("asq:one-piece")
        self.assertTrue(meta["stale"])
        self.assertEqual(info["author"], "Eiichiro Oda")
        self.assertEqual(info["year"], 1997)

        asq.clear_memory_cache()
        chapters, meta = asq.get_chapters_with_meta("asq:one-piece")
        self.assertTrue(meta["stale"])
        self.assertEqual([c["number"] for c in chapters], ["2", "1"])

    def test_no_cache_failure_gives_clear_arabic_error(self):
        self.source.down = True
        for call in (
            lambda: asq.search("ون بيس"),
            lambda: asq.browse_ordered("views"),
            lambda: asq.get_manga("asq:one-piece"),
            lambda: asq.get_chapters("asq:one-piece"),
        ):
            with self.assertRaises(asq.AsqError) as ctx:
                call()
            self.assertEqual(str(ctx.exception), asq.SOURCE_DOWN_MESSAGE)

        r = self.client.get("/api/search", params={"q": "ون بيس"})
        self.assertEqual(r.status_code, 502)
        self.assertEqual(r.json()["detail"], asq.SOURCE_DOWN_MESSAGE)

        data = self.client.get("/api/home").json()
        self.assertEqual(data["popular"], [])
        self.assertFalse(data["stale"])
        self.assertEqual(data["source_error"], asq.SOURCE_DOWN_MESSAGE)

    # -- TTL behaviour --------------------------------------------------------

    def test_fresh_persistent_cache_survives_restart_without_fetch(self):
        asq.search("ون بيس")
        asq.clear_memory_cache()  # restart: only the DB copy remains
        self.source.down = True
        items, meta = asq.search_with_meta("ون بيس")
        self.assertEqual(items[0]["id"], "asq:one-piece")
        self.assertTrue(meta["cached"])
        self.assertFalse(meta["stale"])  # still within TTL: not stale, no banner

    def test_ttl_expiry_refetches(self):
        asq.search("ون بيس")
        self.source.title = "ون بيس الجديد"

        # Within TTL the persistent copy wins even after a restart.
        asq.clear_memory_cache()
        items, meta = asq.search_with_meta("ون بيس")
        self.assertEqual(items[0]["title"], "ون بيس")
        self.assertTrue(meta["cached"])

        # Past TTL it refetches and picks up the new payload.
        age_cache(asq.TTL_SEARCH + 60)
        asq.clear_memory_cache()
        items, meta = asq.search_with_meta("ون بيس")
        self.assertEqual(items[0]["title"], "ون بيس الجديد")
        self.assertFalse(meta["cached"])
        self.assertFalse(meta["stale"])

    def test_chapters_ttl_is_shorter_than_details(self):
        asq.get_chapters("asq:one-piece")
        asq.get_manga("asq:one-piece")
        # 20 minutes old: chapters (15m TTL) expired, details (60m) fresh.
        age_cache(20 * 60)
        asq.clear_memory_cache()
        self.source.down = True
        _, meta = asq.get_manga_with_meta("asq:one-piece")
        self.assertTrue(meta["cached"])
        self.assertFalse(meta["stale"])
        asq.clear_memory_cache()
        _, meta = asq.get_chapters_with_meta("asq:one-piece")
        self.assertTrue(meta["stale"])

    # -- metadata persistence ---------------------------------------------------

    def test_backfill_fills_existing_manga_row(self):
        with session_scope() as s:
            s.add(models.Manga(id="asq:one-piece", title="One Piece", source="asq"))
        asq.get_manga("asq:one-piece")
        with session_scope() as s:
            manga = s.get(models.Manga, "asq:one-piece")
            self.assertEqual(manga.author, "Eiichiro Oda")
            self.assertEqual(manga.artist, "Eiichiro Oda")
            self.assertEqual(manga.year, 1997)
            self.assertEqual(manga.status, "ongoing")
            self.assertEqual(json.loads(manga.tags), ["أكشن", "مغامرات"])
            self.assertIn("لوفي", manga.description)

    def test_add_to_library_persists_metadata_and_detail_exposes_it(self):
        with mock.patch.object(asq, "fetch_cover", return_value=False):
            pipeline.add_to_library("asq:one-piece")
        with session_scope() as s:
            manga = s.get(models.Manga, "asq:one-piece")
            self.assertEqual(manga.author, "Eiichiro Oda")
            self.assertEqual(manga.artist, "Eiichiro Oda")
        detail = self.client.get("/api/library/asq:one-piece").json()
        self.assertEqual(detail["author"], "Eiichiro Oda")
        self.assertEqual(detail["artist"], "Eiichiro Oda")
        self.assertEqual(detail["year"], 1997)
        self.assertEqual(detail["status"], "ongoing")
        self.assertEqual(detail["tags"], ["أكشن", "مغامرات"])
        self.assertEqual(len(detail["chapters"]), 2)
        self.assertFalse(detail["stale"])


if __name__ == "__main__":
    unittest.main()
