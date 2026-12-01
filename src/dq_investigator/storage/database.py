"""SQLAlchemy 2.0 database engine, session factory, and schema initialization.

Operational application state (investigation runs, evidence snapshots, audit logs,
human approvals, and engineer feedback) is stored here in SQLite (dev) or
PostgreSQL (prod) — strictly isolated from read-only Apache Doris DQ tables.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from dq_investigator.storage.models import Base


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce SQLite foreign key constraints on every connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def create_app_engine(database_url: str) -> Engine:
    """Create a configured SQLAlchemy 2.0 engine for SQLite or PostgreSQL."""
    url = make_url(database_url)
    engine_kwargs: dict[str, Any] = {"future": True, "pool_pre_ping": True}

    if url.get_backend_name() == "sqlite":
        engine_kwargs["connect_args"] = {"check_same_thread": False}
        is_memory = url.database in (None, "", ":memory:")
        if is_memory:
            engine_kwargs["poolclass"] = StaticPool

    engine = create_engine(database_url, **engine_kwargs)

    if url.get_backend_name() == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given SQLAlchemy engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Create all operational application tables if they do not yet exist."""
    Base.metadata.create_all(bind=engine)


def check_database_health(engine: Engine) -> bool:
    """Execute a lightweight connectivity probe against the operational app database."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
