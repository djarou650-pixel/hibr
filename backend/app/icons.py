"""Generated PWA icons (pure stdlib PNG, no PIL).

The binary ``frontend/icon-192.png`` / ``icon-512.png`` may be absent from
a deployment (e.g. not committed); rather than 404 the manifest icons,
the backend draws the brand mark itself: a red rounded square with a
cream ink drop, matching ``/favicon.svg``. Results are cached in memory.
When the real files exist they are served instead (see main.pwa_icon).
"""
from __future__ import annotations

import struct
import zlib
from functools import lru_cache

_RED = (0xC4, 0x45, 0x2D)      # brand red, as in the favicon / info pages
_CREAM = (0xFF, 0xF7, 0xEC)    # ink drop
_DARK = (0x1B, 0x19, 0x16)     # small detail dot inside the drop


def _inside_rounded_square(x: float, y: float) -> bool:
    """Unit-square coords; full-bleed square, corner radius 0.22."""
    radius = 0.22
    cx = min(max(x, radius), 1.0 - radius)
    cy = min(max(y, radius), 1.0 - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius


def _inside_drop(x: float, y: float) -> bool:
    """Cream ink drop centred in the maskable safe zone."""
    cx, cy, r = 0.5, 0.615, 0.185
    if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
        return True
    tip_y = 0.235
    if tip_y <= y <= cy:
        # Pointed top widening to the circle's width at its centre.
        half = r * ((y - tip_y) / (cy - tip_y)) ** 0.65
        return abs(x - cx) <= half
    return False


def _inside_dot(x: float, y: float) -> bool:
    return (x - 0.5) ** 2 + (y - 0.645) ** 2 <= 0.055 ** 2


def _pixel(x: float, y: float) -> tuple[int, int, int, int]:
    if not _inside_rounded_square(x, y):
        return (0, 0, 0, 0)
    if _inside_dot(x, y):
        return (*_DARK, 255)
    if _inside_drop(x, y):
        return (*_CREAM, 255)
    return (*_RED, 255)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


@lru_cache(maxsize=4)
def generated_icon_png(size: int) -> bytes:
    """RGBA PNG bytes of the brand icon at ``size`` x ``size`` (cached).

    2x2 supersampling per pixel for smooth rounded corners / drop edges.
    """
    if size <= 0:
        raise ValueError("icon size must be positive")
    offsets = (0.25, 0.75)
    rows: list[bytes] = []
    half = (size + 1) // 2  # the mark is symmetric about the vertical axis
    for py in range(size):
        pixels: list[bytes] = []
        for px in range(half):
            acc = [0, 0, 0, 0]
            for oy in offsets:
                y = (py + oy) / size
                for ox in offsets:
                    x = (px + ox) / size
                    sample = _pixel(x, y)
                    for i in range(4):
                        acc[i] += sample[i]
            pixels.append(bytes(v // 4 for v in acc))
        mirrored = pixels[:size // 2][::-1]
        rows.append(b"\x00" + b"".join(pixels + mirrored))  # filter: None
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"IDAT", zlib.compress(b"".join(rows), level=9))
            + _chunk(b"IEND", b""))
