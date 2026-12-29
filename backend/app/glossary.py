"""Translation glossary: keep names and special terms consistent in Arabic.

Machine translation (Google/MyMemory/Argos) mangles series-specific names and
terms. A glossary entry says "when the English source contains X, the Arabic
output should use Y". We first translate normally, then replace the translator's
own rendering of X (learned automatically for each entry) with the preferred Y.
"""
from __future__ import annotations

import re
from typing import Callable, Iterable

# Built-in glossary covering the most common One Piece terms (the starter
# library) plus a few widely used manga terms. Per-manga custom entries with the
# same source override these.
BUILTIN_GLOSSARY: list[tuple[str, str]] = [
    ("Monkey D. Luffy", "مونكي دي لوفي"),
    ("Luffy", "لوفي"),
    ("Roronoa Zoro", "رورونوا زورو"),
    ("Zoro", "زورو"),
    ("Nami", "نامي"),
    ("Usopp", "أوسوب"),
    ("Sanji", "سانجي"),
    ("Chopper", "تشوبر"),
    ("Nico Robin", "نيكو روبن"),
    ("Robin", "روبن"),
    ("Franky", "فرانكي"),
    ("Brook", "بروك"),
    ("Jinbe", "جينبي"),
    ("Straw Hat Pirates", "قراصنة قبعة القش"),
    ("Straw Hat", "قبعة القش"),
    ("Pirate King", "ملك القراصنة"),
    ("King of the Pirates", "ملك القراصنة"),
    ("Devil Fruit", "فاكهة الشيطان"),
    ("Gum-Gum Fruit", "فاكهة المطاط"),
    ("Gum Gum Fruit", "فاكهة المطاط"),
    ("Haki", "الهاكي"),
    ("Nakama", "الرفاق"),
    ("Marines", "البحرية"),
    ("Marine", "البحرية"),
    ("World Government", "الحكومة العالمية"),
    ("Seven Warlords of the Sea", "شيشيبوكاي"),
    ("Warlord", "شيشيبوكاي"),
    ("Poneglyph", "بونغليف"),
    ("Den Den Mushi", "ديدين موشي"),
    ("One Piece", "ون بيس"),
    ("Grand Line", "الغراند لاين"),
    ("New World", "العالم الجديد"),
    ("Sea King", "ملوك البحر"),
    ("Celestial Dragon", "التنانين السماوية"),
    ("Manga", "مانغا"),
    ("Chapter", "فصل"),
]

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def builtin_entries() -> list[dict]:
    return [
        {"source": src, "target": tgt, "default_translation": None, "origin": "builtin"}
        for src, tgt in BUILTIN_GLOSSARY
    ]


def merge_entries(builtin: Iterable[dict], custom: Iterable[dict]) -> list[dict]:
    """Merge by lowercase source; custom entries override built-ins."""
    merged: dict[str, dict] = {}
    for e in builtin:
        merged[e["source"].strip().lower()] = {**e, "origin": "builtin", "overrides_builtin": False}
    for e in custom:
        key = e["source"].strip().lower()
        if not key:
            continue
        overrides = key in merged and merged[key].get("origin") == "builtin"
        merged[key] = {**e, "origin": "custom", "overrides_builtin": overrides}
    out = list(merged.values())
    out.sort(key=lambda e: (-len(e["source"]), e["source"].lower()))
    return out


def _source_present(source: str, text: str) -> bool:
    if _LATIN_RE.search(source) and not _ARABIC_RE.search(source):
        pattern = rf"(?<![A-Za-z]){re.escape(source)}(?![A-Za-z])"
        return re.search(pattern, text, flags=re.IGNORECASE) is not None
    return source.strip().lower() in text.lower()


def _strip_article(word: str) -> str:
    w = (word or "").strip()
    if len(w) > 4 and w.startswith("ال"):
        return w[2:]
    return ""


def _with_article(word: str) -> str:
    w = (word or "").strip()
    if not w or w.startswith("ال") or not _ARABIC_RE.search(w):
        return ""
    return "ال" + w


def applicable_entries(source_text: str, entries: Iterable[dict]) -> list[dict]:
    return [e for e in entries if e.get("source") and e.get("target") and _source_present(str(e["source"]), source_text)]


def signature(entries: Iterable[dict]) -> str:
    """Stable short string describing the entries that affect a text (for cache keys)."""
    parts = []
    for e in entries:
        default = str(e.get("default_translation") or "")
        parts.append(
            "|".join(
                [
                    str(e.get("source") or "").strip().lower(),
                    str(e.get("target") or "").strip(),
                    default.strip(),
                ]
            )
        )
    parts.sort()
    return "\n".join(parts)


def apply_glossary(
    source_text: str,
    translated_text: str,
    entries: Iterable[dict],
    default_lookup: Callable[[dict], str] | None = None,
) -> str:
    """Replace the MT rendering of each glossary term present in the source with its target."""
    result = str(translated_text or "")
    if not result:
        return result
    ordered = sorted(entries, key=lambda e: len(str(e.get("source") or "")), reverse=True)
    for entry in ordered:
        source = str(entry.get("source") or "").strip()
        target = str(entry.get("target") or "").strip()
        if not source or not target or target in result:
            continue
        if not _source_present(source, source_text):
            continue
        default = str(entry.get("default_translation") or "").strip()
        if not default and default_lookup is not None:
            try:
                default = str(default_lookup(entry) or "").strip()
            except Exception:  # noqa: BLE001
                default = ""
        candidates: list[str] = []
        for variant in (default, _strip_article(default), _with_article(default), source):
            v = variant.strip()
            if len(v) < 3 or v == target or not v:
                continue
            if v in target or v in candidates:
                continue
            candidates.append(v)
        for v in sorted(candidates, key=len, reverse=True):
            if v not in result:
                continue
            if _LATIN_RE.search(v) and not _ARABIC_RE.search(v):
                result = re.sub(
                    rf"(?<![A-Za-z]){re.escape(v)}(?![A-Za-z])",
                    target,
                    result,
                    flags=re.IGNORECASE,
                )
            else:
                result = result.replace(v, target)
    return result
