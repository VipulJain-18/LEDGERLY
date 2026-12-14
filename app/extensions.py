"""Shared Flask extensions, SQLite PRAGMA setup, and session transaction helpers."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from flask import Flask
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

csrf = CSRFProtect()


class Base(DeclarativeBase):
    """SQLAlchemy 2.x declarative base for all Ledgerly ORM models."""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] = sessionmaker(
    autoflush=False,
    expire_on_commit=False,
    future=True,
)
db_session: scoped_session[Session] = scoped_session(_session_factory)


def _configure_sqlite_connection(dbapi_connection: object, _connection_record: object) -> None:
    """Apply required SQLite PRAGMAs on every connection."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA busy_timeout = 5000")
        cursor.close()


def init_db(app: Flask) -> Engine:
    """Initialize SQLAlchemy engine, PRAGMA hooks, and scoped session for the Flask app."""
    global _engine

    db_session.remove()
    db_uri = app.config["SQLALCHEMY_DATABASE_URI"]
    connect_args: dict = {"check_same_thread": False}
    engine_kwargs: dict = {"future": True, "connect_args": connect_args}

    if db_uri == "sqlite:///:memory:":
        engine_kwargs["poolclass"] = StaticPool

    _engine = create_engine(db_uri, **engine_kwargs)
    event.listen(_engine, "connect", _configure_sqlite_connection)

    _session_factory.configure(bind=_engine)

    @app.teardown_appcontext
    def remove_session(exception: BaseException | None = None) -> None:
        db_session.remove()

    return _engine


def ensure_schema(engine: Engine, schema_path: Path | None = None) -> None:
    """Create tables and default settings from schema.sql if present, else ORM metadata."""
    import app.models  # noqa: F401 - ensures models are registered

    if schema_path is not None and schema_path.exists():
        raw_sql = schema_path.read_text(encoding="utf-8")
        raw_conn = engine.raw_connection()
        try:
            raw_conn.executescript(raw_sql)
            raw_conn.commit()
        finally:
            raw_conn.close()
    else:
        Base.metadata.create_all(bind=engine)


def get_engine() -> Engine:
    """Return the active SQLAlchemy engine."""
    if _engine is None:
        raise RuntimeError("Database engine is not initialized.")
    return _engine


@contextmanager
def transaction_scope() -> Iterator[Session]:
    """Provide an atomic transactional scope around database operations."""
    session = db_session()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
