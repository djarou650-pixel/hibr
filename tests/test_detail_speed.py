import atexit
import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import contextmanager

_TMP = tempfile.mkdtemp(prefix="hibr-detail-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
os.environ.pop("HIBR_ACCESS_PIN", None)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from backend.app import asq, models, pipeline, response_cache  # noqa: E402
from backend.app.database import Base, engine, run_migrations, session_scope  # noqa: E402
from backend.app.main import app  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()
client = TestClient(app)


def reset():
    response_cache.wait_idle(5)
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


def seed(chapters=300):
    with session_scope() as s:
        s.add(models.Manga(id="asq:big", title="Big", source="asq",
                           status="ongoing", catalog_only=False,
                           tags=json.dumps(["أكشن"], ensure_ascii=False),
                           cover_remote="https://x/c.jpg"))
        s.flush()
        s.add_all([
            models.Chapter(manga_id="asq:big", source_id=f"c{i}",
                           number=str(i), number_key=str(i))
            for i in range(1, chapters + 1)
        ])


@contextmanager
def count_queries():
    counter = {"n": 0}

    def before(conn, cursor, statement, parameters, context, executemany):
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield counter
    finally:
        event.remove(engine, "before_cursor_execute", before)


class DetailSpeedTests(unittest.TestCase):
    def setUp(self):
        reset()
        seed()

    def test_repeat_detail_view_does_no_db_work(self):
        first = client.get("/api/library/asq:big")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["chapters"]), 300)
        with count_queries() as counter:
            start = time.perf_counter()
            second = client.get("/api/library/asq:big")
            elapsed = time.perf_counter() - start
        self.assertEqual(second.status_code, 200)
        # View recording is one upsert; the payload itself is cached.
        self.assertLessEqual(counter["n"], 2)
        self.assertLess(elapsed, 0.5)

    def test_offline_map_is_one_query(self):
        with session_scope() as s:
            ids = [c.id for c in s.query(models.Chapter).all()]
        with count_queries() as counter:
            result = pipeline.chapters_offline_map(ids)
        self.assertEqual(len(result), 300)
        self.assertFalse(any(result.values()))
        self.assertEqual(counter["n"], 1)

    def test_invalidate_rebuilds_detail(self):
        client.get("/api/library/asq:big")
        with session_scope() as s:
            manga = s.get(models.Manga, "asq:big")
            manga.title = "Renamed"
        stale = client.get("/api/library/asq:big").json()
        self.assertEqual(stale["title"], "Big")  # served from cache
        response_cache.invalidate("detail:asq:big")
        fresh = client.get("/api/library/asq:big").json()
        self.assertEqual(fresh["title"], "Renamed")


if __name__ == "__main__":
    unittest.main()
