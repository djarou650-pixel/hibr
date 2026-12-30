"""Optional database mirror for files under DATA_DIR.

Render's free web service has an ephemeral disk: covers, downloaded pages and
rendered Arabic pages disappear on every restart/deploy. When the app runs on
PostgreSQL (or when HIBR_PERSIST_BLOBS=1 is set) every important file is also
written to the `blobs` table and lazily restored to local disk when needed.
SQLite-only local installs keep using the plain filesystem.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from sqlalchemy import delete

from . import models
from .config import DATA_DIR
from .database import IS_SQLITE, session_scope

logger = logging.getLogger("hibr.blobstore")

_lock = threading.Lock()
MAX_BLOB_BYTES = 25 * 1024 * 1024  # skip anything absurdly large


def enabled() -> bool:
    flag = os.getenv("HIBR_PERSIST_BLOBS", "").strip().lower()
    if flag in ("1", "true", "yes", "on"):
        return True
    if flag in ("0", "false", "no", "off"):
        return False
    return not IS_SQLITE


def _rel(path: Path) -> str | None:
    try:
        return Path(path).resolve().relative_to(DATA_DIR.resolve()).as_posix()
    except Exception:  # noqa: BLE001
        return None


def sync_file(path) -> None:
    """Persist a file to the database mirror and prune mirrors of deleted files."""
    if not enabled():
        return
    p = Path(path)
    rel = _rel(p)
    if rel is None or not p.is_file():
        return
    try:
        size = p.stat().st_size
        if size <= 0 or size > MAX_BLOB_BYTES:
            return
        data = p.read_bytes()
    except OSError:
        return
    try:
        with _lock, session_scope() as s:
            row = s.get(models.Blob, rel)
            if row is None:
                s.add(models.Blob(path=rel, data=data, size=len(data)))
            else:
                row.data = data
                row.size = len(data)
                row.updated_at = models.utcnow()
    except Exception:  # noqa: BLE001
        logger.warning("blobstore: could not persist %s", rel, exc_info=True)


def restore_file(path) -> bool:
    """Recreate a local file from the database mirror. Returns True when it exists afterwards."""
    p = Path(path)
    try:
        if p.exists() and p.stat().st_size > 0:
            return True
    except OSError:
        pass
    if not enabled():
        return False
    rel = _rel(p)
    if rel is None:
        return False
    try:
        with session_scope() as s:
            row = s.get(models.Blob, rel)
            if row is None or not row.data:
                return False
            data = bytes(row.data)
    except Exception:  # noqa: BLE001
        logger.warning("blobstore: could not read %s", rel, exc_info=True)
        return False
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
        tmp.replace(p)
        return True
    except OSError:
        logger.warning("blobstore: could not restore %s", rel, exc_info=True)
        return False


def delete_path(path) -> None:
    if not enabled():
        return
    rel = _rel(Path(path))
    if rel is None:
        return
    try:
        with _lock, session_scope() as s:
            row = s.get(models.Blob, rel)
            if row is not None:
                s.delete(row)
    except Exception:  # noqa: BLE001
        logger.warning("blobstore: could not delete %s", rel, exc_info=True)


def delete_prefix(rel_prefix: str) -> None:
    """Delete every mirrored file under a DATA_DIR-relative prefix (e.g. chapters/12)."""
    if not enabled():
        return
    prefix = rel_prefix.strip("/").replace("\\", "/")
    if not prefix:
        return
    try:
        with _lock, session_scope() as s:
            s.execute(
                delete(models.Blob).where(
                    (models.Blob.path == prefix) | (models.Blob.path.like(f"{prefix}/%"))
                )
            )
    except Exception:  # noqa: BLE001
        logger.warning("blobstore: could not delete prefix %s", rel_prefix, exc_info=True)
