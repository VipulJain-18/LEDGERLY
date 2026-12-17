"""Account management routes."""

from __future__ import annotations

from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import select

from app.extensions import db_session, transaction_scope
from app.models import ACCOUNT_TYPE_LABELS, ACCOUNT_TYPES, Account
from app.services.auth import get_current_user, login_required
from app.services.balances import compute_account_balances
from app.services.ledger import ValidationError, create_account, update_account
from app.services.money import paise_to_rupees, rupees_to_paise

accounts_bp = Blueprint("accounts", __name__, url_prefix="/accounts")


@accounts_bp.route("")
@login_required
def list_accounts():
    """List accounts with computed balances and optional account-type filter."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    filter_type = request.args.get("account_type", "").strip()
    show_inactive = request.args.get("show_inactive", "") == "1"

    all_balances = compute_account_balances(
        session, include_inactive=show_inactive, user_id=uid
    )
    if filter_type in ACCOUNT_TYPES:
        filtered = [b for b in all_balances if b.account.account_type == filter_type]
    else:
        filtered = all_balances
        filter_type = ""

    return render_template(
        "accounts/list.html",
        balances=filtered,
        filter_type=filter_type,
        show_inactive=show_inactive,
        account_types=ACCOUNT_TYPES,
        account_type_labels=ACCOUNT_TYPE_LABELS,
    )


@accounts_bp.route("/new", methods=["GET", "POST"])
@login_required
def new_account():
    """Create a new INR account."""
    error: str | None = None
    form_data = {
        "name": "",
        "account_type": "SAVINGS",
        "institution": "",
        "account_number_last4": "",
        "opening_balance": "0.00",
        "opening_balance_date": date.today().isoformat(),
        "notes": "",
        "is_active": True,
    }

    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "account_type": request.form.get("account_type", "SAVINGS"),
            "institution": request.form.get("institution", ""),
            "account_number_last4": request.form.get("account_number_last4", ""),
            "opening_balance": request.form.get("opening_balance", "0"),
            "opening_balance_date": request.form.get("opening_balance_date", ""),
            "notes": request.form.get("notes", ""),
            "is_active": request.form.get("is_active") == "1",
        }
        try:
            allow_neg = form_data["account_type"] != "LIABILITY"
            opening_paise = rupees_to_paise(
                form_data["opening_balance"] or "0",
                allow_zero=True,
                allow_negative=allow_neg,
            )
            with transaction_scope() as session:
                create_account(
                    session,
                    name=form_data["name"],
                    account_type=form_data["account_type"],
                    opening_balance_paise=opening_paise,
                    opening_balance_date=form_data["opening_balance_date"],
                    institution=form_data["institution"],
                    account_number_last4=form_data["account_number_last4"],
                    notes=form_data["notes"],
                    is_active=form_data["is_active"],
                    user_id=get_current_user().id,  # type: ignore[union-attr]
                )
            flash("Account created successfully.", "success")
            return redirect(url_for("accounts.list_accounts"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "accounts/form.html",
        mode="create",
        account=None,
        form_data=form_data,
        account_types=ACCOUNT_TYPES,
        account_type_labels=ACCOUNT_TYPE_LABELS,
        error=error,
    )


@accounts_bp.route("/<int:account_id>/edit", methods=["GET", "POST"])
@login_required
def edit_account(account_id: int):
    """Edit an existing account."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    account = session.scalar(
        select(Account).where(Account.id == account_id, Account.user_id == uid)
    )
    if account is None:
        abort(404)

    error: str | None = None
    form_data = {
        "name": account.name,
        "account_type": account.account_type,
        "institution": account.institution or "",
        "account_number_last4": account.account_number_last4 or "",
        "opening_balance": paise_to_rupees(account.opening_balance_paise),
        "opening_balance_date": account.opening_balance_date,
        "notes": account.notes or "",
        "is_active": account.is_active,
    }

    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "account_type": request.form.get("account_type", account.account_type),
            "institution": request.form.get("institution", ""),
            "account_number_last4": request.form.get("account_number_last4", ""),
            "opening_balance": request.form.get("opening_balance", "0"),
            "opening_balance_date": request.form.get("opening_balance_date", ""),
            "notes": request.form.get("notes", ""),
            "is_active": request.form.get("is_active") == "1",
        }
        try:
            allow_neg = form_data["account_type"] != "LIABILITY"
            opening_paise = rupees_to_paise(
                form_data["opening_balance"] or "0",
                allow_zero=True,
                allow_negative=allow_neg,
            )
            with transaction_scope() as tx_session:
                update_account(
                    tx_session,
                    account_id,
                    name=form_data["name"],
                    account_type=form_data["account_type"],
                    opening_balance_paise=opening_paise,
                    opening_balance_date=form_data["opening_balance_date"],
                    institution=form_data["institution"],
                    account_number_last4=form_data["account_number_last4"],
                    notes=form_data["notes"],
                    is_active=form_data["is_active"],
                    user_id=uid,
                )
            flash("Account updated successfully.", "success")
            return redirect(url_for("accounts.list_accounts"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "accounts/form.html",
        mode="edit",
        account=account,
        form_data=form_data,
        account_types=ACCOUNT_TYPES,
        account_type_labels=ACCOUNT_TYPE_LABELS,
        error=error,
    )
