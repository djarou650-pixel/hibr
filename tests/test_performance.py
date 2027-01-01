import atexit
import gzip
import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-performance-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)
os.environ.pop("HIBR_ADMIN_USERNAME", None)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from backend.app import asq, models, pipeline, response_cache  # noqa: E402
from backend.app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from backend.app.main import _asset_variants, _minify_css, app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


def reset():
    response_cache.wait_idle(5)
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()  # also clears the response cache
    asq.drain_fetch_metas()


def seed():
    with session_scope() as s:
        s.add_all([
            models.Manga(id="asq:m0", title="M0", source="asq",
                         status="completed", catalog_only=False,
                         tags=json.dumps(["أكشن"], ensure_ascii=False),
                         cover_remote="https://x/c.jpg"),
            models.Manga(id="asq:m1", title="M1", source="asq",
                         status="completed", catalog_only=True,
                         tags=json.dumps(["أكشن"], ensure_ascii=False),
                         cover_remote="https://x/c.jpg",
                         latest_chapter_number="5",
                         last_new_chapter_at=models.utcnow()),
        ])
        s.flush()
        s.add(models.Chapter(manga_id="asq:m0", source_id="c0", number="1",
                             number_key="1"))
        s.add(models.MangaView(manga_id="asq:m0",
                               day=models.utcnow().date(), count=7))


@contextmanager
def count_sql():
    counts = {"sql": 0}

    def listener(conn, cursor, statement, parameters, context, executemany):
        if statement.strip().upper().startswith(
                ("BEGIN", "COMMIT", "ROLLBACK", "PRAGMA")):
            return
        counts["sql"] += 1

    event.listen(engine, "before_cursor_execute", listener)
    try:
        yield counts
    finally:
        event.remove(engine, "before_cursor_execute", listener)


class PerformanceTests(unittest.TestCase):
    def setUp(self):
        reset()
        seed()
        self.source_calls = []
        self.items = [
            {"id": "asq:m0", "title": "M0", "cover_remote": "https://x/c.jpg",
             "tags": ["أكشن"]},
            {"id": "asq:m1", "title": "M1", "cover_remote": "https://x/c.jpg",
             "tags": ["أكشن"]},
        ]

        def browse(order, limit=36, page=1):
            self.source_calls.append(order)
            return [dict(i) for i in self.items]

        patcher = mock.patch.object(asq, "browse_ordered", side_effect=browse)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.addCleanup(response_cache.wait_idle, 5)

    def test_assets_precompressed_and_immutable(self):
        variants, _ = _asset_variants("styles.css")
        self.assertLess(len(variants["identity"]), 70000)  # minified
        self.assertLess(len(variants["gzip"]), len(variants["identity"]) // 3)
        r = self.client.get("/app.js?v=17", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("immutable", r.headers["cache-control"])
        r2 = self.client.get("/styles.css?v=17")
        self.assertIn("immutable", r2.headers["cache-control"])

    def test_minify_css_keeps_calc_spacing(self):
        out = _minify_css(".a { width: calc(100% - 10px); /* x */ color: red; }")
        self.assertIn("calc(100% - 10px)", out)
        self.assertNotIn("/*", out)

    def test_home_payload_trimmed(self):
        self.items = [{"id": f"asq:m{i}", "title": f"M{i}",
                       "cover_remote": "https://x/c.jpg",
                       "description": "x" * 300, "tags": ["أكشن"]}
                      for i in range(36)]
        data = self.client.get("/api/home").json()
        self.assertEqual(data["featured"], [])
        self.assertEqual(len(data["popular"]), 36)
        self.assertNotIn("description", data["popular"][0])
        self.assertNotIn("cover_remote", data["popular"][0])
        self.assertNotIn("_stats_by_id", data)
        self.assertEqual(data["popular"][0]["cover_url"], "/api/covers/asq:m0")
        self.assertLess(len(gzip.compress(str(data).encode())), 4000)

    def test_home_second_call_zero_db_and_source_work(self):
        with count_sql() as counts:
            first = self.client.get("/api/home")
        self.assertEqual(first.headers["x-hibr-cache"], "miss")
        self.assertIn("Server-Timing", first.headers)
        # Build budget: aggregates + completed + stats = 3 queries
        # (was 10 including ingest threads before response caching).
        self.assertLessEqual(counts["sql"], 3)
        self.assertEqual(len(self.source_calls), 2)

        with count_sql() as counts:
            second = self.client.get("/api/home")
        self.assertEqual(second.headers["x-hibr-cache"], "fresh")
        self.assertEqual(counts["sql"], 0)
        self.assertEqual(len(self.source_calls), 2)  # unchanged

    def test_home_stale_serves_immediately_and_refreshes_background(self):
        self.client.get("/api/home")
        self.items = [dict(self.items[0], title="M0-new"), self.items[1]]
        self.assertTrue(response_cache.force_stale("home:public"))
        with mock.patch.dict(os.environ, {"HIBR_DISABLE_WORKER": "0"}), \
                mock.patch.object(response_cache, "REFRESH_DELAY_SECONDS", 0):
            stale = self.client.get("/api/home")
            self.assertEqual(stale.headers["x-hibr-cache"], "stale")
            self.assertEqual(stale.json()["popular"][0]["title"], "M0")
            self.assertTrue(response_cache.wait_idle(15))
        fresh = self.client.get("/api/home")
        self.assertEqual(fresh.headers["x-hibr-cache"], "fresh")
        self.assertEqual(fresh.json()["popular"][0]["title"], "M0-new")

    def test_discover_latest_rankings_second_call_zero_work(self):
        for path in ("/api/discover", "/api/latest-chapters",
                     "/api/rankings?period=daily"):
            first = self.client.get(path)
            self.assertEqual(first.status_code, 200, path)
            self.assertEqual(first.headers["x-hibr-cache"], "miss", path)
            source_before = len(self.source_calls)
            with count_sql() as counts:
                second = self.client.get(path)
            self.assertEqual(second.headers["x-hibr-cache"], "fresh", path)
            self.assertEqual(counts["sql"], 0, path)
            self.assertEqual(len(self.source_calls), source_before, path)

    def test_authenticated_home_reuses_public_cache(self):
        self.client.get("/api/home")  # warm public payload
        user = self.client.post(
            "/api/auth/register",
            json={"username": "reader1", "password": "password123",
                  "email": "reader1@example.com"}).json()
        headers = {"Authorization": f"Bearer {user['token']}"}
        source_before = len(self.source_calls)
        with count_sql() as counts:
            data = self.client.get("/api/home", headers=headers).json()
        self.assertEqual(data["user"]["username"], "reader1")
        # First account claimed the non-catalog legacy work.
        popular = {i["id"]: i for i in data["popular"]}
        self.assertTrue(popular["asq:m0"]["in_library"])
        self.assertFalse(popular["asq:m1"]["in_library"])
        self.assertEqual(len(self.source_calls), source_before)
        # Private part only: auth join + entries/mangas join + chapters
        # + progress + is_admin (public sections came from cache).
        self.assertLessEqual(counts["sql"], 6)

    def test_ping_schedules_home_prewarm(self):
        with mock.patch.dict(os.environ, {"HIBR_DISABLE_WORKER": "0"}):
            self.assertEqual(self.client.get("/api/ping").status_code, 200)
            self.assertTrue(response_cache.wait_idle(15))
        with count_sql() as counts:
            home = self.client.get("/api/home")
        self.assertEqual(home.headers["x-hibr-cache"], "fresh")
        self.assertEqual(counts["sql"], 0)
        health = self.client.get("/api/health").json()
        self.assertGreaterEqual(health["response_cache"]["entries"], 1)

    def test_catalog_warmer_waits_before_first_run(self):
        waits = []

        class FakeStop:
            def wait(self, timeout):
                waits.append(timeout)
                return True

            def is_set(self):
                return False

        with mock.patch.object(pipeline, "_stop", FakeStop()), \
                mock.patch.object(pipeline, "CATALOG_START_DELAY_SECONDS", 180):
            pipeline._catalog_loop()
        self.assertEqual(waits, [180])


if __name__ == "__main__":
    unittest.main()
