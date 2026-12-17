"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_sqlite_uri(base_dir: Path) -> str:
    explicit_uri = os.getenv("DATABASE_URL", "").strip()
    if explicit_uri:
        return explicit_uri

    raw_path = os.getenv("DATABASE_PATH", "instance/ledgerly.db").strip()
    db_path = Path(raw_path)
    if not db_path.is_absolute():
        db_path = base_dir / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{db_path.as_posix()}"


class Config:
    """Base configuration for Ledgerly."""

    SECRET_KEY: str = os.getenv("SECRET_KEY", "dev-insecure-change-me-ledgerly-key")
    SQLALCHEMY_DATABASE_URI: str = _resolve_sqlite_uri(BASE_DIR)

    # Administrator access gate (configurable via environment variables)
    ADMIN_USER_ID: str = os.getenv("ADMIN_USER_ID", "Admin")
    ADMIN_PASSWORD: str = os.getenv("ADMIN_PASSWORD", "Admin")

    # Session & CSRF security settings
    WTF_CSRF_ENABLED: bool = True
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = _as_bool(os.getenv("SESSION_COOKIE_SECURE"), default=False)

    # File upload limits (10 MB max for CSV/XLSX imports)
    MAX_CONTENT_LENGTH: int = 10 * 1024 * 1024

    # Paths
    ENV_FILE_PATH: Path = BASE_DIR / ".env"
    SCHEMA_PATH: Path = BASE_DIR / "database" / "schema.sql"
    CHARTS_DIR: Path = BASE_DIR / "app" / "static" / "charts"
    INSTANCE_DIR: Path = BASE_DIR / "instance"


class TestConfig(Config):
    """Configuration overrides for automated tests."""

    TESTING: bool = True
    WTF_CSRF_ENABLED: bool = False
    SECRET_KEY: str = "test-secret-key"
    ADMIN_USER_ID: str = "Admin"
    ADMIN_PASSWORD: str = "Admin"
    SQLALCHEMY_DATABASE_URI: str = "sqlite:///:memory:"
