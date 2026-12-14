"""Administrator access gate and session protection helpers."""

from __future__ import annotations

import hmac
from functools import wraps
from typing import Callable, TypeVar

from flask import Flask, current_app, redirect, request, session, url_for

F = TypeVar("F", bound=Callable)


def verify_admin_credentials(
    user_id: str,
    password: str,
    expected_user_id: str,
    expected_password: str,
) -> bool:
    """Compare submitted administrator credentials using constant-time comparison."""
    user_ok = hmac.compare_digest(user_id.strip(), expected_user_id)
    pass_ok = hmac.compare_digest(password, expected_password)
    return user_ok and pass_ok


def is_default_credentials_active(app: Flask | None = None) -> bool:
    """Return True if the convenience Admin/Admin credentials are still active."""
    target = app or current_app
    return (
        target.config.get("ADMIN_USER_ID") == "Admin"
        and target.config.get("ADMIN_PASSWORD") == "Admin"
    )


def login_required(view_func: F) -> F:
    """Require an authenticated administrator session on protected routes."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if session.get("authenticated") is not True:
            next_url = request.full_path if request.query_string else request.path
            return redirect(url_for("login.login_view", next=next_url))
        return view_func(*args, **kwargs)

    return wrapped  # type: ignore[return-value]
