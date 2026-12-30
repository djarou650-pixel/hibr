"""Automated tests for Hibr (run: python -m unittest discover -s tests -v).

Everything runs against a throw-away data directory and database, so the real
library in data/ is never touched. Worker threads are disabled and the
translation provider is mocked where network access would otherwise happen.
"""

import atexit
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

# ---- isolated environment (must be set before importing the app) ----------
_TMP = tempfile.mkdtemp(prefix="hibr-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["HIBR_DATA_DIR"] = _TMP
os.environ["HIBR_DATABASE_URL"] = "sqlite:///" + (_TMP.replace("\\", "/") + "/hibr.db")
os.environ["HIBR_DISABLE_WORKER"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import config as app_config  # noqa: E402
from app import asq, blobstore, glossary, models, pipeline, translator  # noqa: E402
from app.database import Base, engine, run_migrations, session_scope  # noqa: E402

Base.metadata.create_all(engine)
run_migrations()

MANGA_A = "11111111-1111-1111-1111-111111111111"
MANGA_B = "22222222-2222-2222-2222-222222222222"

_FEED_ITEM = dict(
    title=None, volume=None, language="en", pages=10, publish_at=None, group_name=None, external_url=None
)


def make_feed_item(source_id, number, language="en", publish_at=None, pages=10):
    item = dict(_FEED_ITEM)
    item.update(
        source_id=source_id,
        number=number,
        number_key=number,
        language=language,
        publish_at=publish_at,
        pages=pages,
    )
    return item


def reset_database():
    with session_scope() as s:
        for table in reversed(Base.metadata.sorted_tables):
            s.execute(table.delete())
    pipeline._clear_control(0)
    pipeline._control.clear()
    pipeline._stop.clear()  # a previous TestClient shutdown sets the stop flag
    chapters = app_config.CHAPTERS_DIR
    if chapters.exists():
        shutil.rmtree(chapters, ignore_errors=True)


def add_manga(manga_id=MANGA_A, title="Test Manga", **kwargs):
    with session_scope() as s:
        manga = models.Manga(id=manga_id, title=title, **kwargs)
        s.add(manga)
        s.flush()
        return manga.id


def add_chapter(manga_id=MANGA_A, number="1", language="en", **kwargs):
    with session_scope() as s:
        ch = models.Chapter(
            manga_id=manga_id,
            source_id=kwargs.pop("source_id", f"src-{number}-{language}"),
            number=number,
            number_key=number,
            language=language,
            pages_count=kwargs.pop("pages_count", 3),
            **kwargs,
        )
        s.add(ch)
        s.flush()
        return ch.id


def seed_page(chapter_id, index, size=(300, 420), color=(245, 240, 230)):
    cdir = pipeline.chapter_dir(chapter_id)
    orig = cdir / "orig"
    orig.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    for k in range(0, size[0], 30):
        d.line([(k, 0), (k, size[1])], fill=(120, 120, 120), width=1)
    d.rectangle([40, 40, 140, 90], outline=(20, 20, 20), width=3)
    path = orig / f"{index:03d}.jpg"
    img.save(path, format="JPEG", quality=92)
    with session_scope() as s:
        s.add(
            models.Page(
                chapter_id=chapter_id,
                index=index,
                filename=f"orig/{index:03d}.jpg",
            )
        )
    return path


def fake_layout(src_path, translate_fn):
    with Image.open(src_path) as im:
        w, h = im.size
    texts = ["Hello there", "Watch out!"]
    outs = translate_fn(texts)
    return {
        "version": 1,
        "width": w,
        "height": h,
        "blocks": [
            {
                "rect": [40, 40, 140, 65],
                "text": "Hello there",
                "median_h": 18,
                "lines": 1,
                "sfx": False,
                "translated": outs[0] if outs else "",
                "hidden": False,
            },
            {
                "rect": [150, 250, 260, 280],
                "text": "Watch out!",
                "median_h": 20,
                "lines": 1,
                "sfx": False,
                "translated": outs[1] if len(outs) > 1 else "",
                "hidden": False,
            },
        ],
    }


class GlossaryTests(unittest.TestCase):
    def test_builtin_merge_and_override(self):
        builtin = glossary.builtin_entries()
        self.assertTrue(any(e["source"] == "Luffy" and e["target"] == "لوفي" for e in builtin))
        merged = glossary.merge_entries(builtin, [{"source": "luffy", "target": "لوفي المطاطي"}])
        luffy = next(e for e in merged if e["source"].lower() == "luffy")
        self.assertEqual(luffy["target"], "لوفي المطاطي")
        self.assertEqual(luffy["origin"], "custom")
        self.assertTrue(luffy["overrides_builtin"])

    def test_apply_glossary_replaces_machine_rendering(self):
        entries = [
            {"source": "Straw Hat", "target": "قبعة القش", "default_translation": "القبعة"},
            {"source": "Luffy", "target": "لوفي", "default_translation": "لوفي"},
        ]
        out = glossary.apply_glossary("The Straw Hat pirates and Luffy", "قراصنة القبعة ولوفي", entries)
        self.assertEqual(out, "قراصنة قبعة القش ولوفي")

        # Latin fallback when the MT default is missing
        out2 = glossary.apply_glossary("Haki is strong", "Haki قوي", [{"source": "Haki", "target": "الهاكي"}])
        self.assertEqual(out2, "الهاكي قوي")

    def test_applicable_and_signature(self):
        entries = [
            {"source": "Zoro", "target": "زورو", "default_translation": "زورو"},
            {"source": "Sanji", "target": "سانجي", "default_translation": "سانجي"},
        ]
        applicable = glossary.applicable_entries("Zoro is here", entries)
        self.assertEqual([e["source"] for e in applicable], ["Zoro"])
        sig1 = glossary.signature(entries)
        entries[0]["target"] = "رورونوا زورو"
        self.assertNotEqual(sig1, glossary.signature(entries))


class CacheTests(unittest.TestCase):
    def setUp(self):
        reset_database()

    def test_dedupe_and_glossary_after_cache(self):
        calls = []

        def fake_translate(texts, source_lang="en", provider="google", **kw):
            calls.append(list(texts))
            return ["AR:" + t for t in texts]

        entries = [{"source": "world", "target": "العالم", "default_translation": "AR:world"}]
        with mock.patch.object(translator, "translate_texts", side_effect=fake_translate):
            first = pipeline._translate_with_cache(
                ["hello", "hello", "world"], "en", "google", glossary_entries=entries
            )
            second = pipeline._translate_with_cache(["hello", "world"], "en", "google", glossary_entries=entries)
        self.assertEqual(first, ["AR:hello", "AR:hello", "العالم"])
        self.assertEqual(second, ["AR:hello", "العالم"])
        # Only one provider call, with duplicates removed.
        self.assertEqual(calls, [["hello", "world"]])

        # Changing the glossary target must take effect without calling the provider again.
        entries2 = [{"source": "world", "target": "الدنيا", "default_translation": "AR:world"}]
        with mock.patch.object(translator, "translate_texts", side_effect=fake_translate):
            third = pipeline._translate_with_cache(["world"], "en", "google", glossary_entries=entries2)
        self.assertEqual(third, ["الدنيا"])
        self.assertEqual(len(calls), 1)

    def test_llm_cache_key_depends_on_model(self):
        calls = []

        def fake_translate(texts, source_lang="en", provider="google", llm_config=None, **kw):
            calls.append((provider, (llm_config or {}).get("model")))
            return [f"{provider}:{(llm_config or {}).get('model')}:{t}" for t in texts]

        with mock.patch.object(translator, "translate_texts", side_effect=fake_translate):
            a = pipeline._translate_with_cache(["hello"], "en", "llm", llm_config={"model": "m1"})
            b = pipeline._translate_with_cache(["hello"], "en", "llm", llm_config={"model": "m1"})
            c = pipeline._translate_with_cache(["hello"], "en", "llm", llm_config={"model": "m2"})
        self.assertEqual(a, ["llm:m1:hello"])
        self.assertEqual(b, ["llm:m1:hello"])
        self.assertEqual(c, ["llm:m2:hello"])
        self.assertEqual(calls, [("llm", "m1"), ("llm", "m2")])


class TypesettingTests(unittest.TestCase):
    def _canvas(self):
        img = Image.new("RGB", (240, 160), "white")
        arr = np.asarray(img, dtype=np.float32).copy()
        return img, arr, ImageDraw.Draw(img)

    def test_overflow_leaves_art_untouched(self):
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        block = {
            "rect": [50, 60, 80, 25],
            "median_h": 16,
            "text": "Hi",
            "translated": "مرحبا بكم في عالم القراصنة المطاطي الرحب",
            "box": [20, 20, 110, 80],
        }
        with mock.patch.object(translator, "find_arabic_font", return_value=app_config.font_path_for("majallab")):
            ok = translator._draw_block(img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=22)
        self.assertFalse(ok)
        self.assertTrue(block.get("overflow"))
        self.assertTrue(np.array_equal(before, np.asarray(img)), "art was modified even though text did not fit")

    def test_fitting_text_is_drawn(self):
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        block = {
            "rect": [60, 40, 140, 80],
            "median_h": 34,
            "text": "Hi",
            "translated": "مرحبا",
            "box": [40, 30, 200, 120],
        }
        ok = translator._draw_block(img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8)
        self.assertTrue(ok)
        self.assertFalse(block.get("overflow"))
        self.assertFalse(np.array_equal(before, np.asarray(img)))

    def test_outline_style_does_not_fill_background(self):
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        block = {
            "rect": [60, 40, 120, 60],
            "median_h": 30,
            "text": "A long caption outside bubbles",
            "translated": "نص سردي طويل خارج الفقاعات",
            "box": [30, 25, 200, 125],
            "sfx": False,
        }
        ok = translator._draw_block(
            img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8, caption_style="outline"
        )
        self.assertTrue(ok)
        after = np.asarray(img)
        # Corner pixels inside the box but away from glyphs must stay white in outline mode.
        self.assertTrue(np.array_equal(before[30, 35], after[30, 35]))
        self.assertFalse(np.array_equal(before, after))

    def _bubble_canvas(self):
        rng = np.random.default_rng(7)
        base = rng.integers(70, 150, size=(300, 420, 3), dtype=np.uint8)
        img = Image.fromarray(base, "RGB")
        d = ImageDraw.Draw(img)
        d.ellipse([90, 40, 330, 260], fill=(250, 250, 248), outline=(10, 10, 12), width=5)
        font = ImageFont.truetype(app_config.font_path_for("majallab"), 32)
        d.text((210, 150), "HELLO THERE", fill=(20, 20, 24), font=font, anchor="mm")
        arr = np.asarray(img, dtype=np.float32).copy()
        return img, arr, ImageDraw.Draw(img)

    def test_bubble_lettering_is_cleaned_inside_and_border_kept(self):
        img, arr, draw = self._bubble_canvas()
        before = np.asarray(img).copy()
        rect = (100, 130, 320, 170)
        block = {
            "rect": list(rect),
            "median_h": 32,
            "text": "HELLO THERE",
            "translated": "مرحبا بكم يا أصدقاء",
            "line_rects": [[103, 132, 317, 168]],
        }
        container = translator._find_container(img, arr, block, rect, 32.0)
        self.assertIsNotNone(container)
        fill = [int(v) for v in container["fill"]]
        self.assertTrue(all(v >= 240 for v in fill), fill)

        # Every original dark glyph pixel inside the text line is covered by the cleanup mask
        # (the bubble outline itself is kept).
        gx, gy = container["erase_origin"]
        mask = container["erase_mask"]
        sub_mask = mask[132 - gy:168 - gy, 103 - gx:317 - gx]
        dark = before[132:168, 103:317].max(axis=2) < 80
        covered = float((sub_mask & dark).sum()) / max(1, int(dark.sum()))
        self.assertGreater(covered, 0.95)

        ok = translator._draw_block(
            img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8
        )
        self.assertTrue(ok)
        self.assertTrue(block.get("rendered"))
        self.assertTrue(block.get("container"))
        self.assertFalse(block.get("overflow"))
        after = np.asarray(img)
        # Artwork outside the bubble is untouched (top-left and bottom-right corners).
        self.assertTrue(np.array_equal(before[5, 5], after[5, 5]))
        self.assertTrue(np.array_equal(before[295, 415], after[295, 415]))
        # The bubble border survives.
        self.assertLess(int(after[42, 210].max()), 120)
        # Something new (Arabic ink) was drawn inside the bubble.
        inner = after[60:240, 110:310]
        self.assertGreater(int((inner.max(axis=2) < 90).sum()), 40)

    def test_container_must_overlap_the_block_not_a_neighbouring_panel(self):
        rng = np.random.default_rng(5)
        base = rng.integers(70, 150, size=(300, 420, 3), dtype=np.uint8)
        img = Image.fromarray(base, "RGB")
        ImageDraw.Draw(img).rectangle([60, 40, 340, 170], fill=(255, 255, 255))
        arr = np.asarray(img, dtype=np.float32).copy()
        rect = (100, 156, 300, 190)
        block = {"rect": list(rect), "median_h": 32.0, "line_rects": [[105, 158, 295, 188]]}
        self.assertIsNone(translator._find_container(img, arr, block, rect, 32.0))

    def test_large_lettering_filling_bubble_still_found_as_container(self):
        img = Image.new("RGB", (360, 300), (185, 180, 170))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle(
            [60, 40, 300, 260], radius=36, fill=(206, 236, 255), outline=(22, 74, 145), width=6
        )
        font = ImageFont.truetype(app_config.font_path_for("majallab"), 50)
        draw.text((180, 110), "BRRRI", fill=(10, 60, 120), font=font, anchor="mm")
        draw.text((180, 180), "INGG", fill=(10, 60, 120), font=font, anchor="mm")
        arr = np.asarray(img, dtype=np.float32)
        block = {
            "rect": [95, 70, 265, 225],
            "median_h": 48,
            "text": "BRRRI INGG",
            "line_rects": [[95, 70, 265, 145], [95, 150, 265, 225]],
        }
        cont = translator._find_container(img, arr, block, (95, 70, 265, 225), 48.0)
        self.assertIsNotNone(cont, "bubble with big lettering must still be detected")
        fill = cont["fill"]
        self.assertGreater(fill[2], fill[0], "bubble tint should be preserved")
        self.assertGreaterEqual(cont["text_box"][2] - cont["text_box"][0], 0.82 * 170)

    def test_two_blocks_in_one_bubble_are_merged_not_overwritten(self):
        tmp = Path(tempfile.mkdtemp(prefix="hibr-render-"))
        try:
            img, _arr, _d = self._bubble_canvas()
            src = tmp / "src.png"
            img.save(src)
            dst = tmp / "out.jpg"
            layout = {
                "version": translator.LAYOUT_VERSION,
                "width": img.width,
                "height": img.height,
                "blocks": [
                    {"rect": [110, 136, 208, 172], "line_rects": [[112, 138, 205, 170]], "median_h": 32,
                     "text": "HELLO", "translated": "مرحبا"},
                    {"rect": [214, 136, 312, 172], "line_rects": [[216, 138, 310, 170]], "median_h": 32,
                     "text": "THERE", "translated": "بالعالم"},
                ],
            }
            drawn = translator.render_layout(
                src, dst, layout, font_path=app_config.font_path_for("majallab"), min_font_size=8
            )
            self.assertEqual(drawn, 1)
            first, second = layout["blocks"]
            self.assertTrue(first.get("rendered"))
            self.assertFalse(second.get("rendered"))
            self.assertEqual(second.get("skipped"), "merged")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_separate_bubbles_sharing_one_white_region_are_not_merged(self):
        tmp = Path(tempfile.mkdtemp(prefix="hibr-render-"))
        try:
            img = Image.new("RGB", (300, 420), (150, 150, 150))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([30, 30, 270, 390], radius=30, fill=(255, 255, 255))
            font = ImageFont.truetype(app_config.font_path_for("majallab"), 20)
            d.text((150, 100), "FIRST LINE", fill=(20, 20, 20), font=font, anchor="mm")
            d.text((150, 320), "SECOND LINE", fill=(20, 20, 20), font=font, anchor="mm")
            src, dst = tmp / "src.png", tmp / "out.jpg"
            img.save(src)
            layout = {
                "version": translator.LAYOUT_VERSION,
                "width": img.width,
                "height": img.height,
                "blocks": [
                    {"rect": [80, 85, 220, 115], "line_rects": [[82, 87, 218, 113]], "median_h": 20,
                     "text": "FIRST LINE", "translated": "السطر الأول هنا"},
                    {"rect": [75, 305, 225, 335], "line_rects": [[78, 307, 222, 333]], "median_h": 20,
                     "text": "SECOND LINE", "translated": "السطر الثاني هنا"},
                ],
            }
            drawn = translator.render_layout(
                src, dst, layout, font_path=app_config.font_path_for("majallab"), min_font_size=8
            )
            self.assertEqual(drawn, 2)
            for block in layout["blocks"]:
                self.assertTrue(block.get("rendered"), block)
                self.assertNotEqual(block.get("skipped"), "merged")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_credit_and_foreign_artwork_text_are_left_untouched(self):
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        fp = app_config.font_path_for("majallab")
        cases = [
            (
                {"rect": [20, 20, 220, 50], "median_h": 22, "text": "TYPESETTERS: PURPLE",
                 "translated": "المُخرج الفني: بيربل"},
                "credit",
            ),
            (
                {"rect": [20, 20, 220, 50], "median_h": 22, "text": "神官の VRMMO冒険記",
                 "translated": "مغامرات VRMMO"},
                "art",
            ),
        ]
        for block, reason in cases:
            ok = translator._draw_block(img, arr, draw, block, fp, min_font_size=8)
            self.assertFalse(ok)
            self.assertFalse(block.get("rendered"))
            self.assertEqual(block.get("skipped"), reason)
            self.assertTrue(np.array_equal(before, np.asarray(img)))

    def test_busy_artwork_blocks_are_never_painted_over(self):
        rng = np.random.default_rng(11)
        base = rng.integers(0, 256, size=(300, 400, 3), dtype=np.uint8)
        img = Image.fromarray(base, "RGB")
        arr = np.asarray(img, dtype=np.float32).copy()
        before = np.asarray(img).copy()
        draw = ImageDraw.Draw(img)
        block = {
            "rect": [80, 100, 320, 180],
            "median_h": 24,
            "text": "POWER UP",
            "translated": "قوة هائلة",
            "line_rects": [[84, 104, 316, 176]],
        }
        ok = translator._draw_block(
            img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8
        )
        self.assertFalse(ok)
        self.assertFalse(block.get("rendered"))
        self.assertEqual(block.get("skipped"), "background")
        self.assertTrue(np.array_equal(before, np.asarray(img)))

    def test_typeset_text_strips_ocr_latin_prefix_and_credit_detection(self):
        raw = "JINBE'SCHIVALROUSJOURNEYVOL12: \"الآثار الموجودة فوق مدينة الميناء\""
        self.assertEqual(translator._typeset_text(raw), "\"الآثار الموجودة فوق مدينة الميناء\"")
        self.assertEqual(translator._typeset_text("قال VRMMO إن EK قوي"), "قال VRMMO إن EK قوي")
        for text in (
            "Support us by Reading at Lyrascans.com",
            "Join our discord at discord.gg/JABdT4sA",
            "TYPESETTERS: PURPLE",
            "RAW PROVIDER: POWERMANGA",
            "TL/N: probably an FF reference",
            "TL#: He didn't finish any of his words.",
            "RP",
        ):
            self.assertTrue(translator._is_credit_block({"text": text, "translated": ""}), text)
        self.assertFalse(translator._is_credit_block({"text": "HEY~~ WHAT'S THE PROBLEM?", "translated": ""}))

    def test_short_ocr_fragments_are_skipped_as_junk(self):
        for junk in ("CLIT", "NIG", "MO", "OTHE", "PANt..."):
            self.assertTrue(translator._is_short_junk(junk), junk)
        for ok in ("OH", "HMM?", "I'M", "NOPE", "HELLO", "LONGFEI"):
            self.assertFalse(translator._is_short_junk(ok), ok)
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        block = {
            "rect": [60, 40, 140, 80],
            "median_h": 34,
            "text": "CLIT",
            "translated": "البظر",
            "box": [40, 30, 200, 120],
        }
        ok = translator._draw_block(
            img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8
        )
        self.assertFalse(ok)
        self.assertEqual(block.get("skipped"), "junk")
        self.assertTrue(np.array_equal(before, np.asarray(img)))

    def test_huge_fallback_block_spanning_panels_is_left_untouched(self):
        img, arr, draw = self._canvas()
        before = np.asarray(img).copy()
        block = {
            "rect": [10, 10, 220, 120],
            "median_h": 12,
            "text": "A HUGE CAPTION",
            "translated": "نص كبير جدًا يغطي عدة لوحات",
            "line_rects": [[12, 12, 218, 118]],
        }
        ok = translator._draw_block(
            img, arr, draw, block, app_config.font_path_for("majallab"), min_font_size=8,
            container=None,
        )
        self.assertFalse(ok)
        self.assertEqual(block.get("skipped"), "background")
        self.assertTrue(np.array_equal(before, np.asarray(img)))

    def test_localized_text_box_stays_inside_its_own_caption(self):
        # One connected background region spanning two stacked captions (joined
        # by a thin bridge); each block's retry box must stay in its own caption.
        surface = np.zeros((240, 200), dtype=bool)
        surface[20:100, 20:180] = True
        surface[120:220, 20:180] = True
        surface[20:220, 20:26] = True
        container = {
            "surface": surface,
            "erase_origin": (0, 0),
            "text_box": [20, 20, 180, 220],
            "fill": (255, 255, 255),
        }
        top = translator._localized_text_box(container, (40, 35, 160, 85), 16.0)
        self.assertIsNotNone(top)
        self.assertGreaterEqual(top[0], 0)
        self.assertLessEqual(top[1], 35)
        self.assertLessEqual(top[3], 110)
        self.assertGreaterEqual(top[2] - top[0], 0.82 * 120)
        self.assertGreaterEqual(top[3] - top[1], 0.78 * 50)
        bottom = translator._localized_text_box(container, (40, 135, 160, 195), 16.0)
        self.assertIsNotNone(bottom)
        self.assertGreaterEqual(bottom[1], 110)
        self.assertLessEqual(bottom[3], 230)
        self.assertGreaterEqual(bottom[2] - bottom[0], 0.82 * 120)
        self.assertGreaterEqual(bottom[3] - bottom[1], 0.78 * 60)

    def test_flat_surface_cleanup_and_busy_art_rejection(self):
        rng = np.random.default_rng(3)
        busy = rng.integers(0, 256, size=(200, 320, 3), dtype=np.uint8).astype(np.float32)
        self.assertIsNone(translator._flat_surface(busy, (60, 60, 260, 120), 24.0))

        img = Image.new("RGB", (320, 200), (246, 244, 240))
        font = ImageFont.truetype(app_config.font_path_for("majallab"), 28)
        ImageDraw.Draw(img).text((160, 100), "SEE YOU SOON", fill=(18, 18, 22), font=font, anchor="mm")
        arr = np.asarray(img, dtype=np.float32).copy()
        rect = (55, 80, 265, 120)
        bg = translator._flat_surface(arr, rect, 28.0)
        self.assertIsNotNone(bg)
        block = {"rect": list(rect), "median_h": 28.0, "line_rects": [[58, 84, 262, 118]], "text": "SEE YOU SOON"}
        cleaned = translator._fallback_clean(img, arr, block, rect, 28.0, bg)
        self.assertIsNotNone(cleaned)
        roi, (rx0, ry0) = cleaned
        region = roi[80 - ry0:120 - ry0, 55 - rx0:265 - rx0]
        self.assertLess(float((region.max(axis=2) < 120).mean()), 0.01)

    def test_stale_layouts_are_rebuilt_but_edited_ones_kept(self):
        self.assertTrue(pipeline._layout_is_stale({"version": 1}))
        self.assertTrue(pipeline._layout_is_stale({}))
        self.assertFalse(pipeline._layout_is_stale({"version": translator.LAYOUT_VERSION}))
        self.assertFalse(pipeline._layout_is_stale({"version": 1, "edited": True}))

    def test_render_layout_produces_image_and_marks_overflow(self):
        tmp = Path(tempfile.mkdtemp(prefix="hibr-render-"))
        try:
            src = tmp / "src.jpg"
            Image.new("RGB", (240, 160), "white").save(src)
            dst = tmp / "out.jpg"
            layout = {
                "version": 1,
                "width": 240,
                "height": 160,
                "blocks": [
                    {
                        "rect": [60, 40, 140, 80],
                        "median_h": 34,
                        "text": "Hi",
                        "translated": "مرحبا",
                        "hidden": False,
                    },
                    {
                        "rect": [10, 10, 30, 24],
                        "median_h": 14,
                        "text": "HELLO",
                        "translated": "نص طويل جدا لا يتسع أبدا داخل هذا المربع الصغير",
                        "hidden": False,
                    },
                ],
            }
            drawn = translator.render_layout(
                src, dst, layout, font_path=app_config.font_path_for("majallab"), min_font_size=16
            )
            self.assertTrue(dst.exists())
            self.assertEqual(drawn, 1)
            self.assertTrue(layout["blocks"][1].get("overflow"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SyncTests(unittest.TestCase):
    def setUp(self):
        reset_database()

    def test_new_vs_backfill_and_arabic_ready(self):
        now = models.utcnow()
        add_manga(MANGA_A, auto_translate=True, added_at=now - timedelta(hours=2), watch_started_at=now - timedelta(hours=1))
        add_chapter(MANGA_A, "0", source_id="seed", status="ready", is_translated=True)

        def fake_feed(manga_id, langs, limit=100, offset=0):
            if offset > 0:
                return []
            return [
                make_feed_item("old", "old", publish_at=now - timedelta(days=5)),
                make_feed_item("new-en", "101", publish_at=now - timedelta(minutes=5)),
                make_feed_item("new-ar", "102", language="ar", publish_at=now - timedelta(minutes=5)),
            ]

        with mock.patch.object(pipeline.md, "get_feed", side_effect=fake_feed):
            result = pipeline.sync_manga(MANGA_A)
        self.assertEqual(result["added"], 3)
        self.assertEqual(result["queued"], 1)
        self.assertFalse(result["initial"])

        with session_scope() as s:
            chapters = {c.number: c for c in s.scalars(select(models.Chapter).where(models.Chapter.manga_id == MANGA_A))}
            self.assertEqual(set(chapters), {"0", "old", "101", "102"})
            self.assertFalse(chapters["old"].is_new)
            self.assertEqual(chapters["old"].status, "available")
            self.assertFalse(chapters["old"].is_translated)
            self.assertTrue(chapters["101"].is_new)
            self.assertEqual(chapters["101"].status, "queued")
            self.assertTrue(chapters["102"].is_new)
            self.assertEqual(chapters["102"].status, "ready")
            self.assertTrue(chapters["102"].is_translated)
            jobs = list(s.scalars(select(models.Job)))
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].chapter_id, chapters["101"].id)

        # Second sync must not duplicate anything.
        with mock.patch.object(pipeline.md, "get_feed", side_effect=fake_feed):
            again = pipeline.sync_manga(MANGA_A)
        self.assertEqual(again["added"], 0)

    def test_import_more_chapters_uses_offset_and_does_not_queue(self):
        add_manga(MANGA_A)
        seen_offsets = []

        def fake_feed(manga_id, langs, limit=100, offset=0):
            seen_offsets.append(offset)
            if offset == 0:
                return [make_feed_item("n1", "1")]
            if offset == 100:
                return [make_feed_item("o1", "50"), make_feed_item("o2", "49")]
            return []

        with mock.patch.object(pipeline.md, "get_feed", side_effect=fake_feed):
            result = pipeline.import_more_chapters(MANGA_A, 10)
        self.assertIn(100, seen_offsets)
        self.assertEqual(result["added"], 2)
        with session_scope() as s:
            chapters = list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == MANGA_A)))
            self.assertEqual({c.number for c in chapters}, {"50", "49"})
            self.assertTrue(all(c.status == "available" and not c.is_new for c in chapters))
            self.assertEqual(len(list(s.scalars(select(models.Job)))), 0)


class QueueTests(unittest.TestCase):
    def setUp(self):
        reset_database()
        add_manga(MANGA_A, auto_translate=True)
        self.ch1 = add_chapter(MANGA_A, "1")
        self.ch2 = add_chapter(MANGA_A, "2")

    def test_priority_claim_and_control(self):
        j1 = pipeline.enqueue_translation(self.ch1, priority=50)
        j2 = pipeline.enqueue_translation(self.ch2, priority=100)
        self.assertEqual(pipeline._claim_next_job(), j2)
        with session_scope() as s:
            self.assertEqual(s.get(models.Job, j2).status, "running")
            self.assertEqual(s.get(models.Chapter, self.ch2).status, "translating")
            self.assertEqual(s.get(models.Job, j2).priority, 100)

        # Manual request on an already queued low-priority job raises its priority.
        pipeline.enqueue_translation(self.ch1, priority=100)
        with session_scope() as s:
            self.assertEqual(s.get(models.Job, j1).priority, 100)

        pipeline.pause_chapter(self.ch2)
        self.assertEqual(pipeline._get_control(j2), "pause")

        # Queue level pause/resume/cancel
        pipeline.pause_chapter(self.ch1)
        with session_scope() as s:
            self.assertEqual(s.get(models.Job, j1).status, "paused")
            self.assertEqual(s.get(models.Chapter, self.ch1).status, "paused")
        pipeline.resume_chapter(self.ch1)
        with session_scope() as s:
            self.assertEqual(s.get(models.Job, j1).status, "queued")
            self.assertEqual(s.get(models.Chapter, self.ch1).status, "queued")
        pipeline.cancel_chapter(self.ch1)
        with session_scope() as s:
            self.assertEqual(s.get(models.Job, j1).status, "cancelled")
            self.assertEqual(s.get(models.Chapter, self.ch1).status, "available")

    def test_bulk_translate_only_queues_untranslated(self):
        add_chapter(MANGA_A, "3", language="ar", status="ready", is_translated=True)
        add_chapter(MANGA_A, "4", status="ready", is_translated=True)
        add_chapter(MANGA_A, "5", status="failed", error="boom")
        res = pipeline.bulk_translate(MANGA_A, limit=10)
        self.assertEqual(res["queued"], 2)  # ch1, ch2 and failed ch5 excluded unless include_failed
        with session_scope() as s:
            jobs = list(s.scalars(select(models.Job)))
            self.assertEqual(len(jobs), 2)
            self.assertTrue(all(j.priority == 50 for j in jobs))

    def test_single_page_failure_does_not_abort_other_pages(self):
        chapter_id = add_chapter(MANGA_A, "7", pages_count=2)
        seed_page(chapter_id, 0)
        seed_page(chapter_id, 1)
        job_id = pipeline.enqueue_translation(chapter_id, priority=100)
        claimed = pipeline._claim_next_job()
        self.assertEqual(claimed, job_id)

        real_fake = fake_layout

        def flaky_analyze(src_path, translate_fn):
            if Path(src_path).name == "001.jpg":
                raise RuntimeError("HTTP 429 Too Many Requests")
            return real_fake(src_path, translate_fn)

        def fake_translate(texts, source_lang="en", provider="google", **kw):
            return ["مرحبا"] * len(texts)

        with mock.patch.object(translator, "analyze_page", side_effect=flaky_analyze), mock.patch.object(
            translator, "translate_texts", side_effect=fake_translate
        ), mock.patch.object(pipeline, "ensure_original_pages", side_effect=lambda cid: [(0, "orig/000.jpg"), (1, "orig/001.jpg")]):
            pipeline._run_translation_job(job_id)

        with session_scope() as s:
            job = s.get(models.Job, job_id)
            chapter = s.get(models.Chapter, chapter_id)
            pages = {p.index: p for p in s.scalars(select(models.Page).where(models.Page.chapter_id == chapter_id))}
            self.assertEqual(job.status, "failed")
            self.assertIn("429", job.error)
            self.assertEqual(chapter.status, "failed")
            self.assertFalse(chapter.is_translated)
            self.assertTrue((pipeline.chapter_dir(chapter_id) / "ar" / "000.jpg").exists())
            self.assertFalse((pipeline.chapter_dir(chapter_id) / "ar" / "001.jpg").exists())
            self.assertTrue((pipeline.chapter_dir(chapter_id) / "layout" / "000.json").exists())
            self.assertIsNone(pages[0].error)
            self.assertIn("429", pages[1].error)

    def test_successful_job_marks_ready_and_saves_layouts(self):
        chapter_id = add_chapter(MANGA_A, "8", pages_count=2)
        seed_page(chapter_id, 0)
        seed_page(chapter_id, 1)
        job_id = pipeline.enqueue_translation(chapter_id, priority=100)
        self.assertEqual(pipeline._claim_next_job(), job_id)
        with mock.patch.object(translator, "analyze_page", side_effect=fake_layout), mock.patch.object(
            translator, "translate_texts", side_effect=lambda texts, **kw: ["ترجمة"] * len(texts)
        ), mock.patch.object(pipeline, "ensure_original_pages", side_effect=lambda cid: [(0, "orig/000.jpg"), (1, "orig/001.jpg")]):
            pipeline._run_translation_job(job_id)
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            chapter = s.get(models.Chapter, chapter_id)
            self.assertEqual((job.status, job.progress), ("done", 100))
            self.assertEqual((chapter.status, chapter.is_translated), ("ready", True))
        for idx in (0, 1):
            self.assertTrue((pipeline.chapter_dir(chapter_id) / "ar" / f"{idx:03d}.jpg").exists())
            self.assertTrue((pipeline.chapter_dir(chapter_id) / "layout" / f"{idx:03d}.json").exists())

    def test_recover_stuck_running_job(self):
        job_id = pipeline.enqueue_translation(self.ch1, priority=100)
        self.assertEqual(pipeline._claim_next_job(), job_id)
        pipeline._recover_stuck_jobs()
        with session_scope() as s:
            job = s.get(models.Job, job_id)
            chapter = s.get(models.Chapter, self.ch1)
            self.assertEqual(job.status, "queued")
            self.assertIsNone(job.started_at)
            self.assertEqual(chapter.status, "queued")

    def test_friendly_error_messages(self):
        self.assertIn("MangaPlus", pipeline.friendly_error("MangaDex at-home HTTP 404"))
        self.assertIn("429", pipeline.friendly_error("MangaDex HTTP 429"))
        self.assertIn("الاتصال", pipeline.friendly_error(RuntimeError("connection timed out")))
        self.assertIn("الترجمة", pipeline.friendly_error("all providers failed"))
        self.assertIn("ماسح الفيروسات", pipeline.friendly_error("[WinError 32] being used by another process"))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        from app.main import app

        cls._ctx = TestClient(app)
        cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._ctx.__exit__(None, None, None)

    def setUp(self):
        reset_database()

    def test_settings_validation_and_roundtrip(self):
        r = self.client.get("/api/settings")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("fonts", data)
        self.assertEqual(data["translation_provider"], "google")

        r = self.client.put("/api/settings", json={"arabic_font": "does-not-exist"})
        self.assertEqual(r.status_code, 400)

        r = self.client.put(
            "/api/settings",
            json={
                "translation_provider": "llm",
                "arabic_font": "arialbd",
                "text_scale": 9,
                "min_font_size": 1,
                "caption_style": "outline",
                "llm_base_url": "http://localhost:11434/v1",
                "llm_model": "qwen2.5:7b",
                "llm_api_key": "secret-key",
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        updated = r.json()
        self.assertEqual(updated["translation_provider"], "llm")
        self.assertEqual(updated["arabic_font"], "arialbd")
        self.assertEqual(updated["text_scale"], 1.3)
        self.assertEqual(updated["min_font_size"], 6)
        self.assertEqual(updated["caption_style"], "outline")
        self.assertTrue(updated["llm_api_key_set"])
        self.assertNotIn("llm_api_key", updated)

        r = self.client.put("/api/settings", json={"caption_style": "weird"})
        self.assertEqual(r.status_code, 400)

    def test_glossary_endpoints(self):
        add_manga(MANGA_A)
        r = self.client.get(f"/api/library/{MANGA_A}/glossary")
        self.assertEqual(r.status_code, 200)
        self.assertGreater(len(r.json()["entries"]), 10)

        with mock.patch.object(translator, "translate_texts", side_effect=lambda texts, **kw: ["X"] * len(texts)):
            r = self.client.put(
                f"/api/library/{MANGA_A}/glossary",
                json={"entries": [{"source": "Luffy", "target": "لوفي المطاطي"}, {"source": "Buggy", "target": "باغي"}]},
            )
        self.assertEqual(r.status_code, 200)
        entries = {e["source"].lower(): e for e in r.json()["entries"]}
        self.assertEqual(entries["luffy"]["target"], "لوفي المطاطي")
        self.assertEqual(entries["luffy"]["origin"], "custom")
        self.assertTrue(entries["luffy"]["overrides_builtin"])
        self.assertEqual(entries["buggy"]["origin"], "custom")

    def test_library_continue_and_progress(self):
        add_manga(MANGA_A, title="One Test")
        ch = add_chapter(MANGA_A, "3", pages_count=20)
        r = self.client.post(f"/api/chapters/{ch}/progress", json={"last_page": 4})
        self.assertEqual(r.status_code, 200)
        self.assertIsNotNone(r.json()["last_read_at"])

        r = self.client.get("/api/library")
        data = r.json()
        item = data["items"][0]
        self.assertEqual(item["chapters_count"], 1)
        self.assertEqual(item["chapters_read"], 0)
        self.assertEqual(item["last_read"]["chapter_id"], ch)
        self.assertEqual(item["last_read"]["last_page"], 4)
        self.assertEqual(len(data["continue"]), 1)
        cont = data["continue"][0]
        self.assertEqual(cont["chapter_id"], ch)
        self.assertEqual(cont["manga_id"], MANGA_A)

    def test_layout_editor_roundtrip_and_page_cache_headers(self):
        add_manga(MANGA_A)
        ch = add_chapter(MANGA_A, "1", pages_count=1)
        seed_page(ch, 0)

        def fake_translate(texts, source_lang="en", provider="google", **kw):
            return ["ترجمة أولية"] * len(texts)

        with mock.patch.object(translator, "analyze_page", side_effect=fake_layout), mock.patch.object(
            translator, "translate_texts", side_effect=fake_translate
        ):
            r = self.client.get(f"/api/chapters/{ch}/pages/0/layout")
            self.assertEqual(r.status_code, 200, r.text)
            layout = r.json()["layout"]
            self.assertEqual(len(layout["blocks"]), 2)
            self.assertEqual(layout["blocks"][0]["translated"], "ترجمة أولية")

            ar_file = pipeline.chapter_dir(ch) / "ar" / "000.jpg"
            self.assertTrue(ar_file.exists())

            r = self.client.put(
                f"/api/chapters/{ch}/pages/0/layout",
                json={"blocks": [{"translated": "نص معدل يدويًا", "hidden": False}, {"hidden": True}]},
            )
            self.assertEqual(r.status_code, 200, r.text)
            saved = json.loads((pipeline.chapter_dir(ch) / "layout" / "000.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["blocks"][0]["translated"], "نص معدل يدويًا")
            self.assertTrue(saved["blocks"][1]["hidden"])
            self.assertTrue(saved.get("edited"))

        r = self.client.get(f"/api/chapters/{ch}/pages/0?v=ar")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("cache-control"), "no-cache")
        r = self.client.get(f"/api/chapters/{ch}/pages/0/layout")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["layout"]["blocks"][0]["translated"], "نص معدل يدويًا")

    def test_pause_resume_cancel_ignore_endpoints(self):
        add_manga(MANGA_A)
        ch = add_chapter(MANGA_A, "1")
        r = self.client.post(f"/api/chapters/{ch}/translate")
        self.assertEqual(r.json()["status"], "queued")
        r = self.client.post(f"/api/chapters/{ch}/pause")
        self.assertEqual(r.json()["status"], "paused")
        r = self.client.post(f"/api/chapters/{ch}/resume")
        self.assertEqual(r.json()["status"], "queued")
        r = self.client.post(f"/api/chapters/{ch}/cancel")
        self.assertEqual(r.json()["status"], "available")
        r = self.client.post(f"/api/chapters/{ch}/ignore")
        self.assertEqual(r.json()["status"], "ignored")

    def test_storage_cleanup_and_backup_restore(self):
        add_manga(MANGA_A, title="Backed Up")
        ch = add_chapter(MANGA_A, "1", pages_count=1, status="ready", is_translated=True)
        seed_page(ch, 0)
        (pipeline.chapter_dir(ch) / "ar").mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (60, 90), "white").save(pipeline.chapter_dir(ch) / "ar" / "000.jpg")

        r = self.client.get("/api/storage")
        self.assertEqual(r.status_code, 200)
        self.assertGreater(r.json()["originals_bytes"], 0)

        # keep_recent=0 deletes originals of translated chapters, keeps Arabic pages.
        r = self.client.post("/api/storage/cleanup", json={"keep_recent": 0})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["chapters_cleaned"], 1)
        self.assertFalse((pipeline.chapter_dir(ch) / "orig").exists())
        self.assertTrue((pipeline.chapter_dir(ch) / "ar" / "000.jpg").exists())

        r = self.client.get("/api/backup")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-type"), "application/zip")
        backup_bytes = r.content
        archive = zipfile.ZipFile(io.BytesIO(backup_bytes))
        names = archive.namelist()
        self.assertIn("hibr.db", names)
        self.assertIn("manifest.json", names)

        # Add an extra manga, then restore: it must disappear.
        add_manga(MANGA_B, title="Should Vanish")
        r = self.client.post("/api/backup/restore", content=backup_bytes, headers={"Content-Type": "application/zip"})
        self.assertEqual(r.status_code, 200, r.text)
        titles = [m["title"] for m in self.client.get("/api/library").json()["items"]]
        self.assertEqual(titles, ["Backed Up"])

        # Garbage uploads are rejected cleanly.
        r = self.client.post("/api/backup/restore", content=b"not a zip", headers={"Content-Type": "application/zip"})
        self.assertEqual(r.status_code, 400)
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("hibr.db", b"garbage-not-sqlite")
        r = self.client.post("/api/backup/restore", content=bad.getvalue(), headers={"Content-Type": "application/zip"})
        self.assertEqual(r.status_code, 400)

    def test_autostart_status_shape(self):
        r = self.client.get("/api/autostart")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("supported", data)
        self.assertIn("enabled", data)

    # ---- features added with the 2.x pack: sources, notifications, cron, PIN ----

    def test_settings_reports_new_capabilities(self):
        data = self.client.get("/api/settings").json()
        self.assertEqual(data["storage_backend"], "sqlite")
        self.assertIsInstance(data["blob_persistence"], bool)
        self.assertIsInstance(data["cron_configured"], bool)
        self.assertIsInstance(data["pin_required"], bool)
        self.assertEqual({s["key"] for s in data["sources"]}, {"mangadex", "asq"})

    def test_search_asq_source(self):
        fake = {
            "id": "asq:one-piece",
            "title": "One Piece",
            "title_ar": None,
            "description": "",
            "cover_remote": "https://3asq.online/wp-content/uploads/2019/04/c.jpg",
            "cover_url": "https://3asq.online/manga/one-piece/",
            "year": None,
            "status": None,
            "tags": [],
            "original_language": "ja",
            "available_languages": ["ar"],
            "source": "asq",
        }
        with mock.patch.object(asq, "search", return_value=[dict(fake)]) as m:
            r = self.client.get("/api/search", params={"q": "ون بيس", "source": "asq"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["source"], "asq")
        item = body["results"][0]
        self.assertEqual(item["source"], "asq")
        self.assertFalse(item["in_library"])
        self.assertEqual(item["cover_url"], "/api/covers/asq:one-piece")
        m.assert_called_once_with("ون بيس")

        with mock.patch.object(asq, "browse", return_value=[dict(fake, id="asq:bleach")]) as mb:
            r = self.client.get("/api/search", params={"source": "asq"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["results"][0]["id"], "asq:bleach")
        mb.assert_called_once_with(limit=20)

        with mock.patch.object(asq, "search", side_effect=asq.AsqError("الموقع لا يستجيب")):
            r = self.client.get("/api/search", params={"q": "x", "source": "asq"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("لا يستجيب", r.json()["detail"])

    def test_library_add_asq_normalizes_slug(self):
        def fake_add(manga_id, auto_translate=None):
            add_manga(manga_id, title="One Piece", title_ar="ون بيس", source="asq")
            return {"added": 0, "queued": 0, "upgraded": 0, "chapter_ids": [], "initial": True}

        with mock.patch.object(pipeline, "add_to_library", side_effect=fake_add) as m:
            r = self.client.post("/api/library", json={"manga_id": "one-piece", "source": "asq"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(m.call_args[0][0], "asq:one-piece")
        body = r.json()
        self.assertEqual(body["id"], "asq:one-piece")
        self.assertEqual(body["source"], "asq")
        self.assertEqual(body["sync_result"]["added"], 0)

        with mock.patch.object(pipeline, "add_to_library", side_effect=asq.AsqError("تعذّر الاتصال بموقع العاشق")):
            r = self.client.post("/api/library", json={"manga_id": "asq:bad", "auto_translate": False})
        self.assertEqual(r.status_code, 502)
        self.assertIn("العاشق", r.json()["detail"])

    def test_import_library_batch(self):
        def fake_add(manga_id, auto_translate=None):
            add_manga(manga_id, title="Imported " + manga_id.split(":")[-1], source="asq" if manga_id.startswith("asq:") else "mangadex")
            return {"added": 3, "queued": 1, "upgraded": 0, "chapter_ids": [], "initial": True}

        items = [
            "https://3asq.online/manga/one-piece/",
            "https://mangadex.org/title/" + MANGA_B,
            "not a link",
            "asq:one-piece",
        ]
        with mock.patch.object(pipeline, "add_to_library", side_effect=fake_add) as m:
            r = self.client.post("/api/library/import", json={"items": items})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["imported"], 2)
        self.assertEqual(body["existing"], 1)
        self.assertEqual([x["status"] for x in body["results"]], ["imported", "imported", "error", "exists"])
        self.assertEqual(body["results"][0]["id"], "asq:one-piece")
        self.assertEqual(body["results"][0]["added"], 3)
        self.assertEqual(body["results"][1]["id"], MANGA_B)
        self.assertEqual(body["results"][2]["error"], "رابط أو معرّف غير صالح")
        self.assertEqual(body["results"][3]["title"], "Imported one-piece")
        self.assertEqual(m.call_count, 2)

        r = self.client.post("/api/library/import", json={"items": []})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/library/import", json={"items": ["https://example.com/not-manga"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["results"][0]["status"], "error")
        self.assertEqual(r.json()["imported"], 0)

    def test_asq_chapter_detail_and_library_source(self):
        add_manga("asq:one-piece", title="One Piece", title_ar="ون بيس", source="asq")
        ch = add_chapter(
            "asq:one-piece", "1", language="ar", source_id="asq:one-piece:01",
            source_base_url="https://3asq.online/manga/one-piece/01/", pages_count=0,
            status="ready", is_translated=True,
        )
        urls = [f"https://3asq.online/wp-content/uploads/WP-manga/data/x/{i:03d}.jpg" for i in range(4)]
        with mock.patch.object(asq, "get_chapter_pages", return_value=urls) as gcp:
            r = self.client.get(f"/api/chapters/{ch}")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["pages_count"], 4)
        self.assertEqual(data["manga"]["source"], "asq")
        self.assertEqual(data["manga"]["title_ar"], "ون بيس")
        gcp.assert_called_once_with("https://3asq.online/manga/one-piece/01/")
        with session_scope() as s:
            self.assertEqual(s.get(models.Chapter, ch).pages_count, 4)

        items = self.client.get("/api/library").json()["items"]
        self.assertEqual(items[0]["source"], "asq")

        # A second call no longer needs the network (the page count is cached).
        with mock.patch.object(asq, "get_chapter_pages", side_effect=AssertionError("cached")):
            r = self.client.get(f"/api/chapters/{ch}")
        self.assertEqual(r.json()["pages_count"], 4)

    def test_asq_cover_fetch_and_cache(self):
        info = {"title": "One Piece", "cover_remote": "https://3asq.online/wp-content/uploads/c.jpg"}

        def fake_cover(remote, dest):
            self.assertEqual(remote, info["cover_remote"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\xff\xd8\xff" + b"cover-bytes" * 40)
            return True

        cover_path = app_config.COVERS_DIR / "asq_cover-test.jpg"
        if cover_path.exists():
            cover_path.unlink()
        try:
            with mock.patch.object(asq, "get_manga", return_value=info) as gm, mock.patch.object(
                asq, "fetch_cover", side_effect=fake_cover
            ) as fc:
                r = self.client.get("/api/covers/asq:cover-test")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.content.startswith(b"\xff\xd8\xff"))
            self.assertEqual(r.headers["content-type"], "image/jpeg")
            gm.assert_called_once_with("asq:cover-test")
            fc.assert_called_once()
            # Second request is served from the local cache without touching the network.
            with mock.patch.object(asq, "get_manga", side_effect=AssertionError("should not refetch")):
                r2 = self.client.get("/api/covers/asq:cover-test")
            self.assertEqual(r2.status_code, 200)

            r = self.client.get("/api/covers/not-a-valid-id")
            self.assertEqual(r.status_code, 404)
        finally:
            if cover_path.exists():
                cover_path.unlink()

    def test_notification_endpoints(self):
        pipeline.notify("new_chapter", "فصول جديدة", "فصل 12", manga_id=MANGA_A)
        pipeline.notify("translation_done", "اكتملت الترجمة", "الفصل 3", manga_id=MANGA_A, chapter_id=9)
        r = self.client.get("/api/notifications")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["unread"], 2)
        self.assertEqual(len(data["items"]), 2)
        newest_id = data["items"][0]["id"]

        r = self.client.post("/api/notifications/read", json={"ids": [newest_id]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["changed"], 1)
        self.assertEqual(body["unread"], 1)

        r = self.client.post("/api/notifications/read", json={"all": True})
        self.assertEqual(r.json()["unread"], 0)

        r = self.client.get("/api/notifications", params={"limit": 1})
        self.assertEqual(len(r.json()["items"]), 1)

    def test_cron_poll_token(self):
        with mock.patch.dict(os.environ, {"HIBR_CRON_TOKEN": ""}):
            r = self.client.get("/api/cron/poll")
        self.assertEqual(r.status_code, 404)

        with mock.patch.dict(os.environ, {"HIBR_CRON_TOKEN": "s3cret"}):
            self.assertEqual(self.client.get("/api/cron/poll", params={"token": "wrong"}).status_code, 401)
            self.assertEqual(self.client.get("/api/cron/poll").status_code, 401)
            fake_result = {"checked": 2, "added": 1, "upgraded": 0, "queued": 0, "failed": 0, "errors": []}
            with mock.patch.object(pipeline, "cron_poll", return_value=fake_result) as cp:
                r = self.client.get("/api/cron/poll", params={"token": "s3cret"})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["checked"], 2)
                self.assertTrue(r.json()["ok"])
                cp.assert_called_once()
                r2 = self.client.post("/api/cron/poll", headers={"X-Hibr-Cron-Token": "s3cret"})
                self.assertEqual(r2.status_code, 200)

    def test_access_pin_guard(self):
        with mock.patch.dict(os.environ, {"HIBR_ACCESS_PIN": "2468"}):
            r = self.client.get("/api/library")
            self.assertEqual(r.status_code, 401)
            self.assertTrue(r.json()["pin_required"])
            self.assertEqual(r.headers.get("access-control-allow-origin"), "*")

            self.assertEqual(self.client.get("/api/library", headers={"X-Hibr-Pin": "0000"}).status_code, 401)
            self.assertEqual(self.client.get("/api/library", headers={"X-Hibr-Pin": "2468"}).status_code, 200)
            self.assertEqual(self.client.get("/api/library", params={"pin": "2468"}).status_code, 200)
            # Health checks and the external scheduler stay reachable without the PIN.
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            self.assertEqual(self.client.get("/api/settings").status_code, 401)

    def test_llm_test_endpoint(self):
        r = self.client.post("/api/llm/test", json={})
        self.assertEqual(r.status_code, 400)  # default base URL has no model configured

        with mock.patch.object(translator, "_llm_batch", return_value=["صباح الخير!"]) as lb:
            r = self.client.post(
                "/api/llm/test",
                json={
                    "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                    "model": "gemini-2.5-flash",
                    "api_key": "k",
                },
            )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"ok": True, "sample": "صباح الخير!"})
        cfg = lb.call_args.kwargs["config"]
        self.assertEqual(cfg["model"], "gemini-2.5-flash")
        self.assertEqual(cfg["api_key"], "k")

        with mock.patch.object(translator, "_llm_batch", side_effect=RuntimeError("401 Unauthorized")):
            r = self.client.post("/api/llm/test", json={"model": "x"})
        self.assertEqual(r.status_code, 502)

    def test_privacy_page(self):
        r = self.client.get("/privacy")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertIn("سياسة الخصوصية", r.text)


class AsqParserTests(unittest.TestCase):
    def test_ids_and_slugs(self):
        self.assertTrue(asq.is_asq_id("asq:one-piece"))
        self.assertFalse(asq.is_asq_id(MANGA_A))
        self.assertEqual(asq.slug_of("https://3asq.online/manga/one-piece/"), "one-piece")
        self.assertEqual(asq.slug_of("asq:one-piece"), "one-piece")
        self.assertEqual(asq.slug_of("https://3asq.online/manga/one-piece/ch-1/"), "one-piece")
        with self.assertRaises(asq.AsqError):
            asq.slug_of("asq:bad slug/with slash")
        self.assertTrue(asq.is_asq_chapter("asq:one-piece:01"))
        self.assertTrue(asq.is_asq_chapter("xyz", "https://3asq.online/manga/one-piece/01/"))
        self.assertFalse(asq.is_asq_chapter("uuid", None))

    def test_clean_title_strips_site_suffixes(self):
        self.assertEqual(asq.clean_title("مانجا One Piece مترجمة للعربية على موقع العاشق"), "One Piece")
        self.assertEqual(asq.clean_title("مانجا بليتش | موقع العاشق"), "بليتش")
        self.assertEqual(asq.clean_title("  "), "بدون عنوان")

    def test_parse_search(self):
        payload = {
            "success": True,
            "data": [
                {"title": "One Piece", "url": "https://3asq.online/manga/one-piece/", "type": "Manga"},
                {"title": "Dup", "url": "https://3asq.online/manga/one-piece/"},
                {"title": "Other", "url": "https://3asq.online/manga/other-manga/"},
                {"title": "Bad", "url": "https://3asq.online/genre/action/"},
                "garbage",
            ],
        }
        items = asq.parse_search(payload)
        self.assertEqual([i["id"] for i in items], ["asq:one-piece", "asq:other-manga"])
        self.assertEqual(items[0]["title"], "One Piece")
        self.assertEqual(items[0]["source"], "asq")
        self.assertEqual(items[0]["available_languages"], ["ar"])
        self.assertEqual(items[0]["cover_url"], "/api/covers/asq:one-piece")
        self.assertEqual(len(asq.parse_search(payload, limit=1)), 1)
        self.assertEqual(asq.parse_search({"success": False, "data": []}), [])

    def test_parse_browse(self):
        page = """<div class="c-tabs-item__content">
          <a href="https://3asq.online/manga/one-piece/">One Piece</a>
          <a href="https://3asq.online/manga/one-piece/">مكرر</a>
          <a href="https://3asq.online/manga/bleach/">بليتش</a>
          <a href="https://3asq.online/manga/page/2/">Next</a>
          <a href="https://3asq.online/manga/"></a>
        </div>"""
        items = asq.parse_browse(page)
        self.assertEqual([i["id"] for i in items], ["asq:one-piece", "asq:bleach"])
        self.assertEqual(items[1]["title"], "بليتش")
        self.assertEqual(len(asq.parse_browse(page, limit=1)), 1)

    def test_parse_manga_page(self):
        page = """<html><head><title>مانجا One Piece مترجمة للعربية على موقع العاشق</title>
        <meta property="og:image" content="https://3asq.online/wp-content/uploads/2019/04/v1-1.jpg" />
        <meta name="description" content="قصة القرصان لوفي" /></head><body>
        <h5>أسماء أخرى</h5></div><div class="summary-content">ون بيس</div>
        <h5>سنة الإصدار</h5><div class="summary-content"><a href="#">1997</a></div>
        <h5>الحالة</h5><div class="summary-content">مستمرة</div>
        <div class="genres-content"><a href="/manga-genre/100/">100%</a>, <a href="/manga-genre/3asq/">3asq</a>,
        <a href="/g1">أكشن</a>, <a href="/g2">مغامرة</a>, <a href="/g3">أكشن</a></div>
        </body></html>"""
        info = asq.parse_manga_page(page, "one-piece")
        self.assertEqual(info["id"], "asq:one-piece")
        self.assertEqual(info["title"], "One Piece")
        self.assertEqual(info["title_ar"], "ون بيس")
        self.assertEqual(info["year"], 1997)
        self.assertEqual(info["status"], "ongoing")
        self.assertEqual(info["cover_remote"], "https://3asq.online/wp-content/uploads/2019/04/v1-1.jpg")
        self.assertEqual(info["description"], "قصة القرصان لوفي")
        self.assertEqual(info["tags"], ["أكشن", "مغامرة"])
        self.assertEqual(info["source"], "asq")

    def test_parse_chapters(self):
        fragment = """<ul class="main version-chap no-volumn">
          <li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/1098/">1098 - المعركة الأخيرة</a></li>
          <li class="wp-manga-chapter "><a href="https://3asq.online/manga/one-piece/1097-5/">1097.5</a></li>
          <li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/1097/">1097 - عنوان</a></li>
          <li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/1098/">1098 - مكرر</a></li>
        </ul>"""
        items = asq.parse_chapters(fragment, "one-piece")
        self.assertEqual([i["number"] for i in items], ["1098", "1097.5", "1097"])
        self.assertEqual(items[0]["title"], "المعركة الأخيرة")
        self.assertEqual(items[0]["source_id"], "asq:one-piece:1098")
        self.assertEqual(items[0]["language"], "ar")
        self.assertEqual(items[0]["number_key"], "1098")
        self.assertIsNone(items[1]["title"])
        self.assertEqual(items[0]["source_base_url"], "https://3asq.online/manga/one-piece/1098/")
        self.assertEqual(items[0]["group_name"], "العاشق")

    def test_parse_chapter_images(self):
        page = """<div class="reading-content"><div class="page-break">
          <img id="image-0" src="https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/01.jpg" class="wp-manga-chapter-img" data-src="https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/001.jpg" alt="">
          <img src="data:image/gif;base64,AAAA" class="wp-manga-chapter-img" data-src="https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/002.jpg">
          <img class="wp-manga-chapter-img" data-lazy-src="https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/003.png">
          <img class="wp-manga-chapter-img" data-src="https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/002.jpg">
          <img class="other" data-src="https://example.com/ad.jpg">
        </div></div>"""
        urls = asq.parse_chapter_images(page)
        self.assertEqual(
            urls,
            [
                "https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/001.jpg",
                "https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/002.jpg",
                "https://3asq.online/wp-content/uploads/WP-manga/data/manga_x/abc/003.png",
            ],
        )

    def test_search_and_chapters_http_calls(self):
        calls = []

        class FakeResp:
            def __init__(self, text="", payload=None):
                self.status_code = 200
                self.text = text
                self._payload = payload

            def json(self):
                if self._payload is None:
                    raise ValueError("no json")
                return self._payload

        class FakeClient:
            def __init__(self, **kw):
                calls.append(("open", kw))

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, url, data=None, **kw):
                calls.append(("post", url, data))
                if url.endswith("/ajax/chapters/?t=1"):
                    return FakeResp(
                        text='<li class="wp-manga-chapter"><a href="https://3asq.online/manga/one-piece/01/">01</a></li>'
                    )
                return FakeResp(
                    payload={
                        "success": True,
                        "data": [{"title": "One Piece", "url": "https://3asq.online/manga/one-piece/"}],
                    }
                )

        with mock.patch.object(asq, "_client", side_effect=lambda **kw: FakeClient(**kw)):
            found = asq.search("one piece")
            chaps = asq.get_chapters("asq:one-piece")
        self.assertEqual(found[0]["id"], "asq:one-piece")
        self.assertEqual(chaps[0]["source_id"], "asq:one-piece:01")
        posts = [c for c in calls if c[0] == "post"]
        self.assertEqual(posts[0][1], asq.BASE_URL + "/wp-admin/admin-ajax.php")
        self.assertEqual(posts[0][2], {"action": "wp-manga-search-manga", "title": "one piece"})
        self.assertEqual(posts[1][1], asq.BASE_URL + "/manga/one-piece/ajax/chapters/?t=1")
        client_kwargs = [c[1] for c in calls if c[0] == "open"]
        self.assertEqual(len(client_kwargs), 2)
        self.assertTrue(all(kw.get("ajax") is True for kw in client_kwargs))
        self.assertEqual(client_kwargs[0].get("referer"), asq.BASE_URL + "/")
        self.assertEqual(client_kwargs[1].get("referer"), asq.BASE_URL + "/manga/one-piece/")

        # A non-200 answer becomes a friendly AsqError.
        class BadClient(FakeClient):
            def post(self, url, data=None, **kw):
                resp = FakeResp()
                resp.status_code = 503
                return resp

        with mock.patch.object(asq, "_client", side_effect=lambda **kw: BadClient(**kw)):
            with self.assertRaises(asq.AsqError):
                asq.get_chapters("asq:one-piece")

    def test_download_file_rejects_html(self):
        class StreamResp:
            status_code = 200
            headers = {"content-type": "text/html; charset=utf-8"}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_bytes(self, chunk_size=65536):
                yield b"<html>blocked</html>"

        class FakeClient:
            def __init__(self, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def stream(self, method, url):
                return StreamResp()

        dest = app_config.COVERS_DIR / "_asq_dl_test.jpg"
        if dest.exists():
            dest.unlink()
        with mock.patch.object(asq, "_client", side_effect=lambda **kw: FakeClient(**kw)), mock.patch.object(
            asq.time, "sleep", lambda *_: None
        ):
            with self.assertRaises(asq.AsqError):
                asq.download_file("https://3asq.online/x.jpg", dest, retries=1)
        self.assertFalse(dest.exists())


def _asq_chapter(number, slug, title=None, slug_manga="one-piece"):
    return {
        "source_id": f"asq:{slug_manga}:{slug}",
        "number": number,
        "number_key": number,
        "title": title,
        "volume": None,
        "language": "ar",
        "pages": 0,
        "publish_at": None,
        "group_name": "العاشق",
        "external_url": None,
        "source_base_url": f"https://3asq.online/manga/{slug_manga}/{slug}/",
    }


class AsqPipelineTests(unittest.TestCase):
    def setUp(self):
        reset_database()

    def test_add_asq_manga_and_sync_new_chapters(self):
        info = {
            "id": "asq:one-piece",
            "title": "One Piece",
            "title_ar": "ون بيس",
            "description": "قصة",
            "cover_remote": "https://3asq.online/wp-content/uploads/cover.jpg",
            "year": 1997,
            "status": "ongoing",
            "tags": ["أكشن"],
            "original_language": "ja",
            "available_languages": ["ar"],
            "source": "asq",
        }

        def fake_cover(remote, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\xff\xd8\xff" + b"0" * 600)
            return True

        feed = [_asq_chapter("1", "01", "البداية"), _asq_chapter("2", "02"), _asq_chapter("3", "03")]
        with mock.patch.object(asq, "get_manga", return_value=info), mock.patch.object(
            asq, "fetch_cover", side_effect=fake_cover
        ), mock.patch.object(asq, "get_chapters", return_value=feed), mock.patch.object(
            pipeline, "INITIAL_CHAPTER_LIMIT", 2
        ):
            result = pipeline.add_to_library("asq:one-piece")
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["queued"], 0)

        with session_scope() as s:
            manga = s.get(models.Manga, "asq:one-piece")
            self.assertEqual(manga.source, "asq")
            self.assertEqual(manga.title, "One Piece")
            self.assertEqual(manga.title_ar, "ون بيس")
            self.assertEqual(manga.year, 1997)
            self.assertTrue(manga.cover_file.endswith("asq_one-piece.jpg"))
            rows = list(s.scalars(select(models.Chapter).where(models.Chapter.manga_id == "asq:one-piece")))
            # The newest INITIAL_CHAPTER_LIMIT chapters were imported, quietly.
            self.assertEqual({c.number for c in rows}, {"2", "3"})
            self.assertTrue(all(c.language == "ar" and c.status == "ready" and c.is_translated for c in rows))
            self.assertTrue(all(not c.is_new for c in rows))
            self.assertEqual(list(s.scalars(select(models.Job))), [])

        # A genuinely new Arabic chapter arrives later.
        feed.append(_asq_chapter("4", "04", "جديد"))
        with mock.patch.object(asq, "get_chapters", return_value=feed):
            result = pipeline.sync_manga("asq:one-piece")
        # Chapter 1 was skipped by the initial window (backfill, not new) and 4 is genuinely new.
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["queued"], 0)
        with session_scope() as s:
            rows = {
                c.number: c
                for c in s.scalars(select(models.Chapter).where(models.Chapter.manga_id == "asq:one-piece"))
            }
            self.assertEqual(set(rows), {"1", "2", "3", "4"})
            self.assertTrue(rows["4"].is_new)
            self.assertEqual(rows["4"].status, "ready")
            self.assertEqual(rows["4"].title, "جديد")
            # Chapter 1 was skipped by the initial window, so it shows up as new here too.
            self.assertTrue(rows["1"].is_new)
            self.assertFalse(rows["2"].is_new)

        notifs = pipeline.list_notifications()
        self.assertEqual(notifs["unread"], 1)
        self.assertEqual(notifs["items"][0]["kind"], "new_chapter")
        self.assertIn("عربية", notifs["items"][0]["title"])
        self.assertIn("ون بيس", notifs["items"][0]["title"])

        # Syncing again adds nothing and sends no extra notification.
        with mock.patch.object(asq, "get_chapters", return_value=feed):
            again = pipeline.sync_manga("asq:one-piece")
        self.assertEqual(again["added"], 0)
        self.assertEqual(pipeline.list_notifications()["unread"], 1)

    def test_asq_import_more_chapters(self):
        add_manga("asq:x", title="X", source="asq")
        add_chapter("asq:x", "5", language="ar", source_id="asq:x:05", pages_count=0, status="ready", is_translated=True)
        feed = [_asq_chapter("3", "03", slug_manga="x"), _asq_chapter("4", "04", slug_manga="x"),
                _asq_chapter("5", "05", slug_manga="x"), _asq_chapter("6", "06", slug_manga="x")]
        with mock.patch.object(asq, "get_chapters", return_value=feed):
            result = pipeline.import_more_chapters("asq:x", 2)
        self.assertEqual(result["added"], 2)
        with session_scope() as s:
            rows = {c.number: c for c in s.scalars(select(models.Chapter).where(models.Chapter.manga_id == "asq:x"))}
        self.assertEqual(set(rows), {"3", "4", "5"})
        self.assertTrue(all(not c.is_new for c in rows.values()))
        self.assertTrue(all(c.status == "ready" and c.language == "ar" for c in rows.values()))

    def test_arabic_chapter_upgrades_english_one(self):
        add_manga(MANGA_A, title="Upgrade Me")
        en = add_chapter(
            MANGA_A, "10", language="en", status="ready", is_translated=True, pages_count=1, source_id="en-10"
        )
        seed_page(en, 0)
        ar_file = app_config.CHAPTERS_DIR / str(en) / "ar" / "000.jpg"
        ar_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (60, 90), "white").save(ar_file)
        with session_scope() as s:
            s.add(models.Job(chapter_id=en, status="queued", progress=0, message="في قائمة الانتظار"))
        with mock.patch.dict(os.environ, {"HIBR_PERSIST_BLOBS": "1"}):
            blobstore.sync_file(app_config.CHAPTERS_DIR / str(en) / "orig" / "000.jpg")
            feed = [make_feed_item("en-10", "10", language="en"), make_feed_item("ar-10", "10", language="ar")]
            with mock.patch.object(pipeline.md, "get_feed", return_value=feed):
                result = pipeline.sync_manga(MANGA_A)

            self.assertEqual(result["upgraded"], 1)
            self.assertEqual(result["added"], 0)

            with session_scope() as s:
                chapter = s.get(models.Chapter, en)
                self.assertEqual(chapter.language, "ar")
                self.assertTrue(chapter.is_translated)
                self.assertEqual(chapter.status, "ready")
                self.assertEqual(chapter.source_id, "ar-10")
                self.assertEqual(chapter.pages_count, 10)
                self.assertIsNone(chapter.error)
                self.assertEqual(list(s.scalars(select(models.Page).where(models.Page.chapter_id == en))), [])
                jobs = list(s.scalars(select(models.Job).where(models.Job.chapter_id == en)))
                self.assertEqual(jobs[0].status, "cancelled")
                self.assertEqual(len(list(s.scalars(select(models.Blob)))), 0)

            # Old English page files are gone (directory must not be recreated by chapter_dir()).
            self.assertFalse((app_config.CHAPTERS_DIR / str(en)).exists())

            # Syncing again does nothing (already Arabic).
            with mock.patch.object(pipeline.md, "get_feed", return_value=feed):
                again = pipeline.sync_manga(MANGA_A)
            self.assertEqual(again["upgraded"], 0)
            self.assertEqual(again["added"], 0)
        self.assertEqual(pipeline.list_notifications()["unread"], 0)

    def test_asq_chapter_pages_download_serve_and_restore(self):
        add_manga("asq:billy-bat", title="Billy Bat", source="asq")
        ch = add_chapter(
            "asq:billy-bat", "1", language="ar", source_id="asq:billy-bat:01",
            source_base_url="https://3asq.online/manga/billy-bat/01/", pages_count=0,
            status="ready", is_translated=True,
        )

        def fake_download(urls, dest_dir, chapter_url, workers=4):
            self.assertEqual(len(urls), 2)
            self.assertEqual(chapter_url, "https://3asq.online/manga/billy-bat/01/")
            (dest_dir / "orig").mkdir(parents=True, exist_ok=True)
            for i in range(2):
                Image.new("RGB", (40, 60), (230, 220, 200)).save(dest_dir / "orig" / f"{i:03d}.jpg")
            return [("orig/000.jpg", ".jpg"), ("orig/001.jpg", ".jpg")]

        urls = [
            "https://3asq.online/wp-content/uploads/WP-manga/data/x/000.jpg",
            "https://3asq.online/wp-content/uploads/WP-manga/data/x/001.jpg",
        ]
        with mock.patch.dict(os.environ, {"HIBR_PERSIST_BLOBS": "1"}), mock.patch.object(
            asq, "get_chapter_pages", return_value=urls
        ) as gcp, mock.patch.object(asq, "download_chapter_images", side_effect=fake_download):
            pages = pipeline.ensure_original_pages(ch)
            self.assertEqual(pages, [(0, "orig/000.jpg"), (1, "orig/001.jpg")])
            with session_scope() as s:
                chapter = s.get(models.Chapter, ch)
                self.assertEqual(chapter.pages_count, 2)
                rows = list(s.scalars(select(models.Page).where(models.Page.chapter_id == ch)))
                self.assertEqual({r.index for r in rows}, {0, 1})
                blob_paths = sorted(s.scalars(select(models.Blob.path)))
            self.assertEqual(blob_paths, [f"chapters/{ch}/orig/000.jpg", f"chapters/{ch}/orig/001.jpg"])

            path, mime, is_ar = pipeline.page_file_for_serving(ch, 1)
            self.assertEqual(path, app_config.CHAPTERS_DIR / str(ch) / "orig" / "001.jpg")
            self.assertEqual(mime, "image/jpeg")
            self.assertFalse(is_ar)
            original = path.read_bytes()

            # Losing the ephemeral disk must not lose the pages: they come back from the DB mirror.
            shutil.rmtree(app_config.CHAPTERS_DIR / str(ch))
            path2, _mime, _is_ar = pipeline.page_file_for_serving(ch, 1)
            self.assertTrue(path2.exists())
            self.assertEqual(path2.read_bytes(), original)
            # No additional network lookups happened for the cached/restorable pages.
            self.assertEqual(gcp.call_count, 1)

            # Chapter rows without a base URL still resolve via their asq:<slug>:<chap> id.
            ch2 = add_chapter(
                "asq:billy-bat", "2", language="ar", source_id="asq:billy-bat:02",
                source_base_url=None, pages_count=0, status="ready", is_translated=True,
            )

            def fake_download2(urls, dest_dir, chapter_url, workers=4):
                self.assertEqual(chapter_url, "https://3asq.online/manga/billy-bat/02/")
                (dest_dir / "orig").mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (40, 60), "white").save(dest_dir / "orig" / "000.jpg")
                return [("orig/000.jpg", ".jpg")]

            with mock.patch.object(asq, "download_chapter_images", side_effect=fake_download2):
                pipeline.ensure_original_pages(ch2)
            self.assertEqual(gcp.call_args[0][0], "https://3asq.online/manga/billy-bat/02/")


class NotificationAndBlobTests(unittest.TestCase):
    def setUp(self):
        reset_database()

    def tearDown(self):
        shutil.rmtree(app_config.COVERS_DIR / "_blobtest", ignore_errors=True)

    def test_notifications_list_after_mark_and_trim(self):
        pipeline.notify("new_chapter", "فصول جديدة", "نزل فصل", manga_id=MANGA_A)
        pipeline.notify("translation_done", "اكتملت الترجمة", "الفصل 1", manga_id=MANGA_A, chapter_id=7)
        data = pipeline.list_notifications()
        self.assertEqual(data["unread"], 2)
        ids = [i["id"] for i in data["items"]]
        self.assertEqual(len(ids), 2)
        self.assertGreater(ids[0], ids[1])  # newest first
        self.assertEqual(data["items"][0]["kind"], "translation_done")
        self.assertEqual(data["items"][0]["chapter_id"], 7)
        self.assertTrue(data["items"][0]["created_at"].endswith("Z"))

        after = pipeline.list_notifications(after_id=ids[1])
        self.assertEqual([i["id"] for i in after["items"]], [ids[0]])
        self.assertEqual(pipeline.mark_notifications_read(ids=[ids[1]]), 1)
        self.assertEqual(pipeline.list_notifications()["unread"], 1)
        self.assertEqual(pipeline.mark_notifications_read(mark_all=True), 1)
        self.assertEqual(pipeline.list_notifications()["unread"], 0)
        self.assertEqual(pipeline.mark_notifications_read(ids=[9999]), 0)

        with mock.patch.object(pipeline, "NOTIFICATION_KEEP", 5):
            for i in range(8):
                pipeline.notify("new_chapter", f"حدث {i}")
            with session_scope() as s:
                count = len(list(s.scalars(select(models.Notification))))
        self.assertEqual(count, 5)

    def test_translation_failure_records_notification(self):
        add_manga(MANGA_A, title="Failing Manga")
        ch = add_chapter(MANGA_A, "4", language="en")
        pipeline._notify_translation_failed(ch, "فشل التحميل")
        items = pipeline.list_notifications()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "translation_failed")
        self.assertIn("Failing Manga", items[0]["title"])
        self.assertIn("4", items[0]["body"])
        self.assertEqual(items[0]["chapter_id"], ch)

    def test_blobstore_sync_restore_delete_and_prefix(self):
        folder = app_config.COVERS_DIR / "_blobtest"
        a = folder / "a.jpg"
        b = folder / "sub" / "b.jpg"
        a.parent.mkdir(parents=True, exist_ok=True)
        b.parent.mkdir(parents=True, exist_ok=True)
        a.write_bytes(b"A" * 400)
        b.write_bytes(b"B" * 500)
        with mock.patch.dict(os.environ, {"HIBR_PERSIST_BLOBS": "0"}):
            self.assertFalse(blobstore.enabled())
            blobstore.sync_file(a)
        with session_scope() as s:
            self.assertIsNone(s.get(models.Blob, "covers/_blobtest/a.jpg"))

        with mock.patch.dict(os.environ, {"HIBR_PERSIST_BLOBS": "1"}):
            self.assertTrue(blobstore.enabled())
            self.assertTrue(blobstore.restore_file(a))  # local file already exists
            blobstore.sync_file(a)
            blobstore.sync_file(b)
            with session_scope() as s:
                paths = sorted(s.scalars(select(models.Blob.path)))
            self.assertEqual(paths, ["covers/_blobtest/a.jpg", "covers/_blobtest/sub/b.jpg"])

            a.unlink()
            b.unlink()
            self.assertTrue(blobstore.restore_file(a))
            self.assertEqual(a.read_bytes(), b"A" * 400)
            self.assertFalse(b.exists())
            self.assertFalse(blobstore.restore_file(folder / "missing.jpg"))

            blobstore.delete_path(a)
            a.unlink()
            self.assertFalse(blobstore.restore_file(a))

            blobstore.delete_prefix("covers/_blobtest")
            self.assertFalse(blobstore.restore_file(b))
            with session_scope() as s:
                self.assertEqual(len(list(s.scalars(select(models.Blob)))), 0)

            big = folder / "big.bin"
            big.write_bytes(b"x" * (blobstore.MAX_BLOB_BYTES + 1))
            blobstore.sync_file(big)
            with session_scope() as s:
                self.assertIsNone(s.get(models.Blob, "covers/_blobtest/big.bin"))

        with mock.patch.dict(os.environ, {"HIBR_PERSIST_BLOBS": ""}):
            # SQLite-only local installs keep using the plain filesystem.
            self.assertFalse(blobstore.enabled())


if __name__ == "__main__":
    unittest.main()
