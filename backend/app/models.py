from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Manga(Base):
    __tablename__ = "manga"

    id = Column(String, primary_key=True)
    title = Column(String, nullable=False)
    title_ar = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    cover_file = Column(String, nullable=True)
    cover_remote = Column(Text, nullable=True)
    year = Column(Integer, nullable=True)
    status = Column(String, nullable=True)
    tags = Column(Text, nullable=True)  # JSON array
    original_language = Column(String, nullable=True)
    source = Column(String, nullable=False, default="mangadex", server_default="mangadex")
    auto_translate = Column(Boolean, default=True, nullable=False)
    added_at = Column(DateTime, default=utcnow, nullable=False)
    watch_started_at = Column(DateTime, default=utcnow, nullable=False)
    last_checked_at = Column(DateTime, nullable=True)
    last_new_chapter_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)

    chapters = relationship("Chapter", back_populates="manga", cascade="all, delete-orphan")


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("manga_id", "number_key", name="uq_chapter_number"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(String, nullable=False, unique=True)
    number = Column(String, nullable=False, default="")
    number_key = Column(String, nullable=False)
    title = Column(String, nullable=True)
    volume = Column(String, nullable=True)
    language = Column(String, nullable=False, default="en")
    is_translated = Column(Boolean, default=False, nullable=False)
    status = Column(String, nullable=False, default="available")
    # available | queued | translating | ready | failed
    pages_count = Column(Integer, default=0, nullable=False)
    source_hash = Column(String, nullable=True)
    source_base_url = Column(Text, nullable=True)
    source_data_kind = Column(String, nullable=True)
    group_name = Column(String, nullable=True)
    publish_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    is_new = Column(Boolean, default=False, nullable=False)
    read = Column(Boolean, default=False, nullable=False)
    last_page = Column(Integer, default=0, nullable=False)
    last_read_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=True)

    manga = relationship("Manga", back_populates="chapters")
    pages = relationship("Page", back_populates="chapter", cascade="all, delete-orphan", order_by="Page.index")


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("chapter_id", "index", name="uq_page_index"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    index = Column(Integer, nullable=False)
    filename = Column(String, nullable=False)
    ar_filename = Column(String, nullable=True)
    error = Column(Text, nullable=True)

    chapter = relationship("Chapter", back_populates="pages")


class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String, nullable=False, default="queued")  # queued | running | done | failed | cancelled
    progress = Column(Integer, nullable=False, default=0)
    priority = Column(Integer, nullable=False, default=0)  # higher runs first (manual requests = 100)
    message = Column(String, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)

    chapter = relationship("Chapter")


class TranslationCache(Base):
    __tablename__ = "translation_cache"

    source_hash = Column(String, primary_key=True)
    source_text = Column(Text, nullable=False)
    translated_text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class Setting(Base):
    __tablename__ = "settings"

    key = Column(String, primary_key=True)
    value = Column(Text, nullable=True)


class GlossaryEntry(Base):
    """Per-manga translation glossary (names, places, special terms)."""

    __tablename__ = "glossary_entries"
    __table_args__ = (UniqueConstraint("manga_id", "source_key", name="uq_glossary_source"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"), nullable=False, index=True)
    source = Column(String, nullable=False)
    source_key = Column(String, nullable=False)  # lowercase source, for uniqueness
    target = Column(String, nullable=False)
    default_translation = Column(String, nullable=True)  # MT output for `source`, used to locate it in sentences
    created_at = Column(DateTime, default=utcnow, nullable=False)


class Notification(Base):
    """Recent events (new chapters, finished translations) shown in the app and pushed to the device."""

    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String, nullable=False)  # new_chapter | translation_done | translation_failed
    title = Column(String, nullable=False)
    body = Column(Text, nullable=False, default="")
    manga_id = Column(String, nullable=True)
    chapter_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    read = Column(Boolean, default=False, nullable=False)


class Blob(Base):
    """File mirror kept in the database so covers/pages survive ephemeral hosts (e.g. Render)."""

    __tablename__ = "blobs"

    path = Column(String, primary_key=True)  # path relative to DATA_DIR, forward slashes
    data = Column(LargeBinary, nullable=False)
    size = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utcnow, nullable=False)
