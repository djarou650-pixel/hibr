from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("HIBR_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = DATA_DIR / "hibr.db"
DATABASE_URL = (os.getenv("HIBR_DATABASE_URL") or os.getenv("DATABASE_URL")
                or f"sqlite:///{DB_PATH.as_posix()}")

COVERS_DIR = DATA_DIR / "covers"
CHAPTERS_DIR = DATA_DIR / "chapters"

USER_AGENT = "Hibr/2.0 (personal Arabic manga reader)"

INITIAL_CHAPTER_LIMIT = int(os.getenv("HIBR_INITIAL_CHAPTER_LIMIT", "30"))
POLL_INTERVAL_MINUTES = int(os.getenv("HIBR_POLL_INTERVAL_MINUTES", "20"))
POLL_PAGE_LIMIT = int(os.getenv("HIBR_POLL_PAGE_LIMIT", "100"))
REQUEST_TIMEOUT = float(os.getenv("HIBR_REQUEST_TIMEOUT", "15"))
DISABLE_WORKER = os.getenv("HIBR_DISABLE_WORKER", "0") == "1"

# Catalog warming: bounded, polite ingestion of listing pages from the sole
# source so discover/filters/rankings/search have a large local pool. Each
# run fetches a few listing pages (sequentially, with a delay between pages)
# and enriches a few catalog rows with detail metadata; it never syncs
# chapters for catalog-only rows (that happens when a reader adds a work).
CATALOG_ENABLED = os.getenv("HIBR_CATALOG_ENABLED", "1") == "1"
CATALOG_PAGES_PER_RUN = max(1, min(12, int(os.getenv("HIBR_CATALOG_PAGES_PER_RUN", "4"))))
CATALOG_ENRICH_PER_RUN = max(0, min(40, int(os.getenv("HIBR_CATALOG_ENRICH_PER_RUN", "20"))))
CATALOG_INTERVAL_HOURS = max(0.25, float(os.getenv("HIBR_CATALOG_INTERVAL_HOURS", "6")))
CATALOG_MAX_ROWS = max(100, int(os.getenv("HIBR_CATALOG_MAX_ROWS", "3000")))
CATALOG_MAX_SOURCE_PAGE = max(4, min(200, int(os.getenv("HIBR_CATALOG_MAX_SOURCE_PAGE", "60"))))
SOURCE_PAGE_DELAY = max(0.0, min(5.0, float(os.getenv("HIBR_SOURCE_PAGE_DELAY", "0.4"))))
# Let the app serve its first readers before the first catalog-warming run;
# warming is background work and must not saturate the free CPU at boot.
CATALOG_START_DELAY_SECONDS = max(
    0.0, min(3600.0, float(os.getenv("HIBR_CATALOG_START_DELAY_SECONDS", "180"))))

# Finished public payloads (home/discover/latest/rankings) are cached in
# memory: fresh hits do zero DB/source work, stale hits refresh in the
# background. The stale window outlasts the 14-minute keepalive ping, which
# also schedules a refresh, so readers should almost never pay a rebuild.
RESPONSE_CACHE_TTL_SECONDS = max(
    10.0, min(300.0, float(os.getenv("HIBR_RESPONSE_CACHE_TTL_SECONDS", "75"))))
RESPONSE_CACHE_STALE_SECONDS = max(
    60.0, min(3600.0, float(os.getenv("HIBR_RESPONSE_CACHE_STALE_SECONDS", "1200"))))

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
