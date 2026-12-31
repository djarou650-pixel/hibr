"""Catalog expansion: multi-page source fetch, genre archives, broader
search, bounded ingest/warming, deeper discover/latest.

Run: python -m unittest tests.test_catalog -v
No network; source HTTP is mocked at asq._get / asq._fetch_search.
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-catalog-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ["HIBR_EMAIL_DEV_ECHO"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
os.environ.pop("HIBR_ADMIN_USERNAME", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app import asq, models, pipeline  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


def listing_html(start, count=21, prefix="work"):
    cards = []
    for i in range(start, start + count):
        slug = f"{prefix}-{i}"
        cards.append(f"""
        <div class="page-item-detail manga">
          <div class="item-thumb"><a href="https://3asq.online/manga/{slug}/"
             title="Work {i}"><img data-src="https://cdn.example/{slug}.jpg"></a></div>
          <div class="item-summary">
            <div class="post-title"><h3><a href="https://3asq.online/manga/{slug}/">Work {i}</a></h3></div>
            <div class="meta-item rating"><span class="score">4.{i % 10}</span></div>
            <div class="list-chapter"><div class="chapter-item">
              <span class="chapter"><a href="https://3asq.online/manga/{slug}/{100 + i}/">{100 + i}</a></span>
              <span class="post-on"><span class="timediff">25 ديسمبر، 2026</span></span>
            </div></div>
          </div>
        </div>""")
    return "<html><body>" + "".join(cards) + "</body></html>"


class FakeResponse:
    def __init__(self, text):
        self.text = text


def source_item(mid, title, tags=None):
    return {"id": mid, "title": title, "title_ar": None, "description": "",
            "cover_remote": "https://cdn.example/c.jpg",
            "cover_url": f"/api/covers/{mid}", "year": None, "status": None,
            "author": None, "artist": None, "tags": tags or [],
            "original_language": "ja", "available_languages": ["ar"],
            "source": "asq", "latest_chapter_number": "10",
            "latest_chapter_at": "2026-12-25T00:00:00Z",
            "source_rating": 4.5}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        reset()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    # -- parser -------------------------------------------------------------
    def test_parse_listing_cards_rich_fields(self):
        items = asq.parse_browse(listing_html(1, 3), limit=10)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["id"], "asq:work-1")
        self.assertEqual(items[0]["title"], "Work 1")
        self.assertEqual(items[0]["latest_chapter_number"], "101")
        self.assertEqual(items[0]["latest_chapter_at"], "2026-12-25T00:00:00Z")
        self.assertEqual(items[0]["source_rating"], 4.1)
        self.assertEqual(asq.parse_source_date("منذ 3 ساعات") is not None, True)
        self.assertIsNone(asq.parse_source_date("قريبًا"))

    # -- multi-page browse ----------------------------------------------------
    def test_browse_fetches_multiple_pages_until_limit(self):
        urls = []

        def fake_get(url, **kw):
            urls.append(url)
            page = 2 if "/page/2/" in url else 3 if "/page/3/" in url else 1
            return FakeResponse(listing_html((page - 1) * 21 + 1))

        with mock.patch.object(asq, "_get", side_effect=fake_get), \
                mock.patch.object(asq.time, "sleep", return_value=None):
            items = asq.browse_ordered("views", limit=50)
        self.assertEqual(len(items), 50)
        self.assertEqual(len({i["id"] for i in items}), 50)
        self.assertEqual(len(urls), 3)
        self.assertIn("m_orderby=views", urls[0])
        self.assertIn("/manga/page/2/?m_orderby=views", urls[1])

    def test_browse_stops_on_repeated_page_and_bounds(self):
        calls = []

        def fake_get(url, **kw):
            calls.append(url)
            return FakeResponse(listing_html(1))  # same page forever

        with mock.patch.object(asq, "_get", side_effect=fake_get), \
                mock.patch.object(asq.time, "sleep", return_value=None):
            items = asq.browse_ordered("latest", limit=630)
        self.assertEqual(len(items), 21)
        self.assertEqual(len(calls), 2)  # page 1 + repeated page 2 -> stop

    def test_browse_partial_on_later_page_failure(self):
        calls = []
        def fake_get(url, **kw):
            calls.append(url)
            if "/page/2/" in url:
                raise asq.AsqError("boom")
            return FakeResponse(listing_html(1))

        with mock.patch.object(asq, "_get", side_effect=fake_get), \
                mock.patch.object(asq.time, "sleep", return_value=None):
            items = asq.browse_ordered("views", limit=84)
            again = asq.browse_ordered("views", limit=84)
        self.assertEqual(len(items), 21)  # partial, not an error
        self.assertEqual(len(again), 21)
        # Partial result is memory-cached briefly: no re-scrape per request
        # (this repeat fetch was why live home stayed ~5s).
        self.assertEqual(len(calls), 2)

    def test_genre_browse_url_and_tagging(self):
        urls = []

        def fake_get(url, **kw):
            urls.append(url)
            return FakeResponse(listing_html(1, 5, prefix="action-work"))

        with mock.patch.object(asq, "_get", side_effect=fake_get):
            items = asq.browse_genre("أكشن", limit=5)
        self.assertIn("/manga-genre/action/", urls[0])
        self.assertEqual(items[0]["tags"], ["أكشن"])
        self.assertEqual(asq.genre_slug("مغامرات"), "adventure")
        self.assertEqual(asq.genre_slug("فانتازيا"), "fantasy")
        self.assertEqual(asq.genre_slug("مدرسي"), "school-life")

    # -- search variants ------------------------------------------------------
    def test_search_variants_bounded(self):
        variants = asq.search_variants("مانجا ون بيس")
        self.assertEqual(variants[0], "مانجا ون بيس")
        self.assertIn("ون بيس", variants)
        self.assertLessEqual(len(variants), 4)
        latin = asq.search_variants("one piece")
        self.assertIn("one-piece", latin)

    def test_search_merges_variants_and_local_pool(self):
        pipeline.ingest_catalog_items(
            [source_item("asq:local-hit", "ون بيس المحلي")])

        def fake_fetch(q, limit):
            if q == "ون بيس":
                return [source_item("asq:source-hit", "ون بيس")]
            return []

        with mock.patch.object(asq, "_fetch_search", side_effect=fake_fetch), \
                mock.patch.object(asq.time, "sleep", return_value=None):
            data = self.client.get("/api/search", params={"q": "ون بيس"}).json()
        ids = [r["id"] for r in data["results"]]
        self.assertIn("asq:source-hit", ids)
        self.assertIn("asq:local-hit", ids)  # catalog pool match merged
        self.assertEqual(data["total"], len(ids))
        self.assertGreaterEqual(data["catalog_total"], 2)

    # -- ingest bounds / promotion ---------------------------------------------
    def test_ingest_cap_and_catalog_flags(self):
        items = [source_item(f"asq:w-{i}", f"W{i}") for i in range(10)]
        result = pipeline.ingest_catalog_items(items, max_rows=4)
        self.assertEqual(result["inserted"], 4)
        self.assertEqual(result["skipped"], 6)
        with session_scope() as s:
            rows = list(s.scalars(models.Manga.__table__.select()))
            self.assertEqual(len(rows), 4)
            manga = s.get(models.Manga, "asq:w-0")
            self.assertTrue(manga.catalog_only)
            self.assertEqual(manga.latest_chapter_number, "10")
            self.assertIsNotNone(manga.last_new_chapter_at)
        # Re-ingest updates tags instead of duplicating.
        result = pipeline.ingest_catalog_items(
            [source_item("asq:w-0", "W0", tags=["أكشن"])], max_rows=4)
        self.assertEqual(result["updated"], 1)
        with session_scope() as s:
            self.assertEqual(
                json.loads(s.get(models.Manga, "asq:w-0").tags), ["أكشن"])

    def test_catalog_excluded_from_sync_and_legacy_claim(self):
        pipeline.ingest_catalog_items([source_item("asq:cat-1", "Cat")])
        with session_scope() as s:
            s.add(models.Manga(id="asq:lib-1", title="Lib", source="asq"))
        pipeline._stop.clear()
        with mock.patch.object(pipeline, "sync_manga",
                               return_value={"added": 0, "queued": 0,
                                             "upgraded": 0}) as sync:
            result = pipeline.sync_all()
        self.assertEqual(result["checked"], 1)
        sync.assert_called_once_with("asq:lib-1")
        # First account claims only the library row, not the catalog pool.
        r = self.client.post("/api/auth/register", json={
            "username": "owner1", "password": "password123",
            "email": "owner1@gmail.com"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["claimed_legacy"], 1)

    def test_add_promotes_catalog_row(self):
        pipeline.ingest_catalog_items([source_item("asq:promo", "Promo")])
        info = dict(source_item("asq:promo", "Promo"),
                    description="d", tags=["أكشن"], status="ongoing",
                    year=2020)
        with mock.patch.object(asq, "get_manga", return_value=info), \
                mock.patch.object(asq, "fetch_cover", return_value=False), \
                mock.patch.object(pipeline, "sync_manga",
                                  return_value={"added": 3, "queued": 0,
                                                "upgraded": 0,
                                                "chapter_ids": []}):
            pipeline.add_to_library("asq:promo")
        with session_scope() as s:
            self.assertFalse(s.get(models.Manga, "asq:promo").catalog_only)

    # -- warming rotation -------------------------------------------------------
    def test_catalog_warm_once_rotates_and_enriches(self):
        pipeline._stop.clear()
        fake_items = [source_item(f"asq:warm-{i}", f"Warm {i}")
                      for i in range(5)]
        def fake_info(manga_id):
            return dict(source_item(manga_id, "Warm"), tags=["أكشن"],
                        status="ongoing", year=2021, description="d")
        with mock.patch.object(asq, "browse_ordered",
                               return_value=[dict(i) for i in fake_items]) as browse, \
                mock.patch.object(asq, "get_manga", side_effect=fake_info), \
                mock.patch.object(pipeline.time, "sleep", return_value=None):
            result = pipeline.catalog_warm_once(pages=2, enrich=2)
        self.assertEqual(result["fetched"], 5)
        self.assertEqual(result["inserted"], 5)
        self.assertEqual(result["catalog_total"], 5)
        browse.assert_called_once_with("views", limit=42, page=1)
        self.assertEqual(pipeline.get_setting("catalog_cursor"), "1")
        with session_scope() as s:
            enriched = [m for m in s.scalars(models.Manga.__table__.select())]
            self.assertEqual(len(enriched), 5)
            statuses = [s.get(models.Manga, f"asq:warm-{i}").status
                        for i in range(5)]
            self.assertEqual(statuses.count("ongoing"), 2)  # enrich budget

    # -- discover depth ---------------------------------------------------------
    def test_discover_deep_bucket_and_lower_bound(self):
        fake = [source_item(f"asq:deep-{i}", f"Deep {i}") for i in range(84)]
        with mock.patch.object(asq, "browse_ordered",
                               return_value=[dict(i) for i in fake]) as browse:
            data = self.client.get("/api/discover").json()
        browse.assert_called_once_with("views", limit=84)
        self.assertEqual(data["source_depth"], 84)
        self.assertEqual(data["total"], 84)
        self.assertTrue(data["total_is_lower_bound"])
        self.assertTrue(data["has_next"])
        self.assertEqual(len(data["items"]), 24)
        self.assertGreaterEqual(data["catalog_total"], 84)
        # Page 4 reuses the same depth bucket (cached fetch in production).
        fake168 = [source_item(f"asq:deep-{i}", f"Deep {i}")
                   for i in range(168)]
        with mock.patch.object(asq, "browse_ordered",
                               return_value=[dict(i) for i in fake168]) as browse:
            page4 = self.client.get(
                "/api/discover", params={"page": 4}).json()
        browse.assert_called_once_with("views", limit=168)
        self.assertEqual(len(page4["items"]), 24)
        self.assertTrue(page4["total_is_lower_bound"])
        self.assertTrue(page4["has_next"])

    def test_discover_genre_merges_source_archive(self):
        with session_scope() as s:
            s.add(models.Manga(id="asq:known-action", title="Known",
                               source="asq", status="ongoing",
                               tags=json.dumps(["أكشن"], ensure_ascii=False)))
        fake = [source_item("asq:genre-hit", "Genre Hit", tags=["أكشن"])]
        with mock.patch.object(asq, "browse_genre",
                               return_value=[dict(fake[0])]) as genre_browse:
            data = self.client.get(
                "/api/discover", params={"genre": "أكشن"}).json()
        genre_browse.assert_called_once_with("أكشن", order="views", limit=84)
        self.assertEqual(data["scope"], "known+source")
        self.assertEqual({i["id"] for i in data["items"]},
                         {"asq:known-action", "asq:genre-hit"})
        # Status filter stays pool-scoped (no genre archive fetch).
        with mock.patch.object(asq, "browse_genre",
                               side_effect=AssertionError("must not fetch")):
            data = self.client.get(
                "/api/discover",
                params={"genre": "أكشن", "status": "ongoing"}).json()
        self.assertEqual(data["scope"], "known")

    # -- latest merge + pagination ---------------------------------------------
    def test_latest_merges_catalog_and_paginates(self):
        now = models.utcnow()
        with session_scope() as s:
            s.add(models.Manga(id="asq:lib", title="Lib", source="asq"))
            s.add(models.Chapter(
                manga_id="asq:lib", source_id="lib-5", number="5",
                number_key="5", publish_at=now - timedelta(hours=5),
                created_at=now - timedelta(hours=5)))
            s.add(models.Manga(
                id="asq:cat", title="Cat", source="asq", catalog_only=True,
                latest_chapter_number="9",
                last_new_chapter_at=now - timedelta(hours=1),
                catalog_seen_at=now))
        data = self.client.get("/api/latest-chapters",
                               params={"limit": 1}).json()
        self.assertEqual(data["total"], 2)
        self.assertTrue(data["has_next"])
        self.assertEqual(data["items"][0]["manga_id"], "asq:cat")
        self.assertIsNone(data["items"][0]["chapter_id"])
        self.assertTrue(data["items"][0]["catalog_only"])
        page2 = self.client.get("/api/latest-chapters",
                                params={"limit": 1, "offset": 1}).json()
        self.assertEqual(page2["items"][0]["manga_id"], "asq:lib")
        self.assertFalse(page2["has_next"])


if __name__ == "__main__":
    unittest.main()
