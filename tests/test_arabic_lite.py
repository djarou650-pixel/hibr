"""Arabic-lite tests: no MangaDex, fast on-demand pages.

Run: python -m unittest tests.test_arabic_lite -v
Uses a throw-away data dir; the network is mocked.
"""
import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="hibr-lite-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = f"sqlite:///{_TMP}/hibr.db"
os.environ["HIBR_DISABLE_WORKER"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app import asq, models, pipeline  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()


def reset():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    asq.clear_cache()


class ArabicLiteTests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_browse_parser_keeps_cover(self):
        page = '<a href="https://3asq.online/manga/one-piece/"><img data-src="https://cdn.example/c.jpg">ون بيس</a>'
        items = asq.parse_browse(page)
        self.assertEqual(items[0]["id"], "asq:one-piece")
        self.assertEqual(items[0]["cover_remote"], "https://cdn.example/c.jpg")

    def test_add_rejects_mangadex(self):
        with self.assertRaises(asq.AsqError):
            pipeline.add_to_library("https://mangadex.org/title/11111111-1111-1111-1111-111111111111")

    def test_ensure_page_downloads_only_requested_page(self):
        with session_scope() as s:
            s.add(models.Manga(id="asq:one-piece", title="One Piece", source="asq"))
            s.flush()
            ch = models.Chapter(
                manga_id="asq:one-piece", source_id="asq:one-piece:1", number="1",
                number_key="1", language="ar", status="ready", is_translated=True,
                source_base_url="https://3asq.online/manga/one-piece/1/",
            )
            s.add(ch)
            s.flush()
            chapter_id = ch.id
        urls = [f"https://cdn.example/{i:03d}.jpg" for i in range(10)]
        downloaded = []

        def fake_download(url, dest, referer=None, retries=2):
            downloaded.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"x" * 500)

        with mock.patch.object(asq, "get_chapter_pages", return_value=urls), \
             mock.patch.object(asq, "download_file", side_effect=fake_download), \
             mock.patch.object(pipeline, "_prefetch_pages", return_value=None):
            idx, rel = pipeline.ensure_page(chapter_id, 0)
        self.assertEqual((idx, rel), (0, "orig/000.jpg"))
        self.assertEqual(downloaded, [urls[0]])  # not the whole chapter
        with session_scope() as s:
            self.assertEqual(s.get(models.Chapter, chapter_id).pages_count, 10)

    def test_api_search_is_arabic_only(self):
        from fastapi.testclient import TestClient
        from app.main import app

        fake = [{"id": "asq:one-piece", "title": "ون بيس", "cover_remote": "https://cdn.example/c.jpg", "source": "asq"}]
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/health").json()["mode"], "arabic-lite")
            with mock.patch.object(asq, "search", return_value=[dict(fake[0])]):
                data = client.get("/api/search", params={"q": "ون بيس", "source": "mangadex"}).json()
            self.assertEqual(data["source"], "asq")
            self.assertEqual(data["results"][0]["source"], "asq")
            sources = client.get("/api/settings").json()["sources"]
            self.assertEqual([s["key"] for s in sources], ["asq"])


if __name__ == "__main__":
    unittest.main()
