"""Reading flow: no forced library step; Android design deliverables."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ReadingFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (ROOT / "frontend/app.js").read_text(encoding="utf-8")
        cls.main = (ROOT / "backend/app/main.py").read_text(encoding="utf-8")

    def test_cards_open_detail_directly(self):
        self.assertNotIn("else addManga(item)", self.js)
        self.assertNotIn("أضف وابدأ القراءة", self.js)
        self.assertIn("فتح الصفحة والفصول", self.js)
        self.assertIn("onclick: () => openManga(item.id)", self.js)

    def test_detail_start_button_primary_and_library_optional(self):
        self.assertIn("ابدأ القراءة · الفصل", self.js)
        self.assertIn("أكمل القراءة · الفصل", self.js)
        self.assertIn("أضف إلى مكتبتي (اختياري)", self.js)
        actions = self.js.split("detail-actions", 1)[1]
        self.assertLess(actions.index("startBtn"), actions.index("addBtn"))

    def test_detail_hydrates_chapters_without_library_entry(self):
        self.assertIn("_ensure_chapters_for_reading(manga_id)", self.main)
        hydrate = self.main.split("def _ensure_chapters_for_reading", 1)[1]
        hydrate = hydrate.split("@app.get", 1)[0]
        self.assertIn("pipeline.add_to_library", hydrate)
        self.assertNotIn("_ensure_user_entry", hydrate)

    def test_android_design_assets_exist(self):
        doc = (ROOT / "docs/android-app-design.md").read_text(encoding="utf-8")
        for needle in ("حبر", "sync_assets.py", "JAVA_HOME", "build.py",
                       "وصف المتجر", "شاشة البداية"):
            self.assertIn(needle, doc)
        for name in ("icon.svg", "splash.svg", "adaptive-foreground.svg"):
            svg = ROOT / "docs/android-assets" / name
            self.assertTrue(svg.exists(), name)
            self.assertIn("<svg", svg.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
