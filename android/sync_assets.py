"""Copy the web frontend into android/assets for bundling inside the APK/AAB.

Usage (from the project root):
    python android/sync_assets.py

The Android app loads the bundled files from https://appassets.androidplatform.net/
(served by HibrActivity from these assets), so every URL in index.html must stay
relative and the API base points to the hosted backend instead.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
ASSETS = ROOT / "android" / "assets"

API_BASE = "https://hibr.onrender.com"
COPY_FILES = [
    "app.js",
    "styles.css",
    "sw.js",
    "manifest.webmanifest",
    "privacy.html",
    "icon-192.png",
    "icon-512.png",
]


def build_index_html(source: str) -> str:
    html = source
    html = html.replace('href="/manifest.webmanifest"', 'href="manifest.webmanifest"')
    html = html.replace('href="/icon-192.png"', 'href="icon-192.png"')
    html = html.replace('href="/styles.css', 'href="styles.css')
    html = html.replace('href="/privacy.html"', 'href="privacy.html"')
    html = html.replace('src="/app.js', 'src="app.js')
    marker = '<script src="app.js'
    inject = (
        '<script>window.HIBR_API_BASE = "' + API_BASE + '"; window.HIBR_NO_SW = true;</script>\n  '
    )
    if "HIBR_API_BASE" not in html:
        if marker not in html:
            raise SystemExit("app.js script tag not found in index.html")
        html = html.replace(marker, inject + marker, 1)
    return html


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name in COPY_FILES:
        src = FRONTEND / name
        if not src.is_file():
            print(f"missing: {src}")
            return 1
        shutil.copyfile(src, ASSETS / name)
    index_src = (FRONTEND / "index.html").read_text(encoding="utf-8")
    (ASSETS / "index.html").write_text(build_index_html(index_src), encoding="utf-8", newline="\n")
    print(f"synced {len(COPY_FILES) + 1} files -> {ASSETS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
