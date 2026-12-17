"""Multi-user authentication, registration, session protection, and credential helpers."""

from __future__ import annotations

import hmac
import os
import secrets
from functools import wraps
from pathlib import Path
from typing import Callable, TypeVar

from flask import Flask, abort, current_app, g, redirect, request, session, url_for
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db_session
from app.models import User
from app.services.seed import seed_user_defaults

F = TypeVar("F", bound=Callable)

DEFAULT_DEV_SECRET = "dev-insecure-change-me-ledgerly-key"


def verify_admin_credentials(
    user_id: str,
    password: str,
    expected_user_id: str,
    expected_password: str,
) -> bool:
    """Compare submitted credentials using constant-time comparison."""
    user_ok = hmac.compare_digest(user_id.strip(), expected_user_id)
    pass_ok = hmac.compare_digest(password, expected_password)
    return user_ok and pass_ok


def verify_user_credentials(db: Session, user_id: str, password: str) -> User | None:
    """Verify a user's User ID and password against the users table."""
    clean_uid = (user_id or "").strip()
    if not clean_uid or not password:
        return None
    user = db.scalar(select(User).where(func.lower(User.user_id) == clean_uid.lower()))
    if user is None or not user.is_active:
        return None
    if not check_password_hash(user.password_hash, password):
        return None
    return user


def is_default_credentials_active(app: Flask | None = None) -> bool:
    """Return True if the convenience Admin/Admin credentials are still active."""
    target = app or current_app
    try:
        db = db_session()
        admin = db.scalar(
            select(User).where(User.is_admin.is_(True), func.lower(User.user_id) == "admin")
        )
        if admin is not None:
            return check_password_hash(admin.password_hash, "Admin")
        any_user = db.scalar(select(User.id).limit(1))
        if any_user is not None:
            return False
    except Exception:
        pass
    return (
        target.config.get("ADMIN_USER_ID") == "Admin"
        and target.config.get("ADMIN_PASSWORD") == "Admin"
    )


def get_current_user() -> User | None:
    """Return the authenticated User for the current request, if any."""
    cached = getattr(g, "current_user", None)
    if cached is not None:
        return cached
    if session.get("authenticated") is not True:
        return None
    user_pk = session.get("user_pk")
    if not isinstance(user_pk, int):
        return None
    user = db_session().get(User, user_pk)
    if user is None or not user.is_active:
        return None
    g.current_user = user
    return user


def login_required(view_func: F) -> F:
    """Require an authenticated active user session on protected routes."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None:
            session.clear()
            next_url = request.full_path if request.query_string else request.path
            return redirect(url_for("login.login_view", next=next_url))
        session["user_id"] = user.user_id
        session["is_admin"] = bool(user.is_admin)
        return view_func(*args, **kwargs)

    return wrapped  # type: ignore[return-value]


def admin_required(view_func: F) -> F:
    """Require an authenticated administrator session."""

    @wraps(view_func)
    @login_required
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None or not user.is_admin:
            abort(403)
        return view_func(*args, **kwargs)

    return wrapped  # type: ignore[return-value]


def _format_env_value(value: str) -> str:
    """Safely format a value for .env storage."""
    if any(ch in value for ch in (" ", "#", '"', "'", "$", "\\")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _upsert_env_vars(env_path: Path, updates: dict[str, str]) -> None:
    """Update or append key=value entries in a .env file while preserving other lines."""
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            new_lines.append(f"{key}={_format_env_value(remaining.pop(key))}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={_format_env_value(val)}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _validate_user_id(raw_user_id: str, label: str = "User ID") -> str:
    clean_user = (raw_user_id or "").strip()
    if len(clean_user) < 3 or len(clean_user) > 64:
        raise ValueError(f"{label} must be between 3 and 64 characters.")
    if any(ord(ch) < 32 for ch in clean_user):
        raise ValueError(f"{label} contains invalid control characters.")
    return clean_user


def _validate_password_pair(password: str, confirm_password: str, label: str = "Password") -> str:
    if len(password) < 4 or len(password) > 128:
        raise ValueError(f"{label} must be between 4 and 128 characters.")
    if any(ord(ch) < 32 for ch in password):
        raise ValueError(f"{label} contains invalid control characters.")
    if not hmac.compare_digest(password, confirm_password):
        raise ValueError(f"{label} and confirmation do not match.")
    return password


def create_user_account(
    db: Session,
    *,
    user_id: str,
    password: str,
    confirm_password: str,
    display_name: str = "",
    is_admin: bool = False,
) -> User:
    """Create a new user account and seed its default categories and settings."""
    clean_uid = _validate_user_id(user_id, "User ID")
    valid_pw = _validate_password_pair(password, confirm_password, "Password")

    existing = db.scalar(select(User).where(func.lower(User.user_id) == clean_uid.lower()))
    if existing is not None:
        raise ValueError(f"User ID '{clean_uid}' is already taken.")

    clean_display = (display_name or "").strip() or clean_uid
    user = User(
        user_id=clean_uid,
        display_name=clean_display,
        password_hash=generate_password_hash(valid_pw),
        is_admin=bool(is_admin),
        is_active=True,
    )
    db.add(user)
    db.flush()
    seed_user_defaults(db, user.id)
    db.flush()
    return user


def update_user_credentials(
    db: Session,
    *,
    user: User,
    current_password: str,
    new_user_id: str,
    new_password: str,
    confirm_password: str,
    display_name: str | None = None,
    env_path: Path | None = None,
    app: Flask | None = None,
) -> User:
    """Validate current password, update User ID / password in DB, and sync .env for admin."""
    if not check_password_hash(user.password_hash, current_password):
        raise ValueError("Current password is incorrect.")

    clean_user = _validate_user_id(new_user_id, "New User ID")
    valid_pw = _validate_password_pair(new_password, confirm_password, "New password")

    duplicate = db.scalar(
        select(User).where(func.lower(User.user_id) == clean_user.lower(), User.id != user.id)
    )
    if duplicate is not None:
        raise ValueError(f"User ID '{clean_user}' is already in use by another user.")

    user.user_id = clean_user
    if display_name is not None:
        user.display_name = display_name.strip() or clean_user
    user.password_hash = generate_password_hash(valid_pw)
    db.flush()

    if user.is_admin and env_path is not None and app is not None:
        updates = {
            "ADMIN_USER_ID": clean_user,
            "ADMIN_PASSWORD": valid_pw,
        }
        if app.config.get("SECRET_KEY") in (
            DEFAULT_DEV_SECRET,
            "change-this-to-a-long-random-secret-key",
        ):
            new_secret = secrets.token_urlsafe(32)
            updates["SECRET_KEY"] = new_secret
            app.config["SECRET_KEY"] = new_secret
            os.environ["SECRET_KEY"] = new_secret

        _upsert_env_vars(env_path, updates)
        app.config["ADMIN_USER_ID"] = clean_user
        app.config["ADMIN_PASSWORD"] = valid_pw
        os.environ["ADMIN_USER_ID"] = clean_user
        os.environ["ADMIN_PASSWORD"] = valid_pw

    return user


def admin_reset_user_password(
    db: Session,
    *,
    target_user_id: int,
    new_password: str,
    confirm_password: str,
) -> User:
    """Allow an administrator to reset a user's password."""
    target = db.get(User, target_user_id)
    if target is None:
        raise ValueError("User not found.")
    valid_pw = _validate_password_pair(new_password, confirm_password, "New password")
    target.password_hash = generate_password_hash(valid_pw)
    db.flush()
    return target
