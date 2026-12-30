from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("HIBR_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "hibr.db"
DATABASE_URL = os.getenv("HIBR_DATABASE_URL", f"sqlite:///{DB_PATH.as_posix()}")

COVERS_DIR = DATA_DIR / "covers"
CHAPTERS_DIR = DATA_DIR / "chapters"

MANGADEX_API = "https://api.mangadex.org"
MANGADEX_UPLOADS = "https://uploads.mangadex.org"
USER_AGENT = "MangaFlow/1.0 (local personal manga reader)"
MANGADEX_LANGS = ["ar", "en", "ja"]

INITIAL_CHAPTER_LIMIT = int(os.getenv("HIBR_INITIAL_CHAPTER_LIMIT", "30"))
POLL_INTERVAL_MINUTES = int(os.getenv("HIBR_POLL_INTERVAL_MINUTES", "20"))
POLL_PAGE_LIMIT = int(os.getenv("HIBR_POLL_PAGE_LIMIT", "100"))
REQUEST_TIMEOUT = float(os.getenv("HIBR_REQUEST_TIMEOUT", "30"))
DISABLE_WORKER = os.getenv("HIBR_DISABLE_WORKER", "0") == "1"

# Open-source fonts bundled with the project so Arabic typesetting also works on
# Linux hosts (e.g. Render) that do not ship the Windows fonts below.
BUNDLED_FONTS_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
BUNDLED_AMIRI_BOLD = str(BUNDLED_FONTS_DIR / "Amiri-Bold.ttf")

# Font choices for Arabic typesetting: (key, Arabic label, file path). All are
# standard Windows fonts with Arabic glyph coverage, plus the bundled Amiri Bold;
# the first available one wins.
ARABIC_FONT_OPTIONS: list[tuple[str, str, str]] = [
    ("majallab", "مجلة (Majalla Bold)", r"C:\Windows\Fonts\majallab.ttf"),
    ("arialbd", "Arial عريض", r"C:\Windows\Fonts\arialbd.ttf"),
    ("tahomabd", "Tahoma عريض", r"C:\Windows\Fonts\tahomabd.ttf"),
    ("segoeuib", "Segoe UI عريض", r"C:\Windows\Fonts\segoeuib.ttf"),
    ("calibrib", "Calibri عريض", r"C:\Windows\Fonts\calibrib.ttf"),
    ("tradbdo", "Traditional Arabic عريض", r"C:\Windows\Fonts\tradbdo.ttf"),
    ("arabtype", "Simplified Arabic عريض", r"C:\Windows\Fonts\arabtype.ttf"),
    ("amiri", "أميري عريض (Amiri Bold)", BUNDLED_AMIRI_BOLD),
]
DEFAULT_FONT_KEY = "majallab"

ARABIC_FONT_CANDIDATES = [
    os.getenv("HIBR_ARABIC_FONT", ""),
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\tahomabd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf",
    BUNDLED_AMIRI_BOLD,
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]


def available_fonts() -> list[dict]:
    items = []
    for key, label, path in ARABIC_FONT_OPTIONS:
        items.append({"key": key, "label": label, "available": Path(path).exists()})
    return items


def font_path_for(key: str | None) -> str:
    """Resolve a font key from settings to an existing font file, with fallbacks."""
    if key:
        for k, _label, path in ARABIC_FONT_OPTIONS:
            if k == key and Path(path).exists():
                return path
        if Path(key).exists():  # explicit file path
            return key
    for k, _label, path in ARABIC_FONT_OPTIONS:
        if k == DEFAULT_FONT_KEY and Path(path).exists():
            return path
    return find_arabic_font()


def find_arabic_font() -> str:
    for candidate in ARABIC_FONT_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    return ""


def ensure_dirs() -> None:
    for path in (DATA_DIR, COVERS_DIR, CHAPTERS_DIR):
        path.mkdir(parents=True, exist_ok=True)
