import gzip
import os
import unittest

os.environ.setdefault("HIBR_DISABLE_WORKER", "1")

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import asq  # noqa: E402
from backend.app.main import _asset_variants, _minify_css, app  # noqa: E402


class PerformanceTests(unittest.TestCase):
    def test_assets_precompressed_and_immutable(self):
        variants, _ = _asset_variants("styles.css")
        self.assertLess(len(variants["identity"]), 70000)  # minified
        self.assertLess(len(variants["gzip"]), len(variants["identity"]) // 3)
        with TestClient(app) as client:
            r = client.get("/app.js?v=17", headers={"Accept-Encoding": "gzip"})
            self.assertEqual(r.status_code, 200)
            self.assertIn("immutable", r.headers["cache-control"])
            r2 = client.get("/styles.css?v=17")
            self.assertIn("immutable", r2.headers["cache-control"])

    def test_minify_css_keeps_calc_spacing(self):
        out = _minify_css(".a { width: calc(100% - 10px); /* x */ color: red; }")
        self.assertIn("calc(100% - 10px)", out)
        self.assertNotIn("/*", out)

    def test_home_payload_trimmed(self):
        items = [{"id": f"asq:m{i}", "title": f"M{i}",
                  "cover_remote": "https://x/c.jpg",
                  "description": "x" * 300, "tags": ["أكشن"]}
                 for i in range(36)]
        original = asq.browse_ordered
        asq.browse_ordered = lambda order, limit=36: items
        try:
            with TestClient(app) as client:
                data = client.get("/api/home").json()
        finally:
            asq.browse_ordered = original
        self.assertEqual(data["featured"], [])
        self.assertEqual(len(data["popular"]), 36)
        self.assertNotIn("description", data["popular"][0])
        self.assertNotIn("cover_remote", data["popular"][0])
        self.assertEqual(data["popular"][0]["cover_url"], "/api/covers/asq:m0")
        self.assertLess(len(gzip.compress(str(data).encode())), 4000)


if __name__ == "__main__":
    unittest.main()
