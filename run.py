"""Hibr launcher: starts the local server and opens the app in the browser.

Usage:
    .venv\\Scripts\\python.exe run.py [--no-browser] [--port 8000]
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
BACKEND_DIR = BASE_DIR / "backend"


def _health_ok(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("ok")) and data.get("app") == "hibr"
    except Exception:  # noqa: BLE001
        return False


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.6):
            return True
    except OSError:
        return False


def _open_when_ready(port: int, url: str) -> None:
    # If another app occupies the port, uvicorn will exit; only open the page
    # once Hibr itself answers the health check.
    for _ in range(120):
        if _health_ok(port):
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001
                pass
            return
        time.sleep(0.5)


def main() -> int:
    # Keep Arabic log messages intact when stdout/stderr are redirected to files.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser(description="Hibr — local Arabic manga reader")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    if _health_ok(args.port):
        print(f"Hibr is already running at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0
    if _port_open(args.port):
        print(f"Port {args.port} is already in use by another application. Try --port 8010.", file=sys.stderr)
        return 1

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    import uvicorn

    print("=" * 60)
    print("  Hibr — حِبْر")
    print(f"  Address: {url}")
    print("  Keep this window open while using the app. Ctrl+C to stop.")
    print("=" * 60)

    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(args.port, url), daemon=True).start()

    try:
        uvicorn.run("app.main:app", host=args.host, port=args.port, app_dir=str(BACKEND_DIR))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
