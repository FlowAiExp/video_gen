"""PostgreSQL 16 SQLAlchemy 2.0 database engine & session management."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Generator

from sqlalchemy import JSON, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

# Native PostgreSQL JSONB in production; automatic JSON fallback in SQLite unit tests.
JsonBType = JSONB().with_variant(JSON(), "sqlite")


class Base(DeclarativeBase):
    pass


def _build_engine():
    settings = get_settings()
    url = settings.DATABASE_URL
    if url.startswith("sqlite"):
        eng = create_engine(
            url,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
            future=True,
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_conn, _conn_record):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.close()

        return eng

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
        pool_recycle=1800,
        future=True,
    )


engine = _build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def reset_engine(database_url: str | None = None) -> None:
    """Re-bind engine (used in tests when overriding DATABASE_URL)."""
    global engine, SessionLocal
    if database_url:
        import os

        os.environ["DATABASE_URL"] = database_url
        from app.core.config import reload_settings

        reload_settings()
    engine.dispose()
    engine = _build_engine()
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db() -> None:
    from sqlalchemy import inspect, text
    from app.models import entities  # noqa: F401

    Base.metadata.create_all(bind=engine)

    # Idempotent zero-downtime column migrations for live PostgreSQL / SQLite upgrades
    insp = inspect(engine)
    json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
    migrations: list[tuple[str, str, str]] = [
        ("assets", "title", "VARCHAR(200) DEFAULT ''"),
        ("assets", "category", "VARCHAR(48) DEFAULT 'general'"),
        ("assets", "tags", f"{json_type} DEFAULT '[]'"),
        ("assets", "source_type", "VARCHAR(24) DEFAULT 'upload'"),
        ("assets", "source_url", "VARCHAR(1024)"),
        ("assets", "storage_backend", "VARCHAR(32) DEFAULT 'local'"),
        ("assets", "storage_bucket", "VARCHAR(180)"),
        ("assets", "storage_url", "VARCHAR(1024)"),
        ("assets", "sync_status", "VARCHAR(24) DEFAULT 'local_only'"),
        ("assets", "width", "INTEGER DEFAULT 0"),
        ("assets", "height", "INTEGER DEFAULT 0"),
        ("assets", "duration_ms", "INTEGER DEFAULT 0"),
        ("assets", "poster_asset_id", "VARCHAR(64)"),
        ("products", "video_asset_ids", f"{json_type} DEFAULT '[]'"),
        ("host_profiles", "image_asset_id", "VARCHAR(64)"),
        ("host_profiles", "voice_asset_id", "VARCHAR(64)"),
        ("location_profiles", "image_asset_id", "VARCHAR(64)"),
    ]
    with engine.begin() as conn:
        for table, col, ddl in migrations:
            existing_cols = {c["name"] for c in insp.get_columns(table)}
            if col not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))

        if engine.dialect.name == "postgresql":
            gin_statements = [
                "CREATE INDEX IF NOT EXISTS ix_task_steps_input_contract_gin ON task_steps USING GIN (input_contract)",
                "CREATE INDEX IF NOT EXISTS ix_task_steps_output_contract_gin ON task_steps USING GIN (output_contract)",
                "CREATE INDEX IF NOT EXISTS ix_tasks_input_snapshot_gin ON tasks USING GIN (input_snapshot)",
                "CREATE INDEX IF NOT EXISTS ix_assets_tags_gin ON assets USING GIN (tags)",
                "CREATE INDEX IF NOT EXISTS ix_assets_category ON assets (category)",
            ]
            for stmt in gin_statements:
                conn.execute(text(stmt))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
