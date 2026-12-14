"""Authentication routes for the single-administrator access gate."""

from __future__ import annotations

from urllib.parse import urlparse

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from app.services.auth import is_default_credentials_active, verify_admin_credentials

login_bp = Blueprint("login", __name__)


def _safe_next_url(raw_next: str | None) -> str:
    if not raw_next:
        return url_for("dashboard.index")
    parsed = urlparse(raw_next)
    if parsed.scheme or parsed.netloc or not raw_next.startswith("/") or raw_next.startswith("//"):
        return url_for("dashboard.index")
    return raw_next


@login_bp.route("/login", methods=["GET", "POST"])
def login_view():
    """Render and process the single-administrator login gate."""
    if session.get("authenticated") is True:
        return redirect(url_for("dashboard.index"))

    next_url = _safe_next_url(request.values.get("next"))
    error: str | None = None

    if request.method == "POST":
        user_id = request.form.get("user_id", "")
        password = request.form.get("password", "")
        expected_user = current_app.config["ADMIN_USER_ID"]
        expected_pass = current_app.config["ADMIN_PASSWORD"]

        if verify_admin_credentials(user_id, password, expected_user, expected_pass):
            session.clear()
            session["authenticated"] = True
            session["user_id"] = expected_user
            flash("Signed in to Ledgerly.", "success")
            return redirect(next_url)

        error = "Invalid User ID or Password."

    return render_template(
        "login.html",
        error=error,
        next_url=next_url,
        default_creds_active=is_default_credentials_active(),
    )


@login_bp.route("/logout", methods=["POST"])
def logout_view():
    """Clear the administrator session and redirect to login."""
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("login.login_view"))
