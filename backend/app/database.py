from __future__ import annotations

import logging
from contextlib import contextmanager

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DATABASE_URL, ensure_dirs

logger = logging.getLogger("hibr.database")

ensure_dirs()

IS_SQLITE = DATABASE_URL.startswith("sqlite")


def _normalize_url(url: str) -> str:
    """Accept the plain postgres:// URLs that hosting panels hand out."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


if IS_SQLITE:
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()

else:
    # PostgreSQL (Render Postgres, Neon, Supabase, ...) keeps the library alive
    # across restarts of ephemeral hosts. Requires `psycopg[binary]`.
    engine = create_engine(
        _normalize_url(DATABASE_URL),
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        # Neon pooled endpoint (PgBouncer transaction mode): psycopg must
        # not use prepared statements; keepalives avoid dead idle sockets
        # across the Render->Neon (Singapore) hop.
        connect_args={"prepare_threshold": None, "connect_timeout": 10,
                      "keepalives": 1, "keepalives_idle": 30,
                      "keepalives_interval": 10, "keepalives_count": 3},
        future=True,
    )


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def run_migrations() -> None:
    """Additive, idempotent migrations for columns added after first release."""
    migrations = [
        ("chapters", "last_read_at", "DATETIME"),
        ("jobs", "priority", "INTEGER NOT NULL DEFAULT 0"),
        ("pages", "error", "TEXT"),
        ("manga", "source", "VARCHAR(32) NOT NULL DEFAULT 'asq'"),
        ("users", "email", "VARCHAR(254)"),
        ("users", "email_verified", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("users", "avatar_file", "VARCHAR"),
        ("users", "notify_email", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("notifications", "user_id", "INTEGER"),
        ("notifications", "dedupe_key", "VARCHAR"),
        # Moderation (comment_reports is a new table, made by create_all).
        ("users", "is_banned", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("users", "banned_at", "DATETIME"),
        ("users", "ban_reason", "TEXT"),
        # Metadata enrichment (source_cache is a new table, made by create_all).
        ("manga", "author", "VARCHAR"),
        ("manga", "artist", "VARCHAR"),
        # Catalog warming (listing-ingested rows; see models.Manga).
        ("manga", "catalog_only", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("manga", "latest_chapter_number", "VARCHAR"),
        ("manga", "catalog_seen_at", "DATETIME"),
    ]
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    for table, column, ddl in migrations:
        if table not in tables:
            continue
        cols = {c["name"] for c in inspector.get_columns(table)}
        if column in cols:
            continue
        col_ddl = ddl.replace("DATETIME", "TIMESTAMP") if not IS_SQLITE else (
            ddl.replace("BOOLEAN", "INTEGER").replace("FALSE", "0").replace("TRUE", "1")
        )
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {col_ddl}")
            logger.info("migration: added %s.%s", table, column)
        except Exception:  # noqa: BLE001
            # Another worker may have added it concurrently.
            logger.warning("migration skipped for %s.%s", table, column, exc_info=True)


    # Email verification removed (owner request): existing accounts with an
    # email on file are treated as verified so nobody is blocked or nagged.
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "UPDATE users SET email_verified = TRUE "
                "WHERE email IS NOT NULL AND email_verified = FALSE"
                if not IS_SQLITE else
                "UPDATE users SET email_verified = 1 "
                "WHERE email IS NOT NULL AND email_verified = 0")
    except Exception:  # noqa: BLE001
        logger.warning("migration email_verified backfill skipped", exc_info=True)

    # Unique email + notification dedupe (NULLs stay distinct on both engines).
    # manga_views / ratings are new tables made by create_all (called before
    # run_migrations in the lifespan); these indexes also cover databases
    # where the tables were created without them. Guarded: if a table does
    # not exist yet the statement is skipped and retried next startup.
    for stmt in (
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email ON users (email)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_notif_user_dedupe ON notifications (user_id, dedupe_key)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_manga_view_day ON manga_views (manga_id, day)",
        "CREATE INDEX IF NOT EXISTS ix_manga_views_day ON manga_views (day)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_rating_user_manga ON ratings (user_id, manga_id)",
        "CREATE INDEX IF NOT EXISTS ix_ratings_manga ON ratings (manga_id)",
        # push_subscriptions is a new table made by create_all; these cover
        # databases where it was created without the unique/index columns.
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_push_subscriptions_endpoint ON push_subscriptions (endpoint)",
        "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_user ON push_subscriptions (user_id)",
        # reading_lists / reading_list_items are new tables made by create_all.
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_reading_lists_token ON reading_lists (share_token)",
        "CREATE INDEX IF NOT EXISTS ix_reading_lists_user ON reading_lists (user_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_reading_list_item ON reading_list_items (list_id, manga_id)",
        "CREATE INDEX IF NOT EXISTS ix_reading_list_items_list ON reading_list_items (list_id)",
        "CREATE INDEX IF NOT EXISTS ix_manga_catalog_only ON manga (catalog_only)",
        "CREATE INDEX IF NOT EXISTS ix_manga_last_new_chapter ON manga (last_new_chapter_at)",
    ):
        try:
            with engine.begin() as conn:
                conn.exec_driver_sql(stmt)
        except Exception:  # noqa: BLE001
            logger.warning("migration index skipped: %s", stmt, exc_info=True)


@contextmanager
def session_scope():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def read_session_scope():
    """Read-only session in AUTOCOMMIT mode.

    A normal session_scope() pays BEGIN/COMMIT round-trips even for pure
    reads; across the Render->Neon hop each one can cost hundreds of ms.
    Callers must not write through this session.
    """
    session = SessionLocal()
    try:
        session.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        yield session
    finally:
        session.close()
