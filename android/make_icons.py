"""Generate the PWA + Android launcher icons for Hibr (run from project root).

    python android/make_icons.py

Uses the bundled Amiri Bold font so the Arabic letter "ح" renders everywhere
(the old icons shipped a fallback '؟' glyph because no Arabic font was used).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT = ROOT / "backend" / "assets" / "fonts" / "Amiri-Bold.ttf"
BG = (196, 69, 45, 255)        # #c4452d
CREAM = (255, 247, 236, 255)   # #fff7ec

LEGACY_SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
FOREGROUND_SIZES = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}


def draw_glyph(img: Image.Image, box_ratio: float, y_offset: float = 0.0) -> None:
    w, h = img.size
    font = ImageFont.truetype(str(FONT), int(min(w, h) * box_ratio))
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), "ح", font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (w - tw) / 2 - bbox[0]
    y = (h - th) / 2 - bbox[1] + h * y_offset
    draw.text((x, y), "ح", font=font, fill=CREAM)


def legacy_icon(size: int) -> Image.Image:
    scale = 4  # supersample for smooth edges
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = int(big * 0.22)
    draw.rounded_rectangle((0, 0, big - 1, big - 1), radius=radius, fill=BG)
    inset = int(big * 0.055)
    draw.rounded_rectangle(
        (inset, inset, big - 1 - inset, big - 1 - inset),
        radius=int(radius * 0.86), outline=CREAM, width=max(2, int(big * 0.028)),
    )
    draw_glyph(img, 0.60, -0.02)
    return img.resize((size, size), Image.LANCZOS)


def foreground_icon(size: int) -> Image.Image:
    scale = 4
    big = size * scale
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw_glyph(img, 0.42, -0.02)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    # Web / PWA icons
    frontend = ROOT / "frontend"
    legacy_icon(512).save(frontend / "icon-512.png")
    legacy_icon(192).save(frontend / "icon-192.png")

    # Android launcher icons
    res = ROOT / "android" / "res"
    for density, size in LEGACY_SIZES.items():
        folder = res / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        legacy_icon(size).save(folder / "ic_launcher.png")
        foreground_icon(FOREGROUND_SIZES[density]).save(folder / "ic_launcher_foreground.png")

    (res / "values").mkdir(parents=True, exist_ok=True)
    (res / "values" / "colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        '  <color name="ic_launcher_background">#C4452D</color>\n</resources>\n',
        encoding="utf-8",
    )
    anydpi = res / "mipmap-anydpi-v26"
    anydpi.mkdir(parents=True, exist_ok=True)
    (anydpi / "ic_launcher.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '  <background android:drawable="@color/ic_launcher_background" />\n'
        '  <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
        '</adaptive-icon>\n',
        encoding="utf-8",
    )
    print("icons written")


if __name__ == "__main__":
    main()
