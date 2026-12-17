"""Authentication, registration, credential reset, and user management routes."""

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
from sqlalchemy import func, select

from app.extensions import db_session, transaction_scope
from app.models import Account, InvestmentAsset, Transaction, User
from app.services.auth import (
    admin_required,
    admin_reset_user_password,
    create_user_account,
    get_current_user,
    is_default_credentials_active,
    login_required,
    update_user_credentials,
    verify_user_credentials,
)

login_bp = Blueprint("login", __name__)


def _safe_next_url(raw_next: str | None) -> str:
    if not raw_next:
        return url_for("dashboard.index")
    parsed = urlparse(raw_next)
    if parsed.scheme or parsed.netloc or not raw_next.startswith("/") or raw_next.startswith("//"):
        return url_for("dashboard.index")
    return raw_next


def _sign_in_session(user: User) -> None:
    session.clear()
    session["authenticated"] = True
    session["user_pk"] = user.id
    session["user_id"] = user.user_id
    session["is_admin"] = bool(user.is_admin)


@login_bp.route("/login", methods=["GET", "POST"])
def login_view():
    """Render and process multi-user login."""
    if get_current_user() is not None:
        return redirect(url_for("dashboard.index"))

    next_url = _safe_next_url(request.values.get("next"))
    error: str | None = None
    user_id_input = ""

    if request.method == "POST":
        user_id_input = request.form.get("user_id", "").strip()
        password = request.form.get("password", "")
        db = db_session()
        user = verify_user_credentials(db, user_id_input, password)
        if user is not None:
            _sign_in_session(user)
            flash(f"Signed in as {user.user_id}.", "success")
            return redirect(next_url)

        error = "Invalid User ID or Password."

    return render_template(
        "login.html",
        error=error,
        user_id_input=user_id_input,
        next_url=next_url,
        default_creds_active=is_default_credentials_active(),
    )


@login_bp.route("/register", methods=["GET", "POST"])
def register_view():
    """Allow creating a new Ledgerly user profile with its own User ID and isolated ledger."""
    if get_current_user() is not None:
        return redirect(url_for("dashboard.index"))

    error: str | None = None
    form_data = {"user_id": "", "display_name": ""}

    if request.method == "POST":
        user_id_input = request.form.get("user_id", "").strip()
        display_name_input = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        form_data = {"user_id": user_id_input, "display_name": display_name_input}

        try:
            with transaction_scope() as db:
                new_user = create_user_account(
                    db,
                    user_id=user_id_input,
                    display_name=display_name_input,
                    password=password,
                    confirm_password=confirm_password,
                    is_admin=False,
                )
            _sign_in_session(new_user)
            flash(
                f"Welcome, {new_user.display_name}! Your personal Ledgerly workspace is ready.",
                "success",
            )
            return redirect(url_for("dashboard.index"))
        except ValueError as exc:
            error = str(exc)

    return render_template("register.html", error=error, form_data=form_data)


@login_bp.route("/logout", methods=["POST"])
def logout_view():
    """Clear the user session and redirect to login."""
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("login.login_view"))


@login_bp.route("/account/credentials", methods=["GET", "POST"])
@login_required
def reset_credentials():
    """Allow the signed-in user to change their User ID, Display Name, and Password."""
    user = get_current_user()
    assert user is not None

    error: str | None = None
    user_id_input = user.user_id
    display_name_input = user.display_name

    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        user_id_input = request.form.get("new_user_id", "").strip()
        display_name_input = request.form.get("display_name", "").strip()
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        try:
            with transaction_scope() as db:
                db_user = db.get(User, user.id)
                assert db_user is not None
                updated = update_user_credentials(
                    db,
                    user=db_user,
                    current_password=current_password,
                    new_user_id=user_id_input,
                    display_name=display_name_input if "display_name" in request.form else None,
                    new_password=new_password,
                    confirm_password=confirm_password,
                    env_path=current_app.config["ENV_FILE_PATH"],
                    app=current_app._get_current_object(),
                )
            session["user_id"] = updated.user_id
            if updated.is_admin:
                flash("Administrator User ID and Password updated successfully.", "success")
            else:
                flash("Your User ID and Password were updated successfully.", "success")
            return redirect(url_for("dashboard.index"))
        except ValueError as exc:
            error = str(exc)

    return render_template(
        "account/credentials.html",
        new_user_id=user_id_input,
        display_name=display_name_input,
        is_admin=user.is_admin,
        error=error,
    )


@login_bp.route("/users", methods=["GET", "POST"])
@admin_required
def manage_users():
    """Admin console to view, create, activate/deactivate, and reset passwords for users."""
    current_user = get_current_user()
    assert current_user is not None

    error: str | None = None
    form_data = {"user_id": "", "display_name": "", "is_admin": False}

    if request.method == "POST":
        action = request.form.get("action", "create").strip()

        if action == "create":
            user_id_input = request.form.get("user_id", "").strip()
            display_name_input = request.form.get("display_name", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            make_admin = request.form.get("is_admin") == "1"
            form_data = {
                "user_id": user_id_input,
                "display_name": display_name_input,
                "is_admin": make_admin,
            }
            try:
                with transaction_scope() as db:
                    created = create_user_account(
                        db,
                        user_id=user_id_input,
                        display_name=display_name_input,
                        password=password,
                        confirm_password=confirm_password,
                        is_admin=make_admin,
                    )
                flash(f"User '{created.user_id}' created successfully.", "success")
                return redirect(url_for("login.manage_users"))
            except ValueError as exc:
                error = str(exc)

        elif action == "toggle_active":
            raw_uid = request.form.get("target_user_pk", "").strip()
            if raw_uid.isdigit():
                target_pk = int(raw_uid)
                if target_pk == current_user.id:
                    flash("You cannot deactivate your own active admin account.", "danger")
                else:
                    with transaction_scope() as db:
                        target = db.get(User, target_pk)
                        if target is not None:
                            target.is_active = not target.is_active
                            state = "activated" if target.is_active else "deactivated"
                            flash(f"User '{target.user_id}' {state}.", "info")
            return redirect(url_for("login.manage_users"))

        elif action == "reset_password":
            raw_uid = request.form.get("target_user_pk", "").strip()
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")
            if raw_uid.isdigit():
                try:
                    with transaction_scope() as db:
                        target = admin_reset_user_password(
                            db,
                            target_user_id=int(raw_uid),
                            new_password=new_pw,
                            confirm_password=confirm_pw,
                        )
                    flash(f"Password reset for user '{target.user_id}'.", "success")
                    return redirect(url_for("login.manage_users"))
                except ValueError as exc:
                    error = str(exc)

    db = db_session()
    users = list(db.scalars(select(User).order_by(User.is_admin.desc(), User.id.asc())).all())
    acct_counts = dict(
        db.execute(select(Account.user_id, func.count(Account.id)).group_by(Account.user_id)).all()
    )
    txn_counts = dict(
        db.execute(
            select(Transaction.user_id, func.count(Transaction.id)).group_by(Transaction.user_id)
        ).all()
    )
    asset_counts = dict(
        db.execute(
            select(InvestmentAsset.user_id, func.count(InvestmentAsset.id)).group_by(
                InvestmentAsset.user_id
            )
        ).all()
    )

    user_rows = [
        {
            "user": u,
            "accounts": int(acct_counts.get(u.id, 0)),
            "transactions": int(txn_counts.get(u.id, 0)),
            "assets": int(asset_counts.get(u.id, 0)),
        }
        for u in users
    ]

    return render_template(
        "account/users.html",
        user_rows=user_rows,
        form_data=form_data,
        error=error,
    )
