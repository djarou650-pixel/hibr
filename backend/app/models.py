from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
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
    author = Column(String, nullable=True)
    artist = Column(String, nullable=True)
    tags = Column(Text, nullable=True)  # JSON array
    original_language = Column(String, nullable=True)
    source = Column(String, nullable=False, default="asq", server_default="asq")
    # Catalog-only rows are ingested from source listings to widen
    # discover/search/filters; they have no synced chapters and are
    # excluded from the watcher + legacy-library claim until a reader
    # adds the work (pipeline._add_asq_to_library clears the flag).
    catalog_only = Column(Boolean, default=False, nullable=False, server_default="0")
    latest_chapter_number = Column(String, nullable=True)
    catalog_seen_at = Column(DateTime, nullable=True)
    auto_translate = Column(Boolean, default=False, nullable=False)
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
    language = Column(String, nullable=False, default="ar")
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


class SourceCache(Base):
    """Persistent copy of source payloads (home/search/details/chapters).

    Lets the site keep serving the last good payload when the Arabic source
    is unreachable (stale-if-error) and survive process restarts on
    ephemeral hosts. ``payload`` is JSON; freshness is judged from
    ``fetched_at`` plus the per-kind TTL in ``asq.py``.
    """

    __tablename__ = "source_cache"

    key = Column(String, primary_key=True)  # e.g. "browse:views:18", "manga:<slug>"
    kind = Column(String(32), nullable=False, index=True)  # home|search|details|chapters
    payload = Column(Text, nullable=False)  # JSON
    fetched_at = Column(DateTime, default=utcnow, nullable=False, index=True)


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
    # Per-account notifications; NULL = legacy/global event (pre-accounts).
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    dedupe_key = Column(String, nullable=True, index=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    read = Column(Boolean, default=False, nullable=False)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(40), nullable=False, unique=True, index=True)
    password_hash = Column(Text, nullable=False)  # pbkdf2 record, never plaintext
    email = Column(String(254), nullable=True, unique=True, index=True)
    email_verified = Column(Boolean, default=False, nullable=False, server_default="0")
    avatar_file = Column(String, nullable=True)
    notify_email = Column(Boolean, default=True, nullable=False, server_default="1")
    # Moderation: banned accounts cannot log in or comment; their sessions
    # are revoked on ban (see auth.is_admin / admin endpoints in main.py).
    is_banned = Column(Boolean, default=False, nullable=False, server_default="0")
    banned_at = Column(DateTime, nullable=True)
    ban_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    last_login_at = Column(DateTime, nullable=True)


class UserSession(Base):
    """Bearer session; only the SHA-256 hash of the token is stored."""

    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)


class UserManga(Base):
    """One reader's library entry for a (shared, cached) manga row."""

    __tablename__ = "user_manga"
    __table_args__ = (UniqueConstraint("user_id", "manga_id", name="uq_user_manga"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"), nullable=False, index=True)
    # reading | completed | plan_to_read
    status = Column(String(20), nullable=False, default="reading", server_default="reading")
    favorite = Column(Boolean, default=False, nullable=False)
    added_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)


class UserProgress(Base):
    """Per-account chapter progress (the Chapter.read/last_page columns are legacy)."""

    __tablename__ = "user_progress"
    __table_args__ = (UniqueConstraint("user_id", "chapter_id", name="uq_user_progress"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    manga_id = Column(String, nullable=False, index=True)
    read = Column(Boolean, default=False, nullable=False)
    last_page = Column(Integer, default=0, nullable=False)
    last_read_at = Column(DateTime, nullable=True)


class Blob(Base):
    """File mirror kept in the database so covers/pages survive ephemeral hosts (e.g. Render)."""

    __tablename__ = "blobs"

    path = Column(String, primary_key=True)  # path relative to DATA_DIR, forward slashes
    data = Column(LargeBinary, nullable=False)
    size = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=utcnow, nullable=False)


class EmailCode(Base):
    """Hashed 6-digit email verification code (never stored in plaintext)."""

    __tablename__ = "email_codes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String(254), nullable=False)
    code_hash = Column(String(64), nullable=False)
    purpose = Column(String(20), nullable=False, default="verify_email")
    attempts = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    last_sent_at = Column(DateTime, default=utcnow, nullable=False)
    consumed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)


class Comment(Base):
    """Reader comment on a manga (optionally on one chapter)."""

    __tablename__ = "comments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=True, index=True)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False, index=True)


class CommentReport(Base):
    """One reader's report of a comment, for admin moderation.

    At most one report per (comment, reporter). Deleting the comment
    cascades to its reports, so resolved-by-deletion reports disappear
    from the pending queue together with the comment.
    """

    __tablename__ = "comment_reports"
    __table_args__ = (
        UniqueConstraint("comment_id", "reporter_id", name="uq_comment_reporter"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    comment_id = Column(Integer, ForeignKey("comments.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    reporter_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    reason = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="pending",
                    server_default="pending")  # pending | dismissed
    created_at = Column(DateTime, default=utcnow, nullable=False, index=True)
    resolved_at = Column(DateTime, nullable=True)
    resolved_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"),
                            nullable=True)
    resolution = Column(String(20), nullable=True)  # dismissed | deleted_comment


class MangaView(Base):
    """Aggregate daily view counter for one manga (rankings).

    One row per (manga, UTC day); incremented on manga detail views.
    No per-user/IP tracking is stored — just the daily total, which
    keeps the table tiny and the privacy story simple.
    """

    __tablename__ = "manga_views"
    __table_args__ = (UniqueConstraint("manga_id", "day", name="uq_manga_view_day"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"),
                      nullable=False, index=True)
    day = Column(Date, nullable=False, index=True)
    count = Column(Integer, nullable=False, default=0, server_default="0")


class PushSubscription(Base):
    """One browser/device Web Push subscription for a reader account.

    ``endpoint`` is the push service URL handed out by the browser; it is
    unique across accounts (re-subscribing the same device reassigns the
    row to whoever is signed in). ``p256dh``/``auth`` are the subscription
    keys (base64url, as the browser reports them) used to encrypt payloads.
    Dead subscriptions (push service answers 404/410) are deleted by
    ``push.send_push_to_user``.
    """

    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    endpoint = Column(Text, nullable=False, unique=True)
    p256dh = Column(String(255), nullable=False)
    auth = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    last_seen_at = Column(DateTime, default=utcnow, nullable=False)


class Rating(Base):
    """One reader's 1-5 star rating of a manga (unique per reader+manga)."""

    __tablename__ = "ratings"
    __table_args__ = (UniqueConstraint("user_id", "manga_id", name="uq_rating_user_manga"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"),
                      nullable=False, index=True)
    score = Column(Integer, nullable=False)  # 1..5, validated in main.py
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)


class ReadingList(Base):
    """A reader's custom list of works, shareable by an unguessable token.

    Public lists are viewable by anyone with the share link
    (#/list/<share_token>); private lists only by their owner.
    """

    __tablename__ = "reading_lists"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    title = Column(String(80), nullable=False)
    description = Column(Text, nullable=True)
    is_public = Column(Boolean, default=True, nullable=False, server_default="1")
    share_token = Column(String(48), nullable=False, unique=True, index=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)


class ReadingListItem(Base):
    """One work inside a reading list (unique per list+manga)."""

    __tablename__ = "reading_list_items"
    __table_args__ = (UniqueConstraint("list_id", "manga_id",
                                       name="uq_reading_list_item"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    list_id = Column(Integer, ForeignKey("reading_lists.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    manga_id = Column(String, ForeignKey("manga.id", ondelete="CASCADE"),
                      nullable=False, index=True)
    added_at = Column(DateTime, default=utcnow, nullable=False)
