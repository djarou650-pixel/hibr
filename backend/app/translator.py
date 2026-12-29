"""OCR + machine translation + Arabic typesetting for manga pages."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

import cv2
import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import find_arabic_font

logger = logging.getLogger("hibr.translator")

# One OCR engine per thread: translation workers process pages in parallel and
# the ONNX runtime session is not guaranteed to be thread-safe.
_ocr_local = threading.local()
_ocr_lock = threading.Lock()
_arabic_ok = False
try:  # Arabic shaping helpers
    import arabic_reshaper
    from bidi.algorithm import get_display

    _arabic_ok = True
except Exception:  # pragma: no cover
    arabic_reshaper = None  # type: ignore
    get_display = None  # type: ignore

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# Bumped whenever the analysis layout gains fields the renderer relies on.
LAYOUT_VERSION = 3

_ARABIC_CLASS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"
_ARABIC_RE = re.compile(f"[{_ARABIC_CLASS}]")
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

# Scanlation credits / translator notes are not manga dialogue. Translating them
# produces nonsense (and ugly panels), so they are left exactly as in the source.
_CREDIT_RE = re.compile(
    r"(?is)("
    r"lyra\s*scans|lyrasoans|powermanga|discord\.(?:gg|com/invite)|patreon\.com|"
    r"ko-fi\.com|paypal\.me|buymeacoffee|"
    r"raw\s*provider|typesetters?|proofreaders?|redrawers?|scanlat(?:ion|or)|"
    r"recruit(?:ing|ment)?|all\s+positions\s+are\s+paid|join\s+(?:our|the)\s+discord|"
    r"support\s+us\s+(?:by|on|at)|read(?:ing)?\s+(?:at|on)\s+[a-z0-9.-]+\.(?:com|net|org)|"
    r"(?:^|\b)tl\s*[/#:]|t/n\s*:|translator'?s\s+note|credits?\b"
    r")"
)
_CREDIT_ROLE_RE = re.compile(
    r"(?is)^\s*(?:raw\s*provider|translator|typesetters?|redraws?|cleaner|proofreaders?|"
    r"(?:quality\s*)?(?:qc|checker)|editor|credits?|qq|tl|pr|cl|ts|oc|rd|ed|rp|raw|sfx)\s*[:：]"
)
# Very short single-token OCR fragments are almost always scraps cut out of a
# larger sentence by the text detector ("OTHE", "CLIT", "NIG", "MO"...). Only
# translate a short token when it is a known standalone word, name or shout.
_SHORT_DIALOGUE = {
    "I", "A", "AH", "OH", "HI", "HO", "HA", "HEH", "EH", "ME", "MY", "WE", "US",
    "NO", "SO", "GO", "DO", "TO", "OK", "OKAY", "HEY", "HUH", "HMM", "HM", "MM", "MMM",
    "WHO", "WHY", "HOW", "WHAT", "WHEN", "THEN", "THEY", "THEM", "THIS", "THAT",
    "HERE", "HAVE", "WILL", "WELL", "GOOD", "FINE", "SURE", "TRUE", "STOP", "WAIT",
    "HELP", "RUN", "NOW", "YES", "YEP", "YUP", "NOPE", "YEAH", "WOW", "YAY", "OOH",
    "AAH", "AHH", "OOF", "UGH", "ARGH", "OUCH", "GASP", "SIGH", "DAMN", "HELL", "GOD",
    "SIR", "MAN", "MEN", "BOY", "GUY", "MOM", "DAD", "SON", "KID", "OLD", "BIG", "BAD",
    "MAD", "SAD", "DEAD", "DIE", "KILL", "FIRE", "HIDE", "LOOK", "COME", "GET", "GOT",
    "LET", "SAY", "SAID", "TOLD", "TALK", "TELL", "KNOW", "WANT", "NEED", "TAKE", "GIVE",
    "MAKE", "MADE", "FIND", "LOST", "LOSE", "WIN", "WON", "LIFE", "LOVE", "HATE", "FEAR",
    "HOPE", "ACE", "SABO", "NAMI", "ZORO", "LAW", "KID", "GARP", "ED", "AL", "ROY",
    "RIZA", "SCAR", "LUST", "ENVY", "NINA", "ALEX", "MAES", "LING", "SHOU", "SIG",
    "IM", "IVE", "ID", "ILL", "ITS", "SHES", "HES", "YOURE", "DONT", "CANT", "WONT",
    "ISNT", "ARENT", "DIDNT", "THATS", "WHATS", "LETS", "SHE", "HER", "HIS", "HIM",
    "OUR", "OUT", "OFF", "ALL", "AND", "BUT", "NOT", "FOR", "ARE", "WAS", "HAS", "HAD",
    "CAN", "MAY", "DAY", "WAY", "SEE", "NEW", "OWN", "PUT", "SUN", "FUN", "GUN", "CUT",
    "HIT", "BIT", "FIT", "SIT", "LIE", "PAY", "TRY", "CRY", "FLY", "DRY", "SKY", "SHY",
    "JOY", "TOY", "END", "FAR", "CAR", "WAR", "BAR", "EAR", "EYE", "ARM", "LEG", "JAW",
    "LIP", "AIR", "ICE", "AGE", "USE", "ASK", "LOW", "TOP", "TIP", "SUM", "TWO", "ONE",
    "SIX", "TEN", "FEW", "ANY", "EVER",
    "IS", "IT", "IN", "ON", "AT", "AS", "AN", "OR", "IF", "OF", "UP", "BY", "HE", "BE",
    "AM", "OW", "OY", "AY", "UH", "UM", "SH", "WERE", "DOES", "DID", "DONE", "GONE",
    "WENT", "CAME", "SAW", "MUST", "KEEP", "HELD", "HOLD", "MIND", "SOUL", "BODY", "HEAD",
    "HAND", "FOOT", "FACE", "EYES", "HAIR", "SKIN", "BONE", "TIME", "YEAR", "WEEK", "HOUR",
    "SOON", "LATE", "HOME", "ROOM", "DOOR", "WALL", "ROOF", "GATE", "PATH", "ROAD", "CITY",
    "TOWN", "LAND", "SEA", "SKY", "STAR", "MOON", "TREE", "LEAF", "WIND", "IRON",
    "HAHA", "HAAH", "HAH", "HEHE", "YA", "YO", "BRO", "RAIN", "BEEN", "BOOM", "BANG", "POP",
    "POW", "BAM", "WHAM", "SLAM", "ZAP", "RING", "DING", "BEEP", "HONK", "BARK", "MEOW",
    "ROAR", "HISS", "WEEP", "WAIL", "YELL", "PRAY", "CURE", "HEAL", "HURT", "PAIN", "SICK",
    "WEAK", "FAST", "SLOW", "HARD", "SOFT", "COLD", "HOT", "DARK", "PALE", "RED", "BLUE",
    "GOLD", "PINK", "GRAY", "GREY", "TALL", "THIN", "RICH", "POOR", "KIND", "MEAN", "EVIL",
    "HOLY", "CUTE", "UGLY", "CALM", "WILD", "LOUD", "SAFE", "ONCE", "ONLY", "JUST", "EVEN",
    "ALSO", "VERY", "MUCH", "MANY", "MORE", "MOST", "LESS", "SOME", "SUCH", "SAME", "ELSE",
    "EACH", "BOTH", "FROM", "INTO", "OVER", "UPON", "WITH", "THAN",
}


def _is_short_junk(text: str) -> bool:
    t = _clean_text(text)
    if not t or len(t.split()) != 1:
        return False
    if not re.fullmatch(r"[A-Za-z][A-Za-z'’\-]*[!?.…\"']*", t):
        return False
    letters = re.sub(r"[^A-Za-z]", "", t)
    if not letters or len(letters) > 4:
        return False
    return letters.upper() not in _SHORT_DIALOGUE
_CREDIT_TOKEN_RE = re.compile(r"(?is)^\s*(?:rp|tl|pr|cl|ts|qc|oc|rd|ed|raw)\b")


def _has_arabic(text: str) -> bool:
    return bool(_ARABIC_RE.search(str(text or "")))


def _typeset_text(text: str) -> str:
    """Clean a translation for drawing: drop OCR-glued Latin scraps at the edges.

    Line-merging OCR sometimes attaches a Latin header/credit to the start or
    end of an Arabic sentence (e.g. ``JINBE'S...VOL12:"الآثار...``). Edge Latin
    fragments are removed while Latin names inside the Arabic sentence (VRMMO,
    EK...) and surrounding quotes stay intact.
    """
    t = _clean_text(text)
    if not _has_arabic(t):
        return t
    matches = list(_ARABIC_RE.finditer(t))
    first, last = matches[0].start(), matches[-1].end()
    prefix, core, suffix = t[:first], t[first:last], t[last:]
    # Keep only opening quotes/brackets attached to the Arabic start. OCR often
    # glues stray Latin header fragments (including apostrophes) before it.
    tail = re.search(r"[\"“«(\[{]*$", prefix)
    clean_prefix = tail.group(0) if tail else ""
    clean_suffix = "".join(
        ch for ch in suffix if not (ch.isascii() and (ch.isalpha() or ch.isdigit()))
    )
    return _clean_text(clean_prefix + core + clean_suffix)


def _is_credit_block(block: dict) -> bool:
    src = _clean_text(block.get("text") or "")
    tr = _clean_text(block.get("translated") or "")
    if not src:
        return False
    if _CREDIT_RE.search(src) or _CREDIT_ROLE_RE.search(src) or _CREDIT_TOKEN_RE.search(src):
        return True
    # A merged OCR block may put the credit marker in the translation only when
    # the source was too noisy to read; only trust explicit brand/role markers.
    if _CREDIT_ROLE_RE.search(tr):
        return True
    return False


# ---------------------------------------------------------------------------
# Translation providers
# ---------------------------------------------------------------------------

def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _google_batch(texts: list[str], source_lang: str, target_lang: str = "ar") -> list[str]:
    """Unofficial Google translate endpoint (supports multiple q= values)."""
    sl = source_lang if source_lang and source_lang not in ("auto", "und") else "auto"
    results: list[str] = []
    chunks: list[list[str]] = []
    cur: list[str] = []
    size = 0
    for t in texts:
        enc = len(urllib.parse.quote_plus(t)) + 6
        if cur and (size + enc > 1500 or len(cur) >= 20):
            chunks.append(cur)
            cur, size = [], 0
        cur.append(t)
        size += enc
    if cur:
        chunks.append(cur)

    for chunk in chunks:
        params = [("client", "dict-chrome-ex"), ("sl", sl), ("tl", target_lang)]
        params += [("q", t) for t in chunk]
        url = "https://clients5.google.com/translate_a/t?" + urllib.parse.urlencode(params)
        last_err: Exception | None = None
        data = None
        for attempt in range(3):
            try:
                resp = httpx.get(url, headers={"User-Agent": UA}, timeout=20)
                if resp.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(0.8 * (attempt + 1))
        if data is None:
            raise RuntimeError(f"google translate failed: {last_err}")

        out: list[str] = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, str):
                    out.append(item)
                elif isinstance(item, list) and item and isinstance(item[0], str):
                    out.append(item[0])
                elif isinstance(item, dict) and "trans" in item:
                    out.append(str(item["trans"]))
        elif isinstance(data, str):
            out.append(data)
        if len(out) != len(chunk):
            raise RuntimeError(f"google translate unexpected shape ({len(out)} != {len(chunk)})")
        results.extend(out)
    return results


def _mymemory_one(text: str, source_lang: str, target_lang: str = "ar") -> str:
    sl = source_lang if source_lang and source_lang not in ("auto", "und") else "en"
    # MyMemory rejects queries longer than ~500 chars; split on sentence boundaries.
    parts = [p for p in re.split(r"(?<=[.!?؟])\s+", text) if p.strip()]
    if len(text) <= 450:
        parts = [text]
    out = []
    for part in parts:
        for sub in ([part] if len(part) <= 450 else [part[i:i + 450] for i in range(0, len(part), 450)]):
            url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(
                {"q": sub, "langpair": f"{sl}|{target_lang}"}
            )
            last_err: Exception | None = None
            translated = None
            for attempt in range(2):
                try:
                    resp = httpx.get(url, headers={"User-Agent": UA}, timeout=20)
                    resp.raise_for_status()
                    j = resp.json()
                    translated = (j.get("responseData") or {}).get("translatedText")
                    break
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    time.sleep(0.8 * (attempt + 1))
            if translated is None:
                raise RuntimeError(f"mymemory failed: {last_err}")
            if "MYMEMORY WARNING" in str(translated).upper():
                raise RuntimeError("mymemory quota exceeded")
            out.append(str(translated))
    return " ".join(out)


_argos_ready: bool | None = None


def _argos_batch(texts: list[str], source_lang: str, target_lang: str = "ar") -> list[str]:
    """Offline fallback using argostranslate (en->ar package pre-installed)."""
    src = source_lang if source_lang and source_lang not in ("auto", "und") else "en"
    import argostranslate.translate as argos  # local import: slow

    return [argos.translate(t, src, target_lang) for t in texts]


def _llm_batch(
    texts: list[str],
    source_lang: str,
    target_lang: str = "ar",
    *,
    config: dict | None = None,
    glossary_entries: list[dict] | None = None,
) -> list[str]:
    """Translate a page's lines together with an OpenAI-compatible chat endpoint.

    Works with Ollama (`http://localhost:11434/v1`), OpenAI, Gemini's
    OpenAI-compatible endpoint, OpenRouter, LM Studio, etc. The model receives
    the whole page (plus the glossary) so dialogue stays coherent and names
    follow the glossary.
    """
    cfg = config or {}
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    if not base_url or not model:
        raise RuntimeError("لم يُضبط مزوّد الذكاء الاصطناعي (العنوان والنموذج مطلوبان).")

    glossary_lines = []
    for entry in glossary_entries or []:
        source = str(entry.get("source") or "").strip()
        target = str(entry.get("target") or "").strip()
        if source and target:
            glossary_lines.append(f"- {source} => {target}")
    gl = "\n".join(glossary_lines) if glossary_lines else "(none)"
    numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    system = (
        "You are a professional manga translator. Translate every numbered line "
        f"from {source_lang} into natural, concise Modern Standard Arabic suitable "
        "for speech bubbles. Keep character names and special terms exactly as "
        "specified in the glossary. Each line may belong to a different speech "
        "bubble on the same page; translate each one independently but keep the "
        "page's flow and pronouns consistent. Reply with ONLY a JSON array of "
        f"exactly {len(texts)} Arabic strings in the same order — no numbering, "
        "no commentary, no markdown fences."
    )
    user = f"Glossary:\n{gl}\n\nLines:\n{numbered}"
    headers = {"Content-Type": "application/json", "User-Agent": UA}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.2,
        "stream": False,
    }
    url = base_url + "/chat/completions"
    last_err: Exception | None = None
    content = ""
    for attempt in range(2):
        try:
            resp = httpx.post(url, headers=headers, json=payload, timeout=120)
            if resp.status_code >= 400:
                raise RuntimeError(f"LLM HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            content = str(
                (((data.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
            ).strip()
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    else:
        raise RuntimeError(f"LLM translation failed: {last_err}")

    # Tolerate markdown fences or a leading sentence before the JSON array.
    fence = re.search(r"```(?:json)?\s*(.*?)```", content, flags=re.DOTALL)
    if fence:
        content = fence.group(1).strip()
    parsed = None
    try:
        parsed = json.loads(content)
    except Exception:  # noqa: BLE001
        start, end = content.find("["), content.rfind("]")
        if start != -1 and end > start:
            try:
                parsed = json.loads(content[start : end + 1])
            except Exception:  # noqa: BLE001
                parsed = None
    if isinstance(parsed, dict):
        parsed = parsed.get("translations") or parsed.get("lines")
    if not isinstance(parsed, list) or len(parsed) != len(texts):
        raise RuntimeError("رد نموذج الترجمة لم يكن قائمة JSON متوقعة.")
    out = []
    for item in parsed:
        if isinstance(item, dict):
            item = item.get("translation") or item.get("text") or ""
        out.append(_clean_text(str(item)))
    return out


def translate_texts(
    texts: list[str],
    source_lang: str = "en",
    provider: str = "google",
    *,
    llm_config: dict | None = None,
    glossary_entries: list[dict] | None = None,
) -> list[str]:
    """Translate a list of texts; raises only if every provider fails."""
    cleaned = [_clean_text(t) for t in texts]
    results = [""] * len(cleaned)
    idx = [i for i, t in enumerate(cleaned) if t]
    if not idx:
        return results

    if provider == "llm":
        order = ["llm", "google", "mymemory", "argos"]
    elif provider == "local":
        order = ["argos", "google", "mymemory"]
    elif provider == "mymemory":
        order = ["mymemory", "google", "argos"]
    else:
        order = ["google", "mymemory", "argos"]

    first_error: Exception | None = None
    for name in order:
        try:
            todo = [i for i in idx if not results[i]]
            if not todo:
                break
            todo_texts = [cleaned[i] for i in todo]
            if name == "llm":
                out = _llm_batch(
                    todo_texts,
                    source_lang,
                    config=llm_config,
                    glossary_entries=glossary_entries,
                )
            elif name == "google":
                out = _google_batch(todo_texts, source_lang)
            elif name == "mymemory":
                out = [_mymemory_one(t, source_lang) for t in todo_texts]
            else:
                out = _argos_batch(todo_texts, source_lang)
            for i, o in zip(todo, out):
                results[i] = _clean_text(str(o))
            if name != order[0]:
                logger.info("translation fell back to %s", name)
        except Exception as exc:  # noqa: BLE001
            if first_error is None:
                first_error = exc
            logger.warning("translation provider %s failed: %s", name, exc)
            continue

    for i in idx:
        if not results[i]:
            results[i] = cleaned[i]  # last resort: keep original
    if first_error is not None and all(results[i] == cleaned[i] for i in idx):
        raise first_error
    return results


# ---------------------------------------------------------------------------
# OCR + grouping
# ---------------------------------------------------------------------------

def get_ocr():
    engine = getattr(_ocr_local, "engine", None)
    if engine is None:
        with _ocr_lock:
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR()
        _ocr_local.engine = engine
    return engine


def ocr_image(path: str | Path) -> list[tuple]:
    ocr = get_ocr()
    # Slightly more sensitive than defaults: manga lettering is small and stylised.
    res, _ = ocr(str(path), box_thresh=0.3, unclip_ratio=1.8, text_score=0.3)
    return list(res or [])


def _iou(a: list[float], b: list[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(1e-6, ua)


def extract_items(ocr_result: list[tuple], min_score: float = 0.35) -> list[dict]:
    items: list[dict] = []
    for entry in ocr_result or []:
        try:
            box, text, score = entry[0], entry[1], float(entry[2])
        except Exception:  # noqa: BLE001
            continue
        text = _clean_text(text)
        if not text or score < min_score:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if (x1 - x0) < 8 or (y1 - y0) < 8:
            continue
        letters = sum(ch.isalpha() for ch in text)
        if letters < 2:
            continue
        items.append({"rect": [x0, y0, x1, y1], "text": text, "score": score})

    # Remove duplicate detections of the same region.
    items.sort(key=lambda it: -it["score"])
    kept: list[dict] = []
    for it in items:
        dup = False
        for k in kept:
            if _iou(it["rect"], k["rect"]) > 0.7:
                dup = True
                break
        if not dup:
            kept.append(it)
    kept.sort(key=lambda it: (it["rect"][1], it["rect"][0]))
    return kept


def _mergeable(a: dict, b: dict) -> bool:
    ax0, ay0, ax1, ay1 = a["rect"]
    bx0, by0, bx1, by1 = b["rect"]
    aw, ah = ax1 - ax0, ay1 - ay0
    bw, bh = bx1 - bx0, by1 - by0
    min_h = max(1.0, min(ah, bh))
    max_h = max(1.0, max(ah, bh))
    hov = min(ax1, bx1) - max(ax0, bx0)
    vov = min(ay1, by1) - max(ay0, by0)

    # Same line fragments: strong vertical overlap and a very small horizontal gap.
    # Kept strict so neighbouring speech bubbles are not glued together.
    if vov >= 0.6 * min_h and max_h / min_h <= 1.6:
        gap_x = max(0.0, max(ax0, bx0) - min(ax1, bx1))
        if gap_x <= 0.18 * min_h:
            return True

    # Consecutive wrapped lines inside the same bubble.
    min_w = max(1.0, min(aw, bw))
    if hov >= 0.35 * min_w and max_h / min_h <= 2.2:
        gap_y = max(0.0, max(ay0, by0) - min(ay1, by1))
        if -0.25 * min_h <= gap_y <= 0.85 * min_h:
            return True
    return False


_SFX_RE = re.compile(r"[^A-Za-z]")


def _is_sfx(text: str) -> bool:
    """Rough onomatopoeia detector: 'AAAAAGGHHH!!!' should stay untouched."""
    letters = _SFX_RE.sub("", text).upper()
    if len(letters) < 5:
        return False
    if len(set(letters)) <= 3:
        return True
    # Long all-caps with almost no vowels is usually a scream / effect.
    vowels = sum(ch in "AEIOUY" for ch in letters)
    return len(letters) >= 10 and vowels <= 1 and len(set(letters)) <= 6


def group_items(items: list[dict]) -> list[dict]:
    n = len(items)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(n):
        for j in range(i + 1, n):
            if _mergeable(items[i], items[j]):
                union(i, j)

    groups: dict[int, list[dict]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(items[i])

    blocks: list[dict] = []
    for group in groups.values():
        group.sort(key=lambda it: (it["rect"][1], it["rect"][0]))
        heights = [it["rect"][3] - it["rect"][1] for it in group]
        med_h = float(np.median(heights)) if heights else 16.0

        lines: list[list[dict]] = []
        for it in group:
            cy = (it["rect"][1] + it["rect"][3]) / 2
            placed = False
            for line in lines:
                ly = float(np.mean([(x["rect"][1] + x["rect"][3]) / 2 for x in line]))
                if abs(cy - ly) <= 0.55 * med_h:
                    line.append(it)
                    placed = True
                    break
            if not placed:
                lines.append([it])
        lines.sort(key=lambda ln: float(np.mean([(x["rect"][1] + x["rect"][3]) / 2 for x in ln])))

        out = ""
        for line in lines:
            line.sort(key=lambda it: it["rect"][0])
            line_text = " ".join(it["text"] for it in line)
            if not out:
                out = line_text
            elif out.endswith("-") and not out.endswith("--"):
                out = out[:-1] + line_text
            else:
                out = out + " " + line_text
        out = _clean_text(out)

        letters = sum(ch.isalpha() for ch in out)
        if letters < 2:
            continue
        x0 = min(it["rect"][0] for it in group)
        y0 = min(it["rect"][1] for it in group)
        x1 = max(it["rect"][2] for it in group)
        y1 = max(it["rect"][3] for it in group)
        line_rects = []
        for line in lines:
            line_rects.append([
                min(it["rect"][0] for it in line),
                min(it["rect"][1] for it in line),
                max(it["rect"][2] for it in line),
                max(it["rect"][3] for it in line),
            ])
        blocks.append({
            "rect": [x0, y0, x1, y1],
            "text": out,
            "median_h": med_h,
            "lines": len(lines),
            "line_rects": line_rects,
            "sfx": _is_sfx(out),
        })

    blocks.sort(key=lambda b: (b["rect"][1], b["rect"][0]))
    return blocks


# ---------------------------------------------------------------------------
# Arabic typesetting
# ---------------------------------------------------------------------------

def _shape(text: str) -> str:
    if _arabic_ok:
        return get_display(arabic_reshaper.reshape(text))
    return text


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> float:
    """Accurate rendered width for shaped (RTL) text. Pillow's textlength
    under-measures some Arabic ligatures, which caused clipped lines."""
    shaped = _shape(text)
    try:
        box = draw.textbbox((0, 0), shaped, font=font)
        return float(box[2] - box[0])
    except Exception:  # noqa: BLE001
        return float(draw.textlength(shaped, font=font))


def _wrap_words(words: list[str], font: ImageFont.FreeTypeFont, max_w: float, draw: ImageDraw.ImageDraw) -> list[str]:
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        trial = " ".join(cur + [w])
        if cur and _text_width(draw, trial, font) > max_w:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines


def _fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box_w: float,
    box_h: float,
    font_path: str,
    max_size: int,
    min_size: int = 8,
) -> tuple[ImageFont.FreeTypeFont, list[str], float, float]:
    words = text.split()
    floor = max(6, int(min_size))
    start = max(int(max_size), floor)
    best = None
    for size in range(start, floor - 1, -1):
        try:
            font = ImageFont.truetype(font_path, size)
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()
        lines = _wrap_words(words, font, box_w, draw)
        line_h = size * 1.32
        total_h = line_h * len(lines)
        widest = max(_text_width(draw, ln, font) for ln in lines) if lines else 0
        best = (font, lines, line_h, total_h)
        if total_h <= box_h and widest <= box_w:
            break
    if best is None:
        try:
            font = ImageFont.truetype(font_path, floor) if font_path else ImageFont.load_default()
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()
        lines = _wrap_words(words, font, box_w, draw)
        line_h = float(getattr(font, "size", floor)) * 1.32
        best = (font, lines, line_h, line_h * len(lines))
    return best


def _localized_text_box(
    container: dict, rect: tuple[int, int, int, int], med_h: float
) -> list[int] | None:
    """Restrict a container's text area to the neighbourhood of one block.

    One connected background region can span stacked caption boxes or a white
    panel with artwork below; the full container then reaches far beyond the
    block's own lettering and text centred in it crosses borders or artwork.
    Expanding only around the block keeps its Arabic inside its own box while
    still using nearby clean surface.
    """
    surface = container.get("surface")
    origin = container.get("erase_origin")
    if surface is None or origin is None:
        return None
    sh, sw = surface.shape[:2]
    ox, oy = int(origin[0]), int(origin[1])
    x0, y0, x1, y1 = rect
    lx0, ly0 = max(0, x0 - ox), max(0, y0 - oy)
    lx1, ly1 = min(sw, x1 - ox), min(sh, y1 - oy)
    if lx1 - lx0 < 4 or ly1 - ly0 < 4:
        return None
    bw, bh = lx1 - lx0, ly1 - ly0
    pad_x = max(med_h * 1.5, bw * 0.30)
    pad_y = max(med_h * 1.5, bh * 0.35)
    bx0 = max(0, int(np.floor(lx0 - pad_x)))
    by0 = max(0, int(np.floor(ly0 - pad_y)))
    bx1 = min(sw, int(np.ceil(lx1 + pad_x)))
    by1 = min(sh, int(np.ceil(ly1 + pad_y)))
    integral = cv2.integral(surface.astype(np.uint8))

    def coverage(xa: int, ya: int, xb: int, yb: int) -> float:
        if xb <= xa or yb <= ya:
            return 0.0
        total = integral[yb, xb] - integral[ya, xb] - integral[yb, xa] + integral[ya, xa]
        return float(total) / float((xb - xa) * (yb - ya))

    cx, cy = (lx0 + lx1) / 2.0, (ly0 + ly1) / 2.0
    for _ in range(8):
        if coverage(bx0, by0, bx1, by1) >= 0.80:
            break
        half_w, half_h = (bx1 - bx0) * 0.45, (by1 - by0) * 0.45
        bx0, bx1 = max(0, int(round(cx - half_w))), min(sw, int(round(cx + half_w)))
        by0, by1 = max(0, int(round(cy - half_h))), min(sh, int(round(cy + half_h)))
    if coverage(bx0, by0, bx1, by1) < 0.80:
        return None
    if (bx1 - bx0) < 0.82 * bw or (by1 - by0) < 0.78 * bh:
        return None
    return [ox + bx0, oy + by0, ox + bx1, oy + by1]


def _fit_container_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: list[int] | list[float],
    surface: np.ndarray,
    origin: tuple[int, int],
    font_path: str,
    max_size: int,
    min_size: int,
) -> tuple[ImageFont.FreeTypeFont, list[str], float, float] | None:
    """Fit Arabic lines inside a bubble's actual (possibly oval/jagged) surface.

    The rectangle check alone can let wide lines cross the curved border of an
    oval bubble; every wrapped line's box is therefore verified against the
    cleaned container mask before accepting a font size.
    """
    floor = max(6, int(min_size))
    start = max(int(max_size), floor)
    x0, y0, x1, y1 = [float(v) for v in box]
    bw, bh = x1 - x0, y1 - y0
    inner_w, inner_h = max(8.0, bw - 6.0), max(8.0, bh - 6.0)
    words = text.split()
    sh, sw = surface.shape[:2]
    ox, oy = origin
    best = None
    for size in range(start, floor - 1, -1):
        try:
            font = ImageFont.truetype(font_path, size)
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()
        lines = _wrap_words(words, font, inner_w, draw)
        line_h = size * 1.32
        total_h = line_h * len(lines)
        widest = max((_text_width(draw, ln, font) for ln in lines), default=0.0)
        best = (font, lines, line_h, total_h)
        if total_h > inner_h + 1.0 or widest > inner_w + 1.0:
            continue
        cy = y0 + max(0.0, (bh - total_h) / 2.0)
        shape_ok = True
        for ln in lines:
            wpx = _text_width(draw, ln, font)
            left = x0 + (bw - wpx) / 2.0
            lx0 = int(np.floor(left)) - ox + 2
            lx1 = int(np.ceil(left + wpx)) - ox - 2
            ly0 = int(np.floor(cy)) - oy + 2
            ly1 = int(np.ceil(cy + line_h)) - oy - 2
            cx0, cx1 = max(0, lx0), min(sw, lx1)
            ry0, ry1 = max(0, ly0), min(sh, ly1)
            if cx1 <= cx0 or ry1 <= ry0:
                shape_ok = False
                break
            if float(surface[ry0:ry1, cx0:cx1].mean()) < 0.985:
                shape_ok = False
                break
            cy += line_h
        if shape_ok:
            return best
    return None


def _sample_ring(arr: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    h, w = arr.shape[:2]
    pad = 5
    offs = 4
    pts: list[np.ndarray] = []
    ys_top = max(0, y0 - pad - offs)
    ys_bot = min(h - 1, y1 + pad + offs)
    for x in range(max(0, x0 - pad), min(w, x1 + pad + 1), 2):
        pts.append(arr[ys_top, x])
        pts.append(arr[ys_bot, x])
    xs_l = max(0, x0 - pad - offs)
    xs_r = min(w - 1, x1 + pad + offs)
    for y in range(max(0, y0 - pad), min(h, y1 + pad + 1), 2):
        pts.append(arr[y, xs_l])
        pts.append(arr[y, xs_r])
    if not pts:
        return np.empty((0, 3), dtype=np.float32)
    return np.array(pts, dtype=np.float32)


def _ring_color(arr: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    pts = _sample_ring(arr, x0, y0, x1, y1)
    if not pts.size:
        return np.array([255, 255, 255], dtype=np.float32)
    return np.median(pts, axis=0)


def _box_for_block(img_width: int, img_height: int, block: dict) -> list[int] | None:
    x0, y0, x1, y1 = [float(v) for v in block["rect"]]
    med_h = float(block.get("median_h") or (y1 - y0))
    pad_x = max(4.0, med_h * 0.35)
    pad_y = max(3.0, med_h * 0.22)
    ex0 = int(max(0, round(x0 - pad_x)))
    ey0 = int(max(0, round(y0 - pad_y)))
    ex1 = int(min(img_width, round(x1 + pad_x)))
    ey1 = int(min(img_height, round(y1 + pad_y)))
    if ex1 - ex0 < 12 or ey1 - ey0 < 10:
        return None
    return [ex0, ey0, ex1, ey1]


def _fill_for_box(arr: np.ndarray, box: list[int]) -> tuple[list[int], bool]:
    ex0, ey0, ex1, ey1 = box
    bg = _ring_color(arr, ex0, ey0, ex1, ey1)
    # Speech bubbles are almost always white/light; if a good share of the ring is
    # bright, use the bright cluster so artwork behind the bubble doesn't tint it.
    dark = False
    ring_sample = _sample_ring(arr, ex0, ey0, ex1, ey1)
    if ring_sample.size:
        lums = ring_sample @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        bright = ring_sample[lums >= 195]
        if len(bright) >= 0.30 * len(lums) and len(bright) >= 8:
            bg = np.median(bright, axis=0)
        else:
            dark = float(np.median(lums)) < 140
    else:
        dark = (0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]) < 140
    return [int(v) for v in bg], bool(dark)


def _normalize_rect(block: dict, img_w: int, img_h: int) -> tuple[int, int, int, int] | None:
    rect = block.get("rect") or block.get("box")
    if not (isinstance(rect, (list, tuple)) and len(rect) == 4):
        return None
    try:
        vals = [float(v) for v in rect]
    except (TypeError, ValueError):
        return None
    x0, x1 = sorted((vals[0], vals[2]))
    y0, y1 = sorted((vals[1], vals[3]))
    x0 = max(0, min(img_w - 1, int(round(x0))))
    y0 = max(0, min(img_h - 1, int(round(y0))))
    x1 = max(x0 + 1, min(img_w, int(round(x1))))
    y1 = max(y0 + 1, min(img_h, int(round(y1))))
    return x0, y0, x1, y1


def _find_container(
    img: Image.Image, arr: np.ndarray, block: dict, rect: tuple[int, int, int, int], med_h: float
) -> dict | None:
    """Locate the uniform surface behind a text block (speech bubble, caption box, margin).

    The original lettering is erased by filling the enclosed non-background blobs
    inside that surface, so the bubble/box itself (border, artwork, shape) stays
    intact and the Arabic text is laid out over clean background.
    """
    W, H = img.size
    x0, y0, x1, y1 = rect
    bw, bh = x1 - x0, y1 - y0
    block_sample = np.clip(arr[y0:y1, x0:x1], 0, 255).astype(np.int16).reshape(-1, 3)
    if block_sample.shape[0] < 12:
        return None
    quant = block_sample // 16
    qidx = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
    counts = np.bincount(qidx, minlength=4096)
    top = int(counts.argmax())
    dominant_share = float(counts[top]) / float(block_sample.shape[0])
    if dominant_share < 0.24:
        return None  # busy artwork behind the text: no clean surface to reuse
    bg = np.median(block_sample[qidx == top], axis=0).astype(np.float32)

    mx = int(max(med_h * 4.0, bw * 1.1))
    my = int(max(med_h * 5.0, bh * 2.0))
    rx0, ry0 = max(0, x0 - mx), max(0, y0 - my)
    rx1, ry1 = min(W, x1 + mx), min(H, y1 + my)
    roi = np.clip(arr[ry0:ry1, rx0:rx1], 0, 255).astype(np.int16)
    diff = np.abs(roi - bg[None, None, :].astype(np.int16)).max(axis=2)
    bg_mask = (diff <= 30).astype(np.uint8)
    h_roi, w_roi = bg_mask.shape
    n, labels, stats, _ = cv2.connectedComponentsWithStats(bg_mask, connectivity=4)
    if n <= 1:
        return None

    lx0, ly0 = x0 - rx0, y0 - ry0
    lx1, ly1 = x1 - rx0, y1 - ry0
    sub_labels = labels[ly0:ly1, lx0:lx1].ravel()
    if sub_labels.size == 0:
        return None
    bin_counts = np.bincount(sub_labels, minlength=n)
    bin_counts[0] = 0
    label = int(bin_counts.argmax())
    if label == 0:
        return None
    overlap = float(bin_counts[label]) / float(sub_labels.size)
    block_area = max(1, bw * bh)
    comp_area0 = int(stats[label, cv2.CC_STAT_AREA])
    if overlap < 0.16 or comp_area0 < 0.45 * block_area:
        return None

    bx, by, bw_c, bh_c = (int(v) for v in stats[label, :4])
    touches_border = bx <= 0 or by <= 0 or bx + bw_c >= w_roi or by + bh_c >= h_roi
    too_big = comp_area0 > 0.30 * W * H
    if touches_border or too_big:
        # The background extends far beyond the text (e.g. the white page margin):
        # restrict it to a generous area around the block so a whole panel is not
        # mistaken for the text container.
        cap_x = int(max(med_h * 2.5, bw * 0.45))
        cap_y = int(max(med_h * 3.0, bh * 0.85))
        cx0 = max(0, (x0 - cap_x) - rx0)
        cy0 = max(0, (y0 - cap_y) - ry0)
        cx1 = min(w_roi, (x1 + cap_x) - rx0)
        cy1 = min(h_roi, (y1 + cap_y) - ry0)
        comp = np.zeros((h_roi, w_roi), dtype=bool)
        comp[cy0:cy1, cx0:cx1] = labels[cy0:cy1, cx0:cx1] == label
        if int(comp.sum()) < 0.35 * block_area:
            return None
    else:
        comp = labels == label

    # Speech bubbles/caption boxes are compact convex-ish surfaces. Outlined
    # lettering, logos and white halos produce thin, jagged components; reject
    # those so the text itself is never mistaken for its own background.
    comp_ys, comp_xs = np.where(comp)
    if comp_xs.size == 0:
        return None
    pts = np.column_stack([comp_xs, comp_ys]).astype(np.int32)
    hull_area = float(cv2.contourArea(cv2.convexHull(pts)))
    solidity = float(comp.sum()) / max(1.0, hull_area)
    if solidity < 0.62:
        return None

    # Trim narrow protrusions (bubble tails, spikes) when looking for the text area.
    row_counts = comp.sum(axis=1)
    col_counts = comp.sum(axis=0)
    rmax, cmax = int(row_counts.max()), int(col_counts.max())
    if rmax < 4 or cmax < 4:
        return None
    ys = np.where(row_counts >= max(2, 0.16 * rmax))[0]
    xs = np.where(col_counts >= max(2, 0.16 * cmax))[0]
    if ys.size == 0 or xs.size == 0:
        return None
    cy0, cy1 = int(ys[0]), int(ys[-1]) + 1
    cx0, cx1 = int(xs[0]), int(xs[-1]) + 1
    core = comp[cy0:cy1, cx0:cx1]
    if core.size == 0:
        return None

    roi_u8 = np.clip(arr[ry0:ry1, rx0:rx1], 0, 255).astype(np.uint8)
    fill_arr = np.median(roi_u8[cy0:cy1, cx0:cx1][core], axis=0)
    fill = tuple(int(round(float(v))) for v in fill_arr)

    # Everything that is not background but is fully enclosed by the surface is
    # original lettering (including its antialiased outline): erase those blobs.
    inverse = (~core).astype(np.uint8)
    hn, hl, hs, _ = cv2.connectedComponentsWithStats(inverse, connectivity=4)
    erase = np.zeros(core.shape, dtype=bool)
    border_labels = set(np.unique(hl[0, :]).tolist()) | set(np.unique(hl[-1, :]).tolist())
    border_labels |= set(np.unique(hl[:, 0]).tolist()) | set(np.unique(hl[:, -1]).tolist())
    max_hole_h = max(6.0, med_h * 2.8)
    max_hole_w = max(24.0, med_h * 30.0)
    max_hole_area = max(80.0, (med_h * 6.5) ** 2)
    for lab in range(1, hn):
        if lab in border_labels:
            continue
        _hx, _hy, hw, hh, ha = (int(v) for v in hs[lab])
        if hh <= max_hole_h and hw <= max_hole_w and ha <= max_hole_area:
            erase |= hl == lab

    # Also erase every non-background pixel inside the OCR line boxes themselves
    # (covers lettering that touches the bubble border or was only partly
    # enclosed, and old layouts without per-line rectangles).
    gx, gy = rx0 + cx0, ry0 + cy0
    core_h, core_w = core.shape
    text_local = np.zeros((core_h, core_w), dtype=bool)
    source_rects = block.get("line_rects") or []
    if not isinstance(source_rects, list) or not source_rects:
        source_rects = [[float(x0), float(y0), float(x1), float(y1)]]
    epx, epy = med_h * 0.30, med_h * 0.25
    for lr in source_rects:
        if not (isinstance(lr, (list, tuple)) and len(lr) == 4):
            continue
        lx0, lx1 = sorted((float(lr[0]), float(lr[2])))
        ly0, ly1 = sorted((float(lr[1]), float(lr[3])))
        tx0 = max(0, int(np.floor(lx0 - epx)) - gx)
        ty0 = max(0, int(np.floor(ly0 - epy)) - gy)
        tx1 = min(core_w, int(np.ceil(lx1 + epx)) - gx)
        ty1 = min(core_h, int(np.ceil(ly1 + epy)) - gy)
        if tx1 > tx0 and ty1 > ty0:
            text_local[ty0:ty1, tx0:tx1] = True
    erase |= text_local & (~core)

    # Text area: inset the container, then make sure the rectangle sits on clean
    # surface (important for oval/irregular bubbles and page margins). Enclosed
    # original lettering is erased before drawing, so count it as surface too;
    # otherwise a bubble filled mostly by big lettering would keep shrinking.
    surface = core | erase
    margin = max(4, int(round(min(core_w, core_h) * 0.07)))
    bx0, by0, bx1, by1 = margin, margin, core_w - margin, core_h - margin
    if bx1 - bx0 < 8 or by1 - by0 < 8:
        bx0, by0, bx1, by1 = 2, 2, core_w - 2, core_h - 2
    integral = cv2.integral(surface.astype(np.uint8))

    def coverage(xa: int, ya: int, xb: int, yb: int) -> float:
        xa, xb = max(0, min(core_w, xa)), max(0, min(core_w, xb))
        ya, yb = max(0, min(core_h, ya)), max(0, min(core_h, yb))
        if xb <= xa or yb <= ya:
            return 0.0
        total = integral[yb, xb] - integral[ya, xb] - integral[yb, xa] + integral[ya, xa]
        return float(total) / float((xb - xa) * (yb - ya))

    for _ in range(10):
        if coverage(bx0, by0, bx1, by1) >= 0.80:
            break
        mid_x, mid_y = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
        half_w, half_h = (bx1 - bx0) * 0.5 * 0.90, (by1 - by0) * 0.5 * 0.90
        if half_w < 5 or half_h < 5:
            break
        bx0, bx1 = int(round(mid_x - half_w)), int(round(mid_x + half_w))
        by0, by1 = int(round(mid_y - half_h)), int(round(mid_y + half_h))
    if bx1 - bx0 < 8 or by1 - by0 < 8:
        return None
    # A real bubble/caption surface comfortably contains its own lettering.
    # White halos/outlines around stylised art text are smaller than the text.
    if (bx1 - bx0) < 0.82 * bw or (by1 - by0) < 0.78 * bh:
        return None
    tx0, ty0, tx1, ty1 = gx + bx0, gy + by0, gx + bx1, gy + by1
    # The surface must actually sit under the OCR block. Otherwise a white
    # neighbouring panel/bubble that merely touches the block corner could be
    # mistaken for its container, and drawing there would overwrite and garble
    # that other block's translation.
    inter = max(0, min(x1, tx1) - max(x0, tx0)) * max(0, min(y1, ty1) - max(y0, ty0))
    if inter < 0.40 * block_area:
        return None

    return {
        "erase_mask": erase,
        "erase_origin": (gx, gy),
        "surface": core | erase,
        "fill": fill,
        "text_box": [tx0, ty0, tx1, ty1],
    }


def _flat_surface(
    arr: np.ndarray, rect: tuple[int, int, int, int], med_h: float
) -> np.ndarray | None:
    """Return the dominant background colour when a block sits on a flat surface.

    Only such surfaces can be cleaned reliably without touching artwork; busy
    artwork/UI panels return None and are left completely untouched.
    """
    H, W = arr.shape[:2]
    x0, y0, x1, y1 = rect
    px, py = max(2, int(med_h * 0.20)), max(2, int(med_h * 0.15))
    sx0, sy0 = max(0, x0 - px), max(0, y0 - py)
    sx1, sy1 = min(W, x1 + px), min(H, y1 + py)
    sample = np.clip(arr[sy0:sy1, sx0:sx1], 0, 255).astype(np.int16).reshape(-1, 3)
    if sample.shape[0] < 12:
        return None
    quant = sample // 16
    qidx = quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2]
    counts = np.bincount(qidx, minlength=4096)
    top = int(counts.argmax())
    dominant = float(counts[top]) / float(sample.shape[0])
    if dominant < 0.50:
        return None
    bg = np.median(sample[qidx == top], axis=0).astype(np.int16)
    near = float(np.mean(np.abs(sample - bg[None, :]).max(axis=1) <= 44))
    if near < 0.58:
        return None
    return bg


def _fallback_clean(
    img: Image.Image,
    arr: np.ndarray,
    block: dict,
    rect: tuple[int, int, int, int],
    med_h: float,
    bg: np.ndarray,
) -> tuple[np.ndarray, tuple[int, int]] | None:
    """Erase lettering from a flat background via inpainting.

    Returns (cleaned_roi, (rx0, ry0)) only when the background is restored
    cleanly; otherwise None so the caller leaves the page untouched.
    """
    W, H = img.size
    x0, y0, x1, y1 = rect
    imx = max(6, int(round(med_h * 0.45)))
    imy = max(5, int(round(med_h * 0.35)))
    rx0, ry0 = max(0, x0 - imx), max(0, y0 - imy)
    rx1, ry1 = min(W, x1 + imx), min(H, y1 + imy)
    roi = np.clip(arr[ry0:ry1, rx0:rx1], 0, 255).astype(np.uint8)
    if roi.size == 0:
        return None
    h_roi, w_roi = roi.shape[:2]

    region = np.zeros((h_roi, w_roi), dtype=bool)
    line_rects = block.get("line_rects") or []
    if not isinstance(line_rects, list) or not line_rects:
        line_rects = [[float(x0), float(y0), float(x1), float(y1)]]
    epx, epy = max(3.0, med_h * 0.32), max(2.0, med_h * 0.26)
    for lr in line_rects:
        if not (isinstance(lr, (list, tuple)) and len(lr) == 4):
            continue
        lx0, lx1 = sorted((float(lr[0]), float(lr[2])))
        ly0, ly1 = sorted((float(lr[1]), float(lr[3])))
        gx0 = max(0, int(np.floor(lx0 - epx)) - rx0)
        gy0 = max(0, int(np.floor(ly0 - epy)) - ry0)
        gx1 = min(w_roi, int(np.ceil(lx1 + epx)) - rx0)
        gy1 = min(h_roi, int(np.ceil(ly1 + epy)) - ry0)
        if gx1 > gx0 and gy1 > gy0:
            region[gy0:gy1, gx0:gx1] = True
    if not region.any():
        return None

    roi_i16 = roi.astype(np.int16)
    diff_bg = np.abs(roi_i16 - bg[None, None, :].astype(np.int16)).max(axis=2)
    max_k = min(h_roi, w_roi)
    k = max(9, int(round(med_h * 1.35)) | 1)
    if k >= max_k:
        k = max(3, (max_k - 1) | 1)
    blurred = cv2.medianBlur(roi, k).astype(np.int16)
    diff_local = np.abs(roi_i16 - blurred).max(axis=2)
    cand = region & ((diff_bg >= 42) | (diff_local >= 28))
    if not cand.any():
        return roi, (rx0, ry0)
    m_u8 = cv2.morphologyEx(cand.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    if not m_u8.any():
        m_u8 = cand.astype(np.uint8)
    grow = max(1, int(round(med_h * 0.12)))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1))
    m_u8 = cv2.dilate(m_u8, kernel, iterations=1)
    radius = max(2, int(round(med_h * 0.16)))
    try:
        cleaned = cv2.inpaint(roi, (m_u8 * 255).astype(np.uint8), radius, cv2.INPAINT_TELEA)
    except Exception:  # noqa: BLE001
        return None
    # If strong original lettering/art still shows inside the text region, the
    # surface was not clean enough: abort rather than draw over leftovers.
    residual = region & (np.abs(cleaned.astype(np.int16) - bg[None, None, :].astype(np.int16)).max(axis=2) > 68)
    if float(residual.sum()) / float(max(1, region.sum())) > 0.035:
        return None
    return cleaned, (rx0, ry0)


def _draw_centered_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    font: ImageFont.FreeTypeFont,
    box: list[int] | list[float],
    line_h: float,
    ink: tuple[int, int, int],
    stroke: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
) -> None:
    x0, y0, x1, y1 = [float(v) for v in box]
    bw, bh = x1 - x0, y1 - y0
    total_h = line_h * len(lines)
    cy = y0 + max(0.0, (bh - total_h) / 2.0)
    for ln in lines:
        shaped = _shape(ln)
        try:
            bbox = draw.textbbox((0, 0), shaped, font=font, stroke_width=stroke)
            ink_h = float(bbox[3] - bbox[1])
            wpx = float(bbox[2] - bbox[0])
            off_x, off_y = float(bbox[0]), float(bbox[1])
        except Exception:  # noqa: BLE001
            wpx = float(draw.textlength(shaped, font=font))
            off_x = off_y = 0.0
            ink_h = line_h
        left = x0 + (bw - wpx) / 2.0 - off_x
        top = cy + (line_h - ink_h) / 2.0 - off_y
        kwargs: dict = {"font": font, "fill": ink}
        if stroke > 0 and stroke_fill is not None:
            kwargs["stroke_width"] = stroke
            kwargs["stroke_fill"] = stroke_fill
        draw.text((left, top), shaped, **kwargs)
        cy += line_h


_UNSET = object()


def _draw_block(
    img: Image.Image,
    arr: np.ndarray,
    draw: ImageDraw.ImageDraw,
    block: dict,
    font_path: str,
    text_scale: float = 1.0,
    min_font_size: int = 8,
    caption_style: str = "box",
    credit_page: bool = False,
    container: object = _UNSET,
    text_override: str | None = None,
) -> bool:
    """Typeset one translated block natively (or leave the artwork untouched).

    Strategy, in order:
      1. A uniform enclosed surface (speech bubble, caption box, page margin)
         is cleaned by filling its original lettering with the surface colour
         and the Arabic text is laid out inside the whole usable area.
      2. Lettering directly on a flat background is inpainted away and replaced
         with plain Arabic ink, only when the surface is restored cleanly.
      3. Artwork lettering (logos, SFX), scanlator credits and anything that
         cannot be cleaned without damaging art is left completely untouched.
    No opaque box is ever painted over artwork.
    """
    W, H = img.size
    block["overflow"] = False
    block["rendered"] = False
    block.pop("skipped", None)
    rect = _normalize_rect(block, W, H)
    if rect is None:
        block["skipped"] = "invalid"
        return False
    x0, y0, x1, y1 = rect
    med_h = float(block.get("median_h") or max(8.0, (y1 - y0) / max(1, int(block.get("lines") or 1))))
    src_text = _clean_text(block.get("text") or "")
    raw_translation = text_override if text_override is not None else (block.get("translated") or "")
    text = _typeset_text(raw_translation)
    if not text or not _has_arabic(text):
        block["skipped"] = "empty"
        return False
    if _is_credit_block(block):
        block["skipped"] = "credit"
        return False
    if _CJK_RE.search(src_text):
        # Original Japanese/Chinese/Korean logo or raw text: artwork, not dialogue.
        block["skipped"] = "art"
        return False
    if _is_short_junk(src_text):
        # OCR fragment cut out of a larger sentence: don't translate or draw it.
        block["skipped"] = "junk"
        return False
    scale = max(0.5, min(1.6, float(text_scale or 1.0)))
    floor = max(6, int(min_font_size))

    # ---- 1) speech bubble / caption box / clean margin ------------------------
    if container is _UNSET:
        container = _find_container(img, arr, block, rect, med_h)
    if container is not None:
        tb = container["text_box"]
        box_w, box_h = float(tb[2] - tb[0]), float(tb[3] - tb[1])
        base_size = max(med_h * 1.35, min(box_w * 0.24, box_h * 0.20))
        max_size = max(int(round(min(140.0, base_size) * scale)), floor)
        fitted = _fit_container_text(
            draw,
            text,
            tb,
            container["surface"],
            container["erase_origin"],
            font_path,
            max_size,
            floor,
        )
        if fitted is None:
            # The connected surface may cover more than this block (stacked
            # captions, a white panel with art below). Retry centred on the
            # block's own lettering before leaving the original untouched.
            local_tb = _localized_text_box(container, rect, med_h)
            if local_tb is not None and local_tb != list(tb):
                tb = local_tb
                box_w, box_h = float(tb[2] - tb[0]), float(tb[3] - tb[1])
                base_size = max(med_h * 1.35, min(box_w * 0.24, box_h * 0.20))
                max_size = max(int(round(min(140.0, base_size) * scale)), floor)
                fitted = _fit_container_text(
                    draw,
                    text,
                    tb,
                    container["surface"],
                    container["erase_origin"],
                    font_path,
                    max_size,
                    floor,
                )
        # Never erase the original unless the complete translation fits comfortably
        # inside the bubble shape.
        if fitted is None:
            block["overflow"] = True
            block["skipped"] = "fit"
            return False
        font, lines, line_h, total_h = fitted
        fill = tuple(int(v) for v in container["fill"])
        dark = (0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2]) < 140
        ink = (250, 250, 248) if dark else (16, 16, 20)
        if container["erase_mask"].any():
            mask_img = Image.fromarray((container["erase_mask"].astype(np.uint8) * 255))
            img.paste(fill, container["erase_origin"], mask_img)
        _draw_centered_lines(draw, lines, font, tb, line_h, ink)
        block.update({
            "box": [int(v) for v in tb],
            "fill": [int(v) for v in fill],
            "dark": bool(dark),
            "container": True,
            "rendered": True,
        })
        return True

    # ---- 2) flat surface outside a bubble (margins, solid caption areas) -----
    if credit_page:
        block["skipped"] = "credit"
        return False
    if med_h > 0.10 * min(W, H):
        # Giant stylised lettering / logo / SFX: part of the artwork.
        block["skipped"] = "art"
        return False
    if (x1 - x0) * (y1 - y0) > 0.085 * W * H:
        # A huge OCR block covering several panels/drawings cannot be erased
        # safely on a flat surface; leave the original untouched.
        block["skipped"] = "background"
        return False
    bg = _flat_surface(arr, rect, med_h)
    if bg is None:
        block["skipped"] = "background"
        return False
    box = _box_for_block(W, H, {"rect": [x0, y0, x1, y1], "median_h": med_h})
    if box is None:
        block["skipped"] = "invalid"
        return False
    bw, bh = float(box[2] - box[0]), float(box[3] - box[1])
    max_size = max(int(round(min(140.0, max(9.0, med_h * 1.25)) * scale)), floor)
    font, lines, line_h, total_h = _fit_text(
        draw, text, max(8.0, bw - 6.0), max(8.0, bh - 4.0), font_path, max_size, floor
    )
    widest = max((_text_width(draw, ln, font) for ln in lines), default=0.0)
    if total_h > bh - 4.0 + 1.0 or widest > bw - 6.0 + 1.0:
        block["overflow"] = True
        block["skipped"] = "fit"
        return False
    cleaned = _fallback_clean(img, arr, block, rect, med_h, bg)
    if cleaned is None:
        block["skipped"] = "background"
        return False
    cleaned_roi, (rx0, ry0) = cleaned
    img.paste(Image.fromarray(cleaned_roi), (rx0, ry0))
    fill = [int(v) for v in bg]
    lum = 0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2]
    dark = lum < 140
    ink = (250, 250, 248) if dark else (16, 16, 20)
    _draw_centered_lines(draw, lines, font, box, line_h, ink)
    block.update({
        "box": [int(v) for v in box],
        "fill": fill,
        "dark": bool(dark),
        "container": False,
        "rendered": True,
    })
    return True


def _ascii_key(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(text or "").lower())


def _should_draw(block: dict) -> bool:
    if block.get("hidden"):
        return False
    tr = _clean_text(block.get("translated") or "")
    if not tr:
        return False
    if not _has_arabic(tr):
        src = _clean_text(block.get("text") or "")
        # A provider fallback or a Latin-only name/URL: keep the original artwork.
        if not _ascii_key(tr) or _ascii_key(tr) == _ascii_key(src):
            return False
    return True


def analyze_page(src_path: str | Path, translate_fn: Callable[[list[str]], list[str]]) -> dict:
    """OCR + group + translate. Returns a JSON-serialisable layout (no rendering)."""
    src = Path(src_path)
    with Image.open(src) as probe:
        width, height = probe.size

    items = extract_items(ocr_image(src))
    blocks = group_items(items)

    # Only real dialogue gets translated; sound effects, artwork lettering and
    # scanlator credits are left untouched.
    todo = [
        i
        for i, b in enumerate(blocks)
        if not b.get("sfx")
        and not _is_credit_block({"text": b.get("text") or "", "translated": ""})
        and not _CJK_RE.search(b.get("text") or "")
        and not _is_short_junk(b.get("text") or "")
    ]
    texts = [blocks[i]["text"] for i in todo]
    translated = translate_fn(texts) if texts else []
    for b in blocks:
        b["translated"] = ""
        b["hidden"] = False
    for i, tr in zip(todo, translated):
        blocks[i]["translated"] = _clean_text(tr)

    clean_blocks = []
    for b in blocks:
        clean_blocks.append(
            {
                "rect": [float(v) for v in b["rect"]],
                "text": b["text"],
                "median_h": float(b.get("median_h") or 16.0),
                "lines": int(b.get("lines") or 1),
                "line_rects": b.get("line_rects") or [],
                "sfx": bool(b.get("sfx")),
                "translated": b.get("translated") or "",
                "hidden": False,
            }
        )
    return {"version": LAYOUT_VERSION, "width": int(width), "height": int(height), "blocks": clean_blocks}


def render_layout(
    src_path: str | Path,
    dst_path: str | Path,
    layout: dict,
    font_path: str = "",
    text_scale: float = 1.0,
    min_font_size: int = 8,
    caption_style: str = "box",
) -> int:
    """Draw Arabic text for every block in `layout` onto a copy of the original page.

    Mutates layout blocks with cached box/fill data so re-renders are stable.
    """
    src = Path(src_path)
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fp = font_path or find_arabic_font()
    img = Image.open(src)
    if img.mode != "RGB":
        img = img.convert("RGB")
    arr = np.asarray(img, dtype=np.float32)
    W, H = img.size
    draw = ImageDraw.Draw(img)
    blocks = layout.get("blocks") or []
    # A page carrying several explicit scanlation-credit markers is a credits /
    # cover page: only genuine dialogue bubbles are typeset there, everything
    # printed directly on the artwork stays original.
    credit_page = sum(1 for b in blocks if _is_credit_block(b)) >= 2

    def _box_iou(a: list[float], b: list[float]) -> float:
        ix = max(0.0, min(float(a[2]), float(b[2])) - max(float(a[0]), float(b[0])))
        iy = max(0.0, min(float(a[3]), float(b[3])) - max(float(a[1]), float(b[1])))
        inter = ix * iy
        ua = (
            (float(a[2]) - float(a[0])) * (float(a[3]) - float(a[1]))
            + (float(b[2]) - float(b[0])) * (float(b[3]) - float(b[1]))
            - inter
        )
        return inter / ua if ua > 0 else 0.0

    # Locate each block's bubble/caption surface once, before drawing. Blocks
    # split by OCR inside the same bubble are merged into a single translation
    # so two fragments never overwrite each other in the same bubble.
    prepared: dict[int, dict | None] = {}
    for i, b in enumerate(blocks):
        if not _should_draw(b):
            continue
        rect = _normalize_rect(b, W, H)
        if rect is None:
            continue
        x0, y0, x1, y1 = rect
        med_h = float(b.get("median_h") or max(8.0, (y1 - y0) / max(1, int(b.get("lines") or 1))))
        if _is_credit_block(b) or _CJK_RE.search(_clean_text(b.get("text") or "")) or _is_short_junk(b.get("text") or ""):
            prepared[i] = None
            continue
        if not _has_arabic(_typeset_text(b.get("translated") or "")):
            prepared[i] = None
            continue
        prepared[i] = _find_container(img, arr, b, rect, med_h)

    groups: list[dict] = []
    for i, cont in prepared.items():
        if cont is None:
            continue
        box = cont["text_box"]
        for g in groups:
            if _box_iou(g["box"], box) > 0.5:
                g["members"].append(i)
                break
        else:
            groups.append({"box": box, "members": [i]})
    def _near(k1: int, k2: int) -> bool:
        """True when two OCR blocks are fragments of the same piece of lettering."""
        r1 = blocks[k1].get("rect") or []
        r2 = blocks[k2].get("rect") or []
        if len(r1) != 4 or len(r2) != 4:
            return False
        ax0, ax1 = sorted((float(r1[0]), float(r1[2])))
        ay0, ay1 = sorted((float(r1[1]), float(r1[3])))
        bx0, bx1 = sorted((float(r2[0]), float(r2[2])))
        by0, by1 = sorted((float(r2[1]), float(r2[3])))
        mh = max(
            float(blocks[k1].get("median_h") or 16.0),
            float(blocks[k2].get("median_h") or 16.0),
            8.0,
        )
        gap_y = max(ay0, by0) - min(ay1, by1)
        gap_x = max(ax0, bx0) - min(ax1, bx1)
        return gap_y <= mh and gap_x <= mh

    merged_text: dict[int, str] = {}
    merged_skip: set[int] = set()
    merge_sets: list[set[int]] = []
    for g in groups:
        if len(g["members"]) < 2:
            continue
        # Only merge blocks that are actually adjacent fragments of one piece of
        # text. Separate bubbles can share one connected background region when
        # their outlines touch; those must stay independent (handled as plain
        # flat-surface blocks) or their combined text would never fit.
        clusters: list[list[int]] = []
        for k in g["members"]:
            for cluster in clusters:
                if any(_near(k, other) for other in cluster):
                    cluster.append(k)
                    break
            else:
                clusters.append([k])
        if len(clusters) > 1:
            for k in g["members"]:
                prepared[k] = None
            continue
        members = sorted(
            clusters[0],
            key=lambda k: (float(blocks[k]["rect"][1]), float(blocks[k]["rect"][0])),
        )
        parts = [_typeset_text(blocks[k].get("translated") or "") for k in members]
        merged_text[members[0]] = " ".join(p for p in parts if p)
        merged_skip.update(members[1:])
        merge_sets.append(set(members))

    def _same_merge_group(a: int, b: int) -> bool:
        return any(a in s and b in s for s in merge_sets)

    # A container whose box also covers another block's text area is a merged
    # white region shared by touching bubbles (e.g. two speech bubbles drawn as
    # one connected outline). Using it would erase both originals and center
    # one translation across two bubbles, so those blocks fall back to local
    # flat-surface cleanup of their own lettering instead.
    candidates: dict[int, tuple[int, int, int, int]] = {}
    for i, b in enumerate(blocks):
        if i in merged_skip or not _should_draw(b):
            continue
        r = _normalize_rect(b, W, H)
        if r is not None:
            candidates[i] = r
    def _box_overlap(a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]) -> float:
        return max(0.0, min(float(a[2]), float(b[2])) - max(float(a[0]), float(b[0]))) * max(
            0.0, min(float(a[3]), float(b[3])) - max(float(a[1]), float(b[1]))
        )

    def _box_iou_xy(a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]) -> float:
        inter = _box_overlap(a, b)
        ua = (
            max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
            + max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
            - inter
        )
        return inter / ua if ua > 0 else 0.0

    invalid: set[int] = set()
    for i, cont in prepared.items():
        if cont is None or i in merged_skip or i not in candidates:
            continue
        bx = cont["text_box"]
        for j, rj in candidates.items():
            if j == i or _same_merge_group(i, j):
                continue
            area_j = max(1.0, float((rj[2] - rj[0]) * (rj[3] - rj[1])))
            if _box_overlap(bx, rj) <= 0.20 * area_j:
                continue
            other = prepared.get(j)
            # Only treat it as a shared bubble region when the other block also
            # claims (nearly) the same container, or has no container at all.
            if other is None or _box_iou_xy(bx, other["text_box"]) > 0.25:
                invalid.add(i)
                invalid.add(j)
                break
    for k in invalid:
        prepared[k] = None

    drawn = 0
    for i, b in enumerate(blocks):
        if i in merged_skip:
            b["rendered"] = False
            b["overflow"] = False
            b["skipped"] = "merged"
            continue
        if not _should_draw(b):
            b["rendered"] = False
            b["overflow"] = False
            b["skipped"] = "hidden" if b.get("hidden") else "empty"
            continue
        try:
            if _draw_block(
                img,
                arr,
                draw,
                b,
                fp,
                text_scale,
                min_font_size=min_font_size,
                caption_style=caption_style,
                credit_page=credit_page,
                container=prepared.get(i, _UNSET),
                text_override=merged_text.get(i),
            ):
                drawn += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("typeset block failed: %s", exc)
            b["rendered"] = False
            b["skipped"] = "error"
    img.save(dst, format="JPEG", quality=92, subsampling=0)
    layout["width"], layout["height"] = img.size
    layout["typeset"] = LAYOUT_VERSION
    return drawn


def process_page(
    src_path: str | Path,
    dst_path: str | Path,
    translate_fn: Callable[[list[str]], list[str]],
    font_path: str = "",
    text_scale: float = 1.0,
    min_font_size: int = 8,
    caption_style: str = "box",
) -> dict:
    """OCR an image, translate speech blocks, and write the Arabic typeset page."""
    layout = analyze_page(src_path, translate_fn)
    drawn = render_layout(
        src_path,
        dst_path,
        layout,
        font_path=font_path,
        text_scale=text_scale,
        min_font_size=min_font_size,
        caption_style=caption_style,
    )
    return {
        "blocks": len(layout["blocks"]),
        "drawn": drawn,
        "layout": layout,
        "texts": [
            {"src": b["text"], "ar": b["translated"], "rect": b["rect"]} for b in layout["blocks"]
        ],
    }
