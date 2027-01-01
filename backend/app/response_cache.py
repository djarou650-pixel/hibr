"""In-memory stale-while-revalidate cache for public API payloads.

The live home page was still taking seconds after source-level SWR because
every request rebuilt the same anonymous payload through several sequential
Neon round-trips.  This cache stores the finished public payload instead:
fresh hits do no DB/source work at all, stale hits return immediately and
refresh on one delayed background thread, and concurrent misses for the
same key are single-flighted.
"""
from __future__ import annotations

import copy
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from .config import RESPONSE_CACHE_STALE_SECONDS, RESPONSE_CACHE_TTL_SECONDS

logger = logging.getLogger("hibr.response_cache")

Payload = dict[str, Any]
Builder = Callable[[], Payload | tuple[Payload, float, float]]


@dataclass
class _Entry:
    payload: Payload
    fresh_until: float
    stale_until: float
    built_at: float


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}
_key_locks: dict[str, threading.Lock] = {}
_refreshing: set[str] = set()
_executor: ThreadPoolExecutor | None = None
_generation = 0

# A refresh is useful work, but it must not compete with the request that
# just served the stale copy on the single free-tier CPU.
REFRESH_DELAY_SECONDS = 0.75


def _background_enabled() -> bool:
    return os.getenv("HIBR_DISABLE_WORKER", "0") != "1"


def _key_lock(key: str) -> threading.Lock:
    with _lock:
        lock = _key_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _key_locks[key] = lock
        return lock


def _unpack(result: Payload | tuple[Payload, float, float],
            fresh_ttl: float, stale_ttl: float) -> tuple[Payload, float, float]:
    if isinstance(result, tuple):
        payload, fresh, stale = result
        return payload, max(0.0, float(fresh)), max(0.0, float(stale))
    return result, fresh_ttl, stale_ttl


def _store(key: str, payload: Payload, fresh_ttl: float, stale_ttl: float,
           generation: int) -> bool:
    now = time.monotonic()
    entry = _Entry(
        payload=copy.deepcopy(payload),
        fresh_until=now + fresh_ttl,
        stale_until=now + fresh_ttl + stale_ttl,
        built_at=now,
    )
    with _lock:
        if generation != _generation:
            return False
        # Bound memory: public keys are few (home/discover/latest/rankings
        # variants), but filter combinations could otherwise accumulate.
        if key not in _entries and len(_entries) >= 128:
            oldest = min(_entries, key=lambda k: _entries[k].built_at)
            _entries.pop(oldest, None)
        _entries[key] = entry
    return True


def _build_and_store(key: str, builder: Builder, fresh_ttl: float,
                     stale_ttl: float, generation: int) -> Payload:
    started = time.perf_counter()
    payload, fresh, stale = _unpack(builder(), fresh_ttl, stale_ttl)
    _store(key, payload, fresh, stale, generation)
    logger.info("response cache built %s in %.0fms", key,
                (time.perf_counter() - started) * 1000)
    return payload


def _refresh(key: str, builder: Builder, fresh_ttl: float, stale_ttl: float,
             generation: int, delay: float) -> None:
    try:
        if delay > 0:
            time.sleep(delay)
        # Single-flight with synchronous misses: an expired request waits
        # for this refresh instead of starting a duplicate build.
        with _key_lock(key):
            with _lock:
                if generation != _generation:
                    return
                entry = _entries.get(key)
                if entry is not None and time.monotonic() < entry.fresh_until:
                    return
            _build_and_store(key, builder, fresh_ttl, stale_ttl, generation)
    except Exception:  # noqa: BLE001 - stale copy remains available
        logger.warning("response cache refresh failed for %s", key,
                       exc_info=True)
    finally:
        with _lock:
            _refreshing.discard(key)


def schedule_refresh(key: str, builder: Builder, *,
                     fresh_ttl: float = RESPONSE_CACHE_TTL_SECONDS,
                     stale_ttl: float = RESPONSE_CACHE_STALE_SECONDS,
                     delay: float = REFRESH_DELAY_SECONDS,
                     only_if_needed: bool = True) -> bool:
    """Queue one delayed background refresh; False if disabled/unneeded."""
    global _executor
    if not _background_enabled():
        return False
    now = time.monotonic()
    with _lock:
        if key in _refreshing:
            return True
        entry = _entries.get(key)
        if only_if_needed and entry is not None and now < entry.fresh_until:
            return False
        _refreshing.add(key)
        generation = _generation
        if _executor is None:
            _executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="hibr-response-cache")
        executor = _executor
    executor.submit(_refresh, key, builder, fresh_ttl, stale_ttl,
                    generation, delay)
    return True


def get_or_build(key: str, builder: Builder, *,
                 fresh_ttl: float = RESPONSE_CACHE_TTL_SECONDS,
                 stale_ttl: float = RESPONSE_CACHE_STALE_SECONDS,
                 ) -> tuple[Payload, str]:
    """Return ``(payload_copy, status)`` where status is fresh/stale/miss.

    Fresh and stale hits perform no builder (hence no DB/source) work.
    A miss is single-flighted per key.
    """
    now = time.monotonic()
    with _lock:
        entry = _entries.get(key)
        generation = _generation
    if entry is not None and now < entry.fresh_until:
        return copy.deepcopy(entry.payload), "fresh"
    if entry is not None and now < entry.stale_until:
        schedule_refresh(key, builder, fresh_ttl=fresh_ttl,
                         stale_ttl=stale_ttl)
        return copy.deepcopy(entry.payload), "stale"

    with _key_lock(key):
        now = time.monotonic()
        with _lock:
            entry = _entries.get(key)
            generation = _generation
        if entry is not None and now < entry.fresh_until:
            return copy.deepcopy(entry.payload), "fresh"
        if entry is not None and now < entry.stale_until:
            schedule_refresh(key, builder, fresh_ttl=fresh_ttl,
                             stale_ttl=stale_ttl)
            return copy.deepcopy(entry.payload), "stale"
        payload = _build_and_store(key, builder, fresh_ttl, stale_ttl,
                                   generation)
        return copy.deepcopy(payload), "miss"


def status() -> dict:
    now = time.monotonic()
    with _lock:
        entries = list(_entries.values())
        refreshing = len(_refreshing)
    return {
        "entries": len(entries),
        "fresh": sum(1 for e in entries if now < e.fresh_until),
        "stale": sum(1 for e in entries
                     if e.fresh_until <= now < e.stale_until),
        "refreshing": refreshing,
    }


def clear() -> None:
    """Drop all entries and invalidate queued refreshes (tests/admin)."""
    global _generation
    with _lock:
        _generation += 1
        _entries.clear()
        _refreshing.clear()


def invalidate(prefix: str) -> int:
    """Drop entries whose key starts with prefix (after a write)."""
    with _lock:
        keys=[k for k in _entries if k.startswith(prefix)]
        for k in keys: del _entries[k]
        return len(keys)


def force_stale(key: str) -> bool:
    """Test helper: move an entry into its stale window."""
    now = time.monotonic()
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            return False
        entry.fresh_until = now - 1
        entry.stale_until = max(entry.stale_until, now + 60)
        return True


def wait_idle(timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with _lock:
            if not _refreshing:
                return True
        time.sleep(0.02)
    return False
