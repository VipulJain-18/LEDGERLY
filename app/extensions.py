"""Shared Flask extensions, SQLite PRAGMA setup, and session transaction helpers."""

from __future__ import annotations

import re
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


def _table_exists(cursor: sqlite3.Cursor, table_name: str) -> bool:
    row = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _table_has_column(cursor: sqlite3.Cursor, table_name: str, column_name: str) -> bool:
    rows = cursor.execute(f"PRAGMA table_info({table_name})").fetchall()
    return any(r[1] == column_name for r in rows)


def _migrate_legacy_single_user_db(
    raw_conn: sqlite3.Connection,
    schema_sql: str,
    admin_user_id: str,
    admin_password: str,
) -> None:
    """Migrate a pre-multi-user Ledgerly database to the multi-user schema without losing data."""
    from werkzeug.security import generate_password_hash

    cursor = raw_conn.cursor()
    if not _table_exists(cursor, "accounts") or _table_has_column(cursor, "accounts", "user_id"):
        cursor.close()
        return

    legacy_tables = [
        "valuation_snapshots",
        "investment_transactions",
        "transactions",
        "import_batches",
        "investment_assets",
        "categories",
        "accounts",
        "app_settings",
    ]

    cursor.execute("PRAGMA foreign_keys = OFF")
    cursor.execute("PRAGMA legacy_alter_table = ON")
    cursor.execute("BEGIN")
    try:
        # 1. Create users table and ensure the initial admin user owns legacy records
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL UNIQUE CHECK (length(trim(user_id)) >= 3),
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        existing_admin = cursor.execute(
            "SELECT id FROM users ORDER BY is_admin DESC, id ASC LIMIT 1"
        ).fetchone()
        if existing_admin is not None:
            admin_pk = int(existing_admin[0])
        else:
            clean_uid = (admin_user_id or "Admin").strip() or "Admin"
            pw_hash = generate_password_hash(admin_password or "Admin")
            cursor.execute(
                "INSERT INTO users (user_id, display_name, password_hash, is_admin, is_active) "
                "VALUES (?, ?, ?, 1, 1)",
                (clean_uid, clean_uid, pw_hash),
            )
            admin_pk = int(cursor.lastrowid)

        # 2. Rename legacy tables out of the way and drop old indexes
        present_legacy: list[str] = []
        for tbl in legacy_tables:
            if _table_exists(cursor, tbl):
                cursor.execute(f"ALTER TABLE {tbl} RENAME TO _legacy_{tbl}")
                present_legacy.append(tbl)

        old_indexes = cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (idx_name,) in old_indexes:
            cursor.execute(f'DROP INDEX IF EXISTS "{idx_name}"')

        # 3. Create new multi-user tables from schema.sql (excluding PRAGMAs & comments)
        stripped_sql = re.sub(r"--[^\n]*", "", schema_sql)
        for stmt in stripped_sql.split(";"):
            cleaned = stmt.strip()
            if not cleaned or cleaned.upper().startswith("PRAGMA"):
                continue
            cursor.execute(cleaned)

        # 4. Copy all legacy rows into the new tables assigned to admin_pk
        if "accounts" in present_legacy:
            cursor.execute(
                """
                INSERT INTO accounts (
                    id, user_id, name, account_type, institution, account_number_last4,
                    currency, opening_balance_paise, opening_balance_date, is_active,
                    notes, created_at, updated_at
                )
                SELECT
                    id, ?, name, account_type, institution, account_number_last4,
                    currency, opening_balance_paise, opening_balance_date, is_active,
                    notes, created_at, updated_at
                FROM _legacy_accounts
                """,
                (admin_pk,),
            )
        if "categories" in present_legacy:
            cursor.execute(
                """
                INSERT INTO categories (
                    id, user_id, name, category_type, parent_id, is_active, created_at
                )
                SELECT
                    id, ?, name, category_type, parent_id, is_active, created_at
                FROM _legacy_categories
                """,
                (admin_pk,),
            )
        if "investment_assets" in present_legacy:
            cursor.execute(
                """
                INSERT INTO investment_assets (
                    id, user_id, name, asset_class, symbol_or_identifier,
                    investment_account_id, units, average_cost_paise, current_value_paise,
                    valuation_date, maturity_date, is_active, notes, created_at, updated_at
                )
                SELECT
                    id, ?, name, asset_class, symbol_or_identifier,
                    investment_account_id, units, average_cost_paise, current_value_paise,
                    valuation_date, maturity_date, is_active, notes, created_at, updated_at
                FROM _legacy_investment_assets
                """,
                (admin_pk,),
            )
        if "import_batches" in present_legacy:
            cursor.execute(
                """
                INSERT INTO import_batches (
                    id, user_id, source_filename, source_format, rows_seen, rows_imported,
                    rows_skipped, rows_flagged_duplicate, status, error_summary,
                    created_at, completed_at
                )
                SELECT
                    id, ?, source_filename, source_format, rows_seen, rows_imported,
                    rows_skipped, rows_flagged_duplicate, status, error_summary,
                    created_at, completed_at
                FROM _legacy_import_batches
                """,
                (admin_pk,),
            )
        if "transactions" in present_legacy:
            cursor.execute(
                """
                INSERT INTO transactions (
                    id, user_id, transaction_date, transaction_type, amount_paise,
                    category_id, account_id, destination_account_id, payment_mode,
                    description, sub_category_text, is_recurring, notes,
                    import_batch_id, import_fingerprint, created_at, updated_at
                )
                SELECT
                    id, ?, transaction_date, transaction_type, amount_paise,
                    category_id, account_id, destination_account_id, payment_mode,
                    description, sub_category_text, is_recurring, notes,
                    import_batch_id, import_fingerprint, created_at, updated_at
                FROM _legacy_transactions
                """,
                (admin_pk,),
            )
        if "investment_transactions" in present_legacy:
            cursor.execute(
                """
                INSERT INTO investment_transactions (
                    id, transaction_id, investment_asset_id, activity_type,
                    units, unit_price_paise, charges_paise, created_at
                )
                SELECT
                    id, transaction_id, investment_asset_id, activity_type,
                    units, unit_price_paise, charges_paise, created_at
                FROM _legacy_investment_transactions
                """
            )
        if "valuation_snapshots" in present_legacy:
            cursor.execute(
                """
                INSERT INTO valuation_snapshots (
                    id, investment_asset_id, valuation_date, units,
                    value_paise, source, notes, created_at
                )
                SELECT
                    id, investment_asset_id, valuation_date, units,
                    value_paise, source, notes, created_at
                FROM _legacy_valuation_snapshots
                """
            )
        if "app_settings" in present_legacy:
            cursor.execute(
                """
                INSERT INTO app_settings (user_id, setting_key, setting_value, updated_at)
                SELECT ?, setting_key, setting_value, updated_at
                FROM _legacy_app_settings
                """,
                (admin_pk,),
            )

        # 5. Drop temporary legacy tables
        for tbl in present_legacy:
            cursor.execute(f"DROP TABLE _legacy_{tbl}")

        cursor.execute("COMMIT")
    except Exception:
        cursor.execute("ROLLBACK")
        raise
    finally:
        cursor.execute("PRAGMA legacy_alter_table = OFF")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.close()


def ensure_schema(
    engine: Engine,
    schema_path: Path | None = None,
    *,
    admin_user_id: str = "Admin",
    admin_password: str = "Admin",
) -> None:
    """Create tables and default settings from schema.sql if present, else ORM metadata."""
    import app.models  # noqa: F401 - ensures models are registered

    if schema_path is not None and schema_path.exists():
        raw_sql = schema_path.read_text(encoding="utf-8")
        raw_conn = engine.raw_connection()
        try:
            _migrate_legacy_single_user_db(raw_conn, raw_sql, admin_user_id, admin_password)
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
