"""Transaction ledger routes: search/filter, create, edit, and confirmed delete."""

from __future__ import annotations

from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.extensions import db_session, transaction_scope
from app.models import (
    INVESTMENT_ACTIVITY_TYPES,
    PAYMENT_MODE_LABELS,
    PAYMENT_MODES,
    TRANSACTION_TYPES,
    Account,
    Category,
    InvestmentAsset,
    InvestmentTransaction,
    Transaction,
)
from app.services.auth import get_current_user, login_required
from app.services.ledger import (
    TransactionFilter,
    ValidationError,
    create_transaction,
    delete_transaction,
    list_transactions,
    update_transaction,
)
from app.services.money import paise_to_rupees, rupees_to_paise

transactions_bp = Blueprint("transactions", __name__, url_prefix="/transactions")


def _parse_int_arg(raw: str | None) -> int | None:
    cleaned = (raw or "").strip()
    return int(cleaned) if cleaned.isdigit() else None


def extract_transaction_filter(user_id: int | None = None) -> TransactionFilter:
    """Extract normalized TransactionFilter from GET query parameters."""
    return TransactionFilter(
        start_date=request.args.get("start_date", "").strip() or None,
        end_date=request.args.get("end_date", "").strip() or None,
        transaction_type=request.args.get("transaction_type", "").strip() or None,
        account_id=_parse_int_arg(request.args.get("account_id")),
        category_id=_parse_int_arg(request.args.get("category_id")),
        payment_mode=request.args.get("payment_mode", "").strip() or None,
        search=request.args.get("search", "").strip() or None,
        user_id=user_id,
    )


def _load_form_lookups(session, user_id: int):
    accounts = list(
        session.scalars(
            select(Account)
            .where(Account.user_id == user_id)
            .order_by(Account.is_active.desc(), Account.name)
        ).all()
    )
    categories = list(
        session.scalars(
            select(Category)
            .options(joinedload(Category.parent))
            .where(Category.user_id == user_id, Category.is_active.is_(True))
            .order_by(Category.category_type, Category.name)
        ).all()
    )
    assets = list(
        session.scalars(
            select(InvestmentAsset)
            .where(InvestmentAsset.user_id == user_id, InvestmentAsset.is_active.is_(True))
            .order_by(InvestmentAsset.name)
        ).all()
    )
    return accounts, categories, assets


@transactions_bp.route("")
@login_required
def list_view():
    """Render filtered and paginated ledger transactions."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    filters = extract_transaction_filter(user_id=uid)
    page = _parse_int_arg(request.args.get("page")) or 1
    result = list_transactions(session, filters, page=page, per_page=25, user_id=uid)
    accounts, categories, _ = _load_form_lookups(session, uid)

    return render_template(
        "transactions/list.html",
        result=result,
        filters=filters,
        accounts=accounts,
        categories=categories,
        transaction_types=TRANSACTION_TYPES,
        payment_modes=PAYMENT_MODES,
        payment_mode_labels=PAYMENT_MODE_LABELS,
    )


def _parse_transaction_form(form) -> dict:
    amount_paise = rupees_to_paise(form.get("amount", ""))
    unit_price_raw = form.get("investment_unit_price", "").strip()
    charges_raw = form.get("investment_charges", "").strip()
    unit_price_paise = rupees_to_paise(unit_price_raw, allow_zero=True) if unit_price_raw else 0
    charges_paise = rupees_to_paise(charges_raw, allow_zero=True) if charges_raw else 0

    return {
        "transaction_date": form.get("transaction_date", ""),
        "transaction_type": form.get("transaction_type", "EXPENSE"),
        "amount_paise": amount_paise,
        "account_id": _parse_int_arg(form.get("account_id")),
        "destination_account_id": _parse_int_arg(form.get("destination_account_id")),
        "category_id": _parse_int_arg(form.get("category_id")),
        "payment_mode": form.get("payment_mode", "OTHER"),
        "description": form.get("description", ""),
        "sub_category_text": form.get("sub_category_text", ""),
        "is_recurring": form.get("is_recurring") == "1",
        "notes": form.get("notes", ""),
        "investment_asset_id": _parse_int_arg(form.get("investment_asset_id")),
        "investment_activity_type": form.get("investment_activity_type", "BUY"),
        "investment_units": form.get("investment_units", "0") or "0",
        "investment_unit_price_paise": unit_price_paise,
        "investment_charges_paise": charges_paise,
    }


@transactions_bp.route("/new", methods=["GET", "POST"])
@login_required
def new_transaction():
    """Create a new transaction."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    accounts, categories, assets = _load_form_lookups(session, uid)
    error: str | None = None

    form_data = {
        "transaction_date": date.today().isoformat(),
        "transaction_type": request.args.get("type", "EXPENSE"),
        "amount": "",
        "account_id": request.args.get("account_id", ""),
        "destination_account_id": "",
        "category_id": "",
        "payment_mode": "UPI",
        "description": "",
        "sub_category_text": "",
        "is_recurring": False,
        "notes": "",
        "investment_asset_id": "",
        "investment_activity_type": "BUY",
        "investment_units": "0",
        "investment_unit_price": "0.00",
        "investment_charges": "0.00",
    }

    if request.method == "POST":
        form_data = {
            "transaction_date": request.form.get("transaction_date", ""),
            "transaction_type": request.form.get("transaction_type", "EXPENSE"),
            "amount": request.form.get("amount", ""),
            "account_id": request.form.get("account_id", ""),
            "destination_account_id": request.form.get("destination_account_id", ""),
            "category_id": request.form.get("category_id", ""),
            "payment_mode": request.form.get("payment_mode", "OTHER"),
            "description": request.form.get("description", ""),
            "sub_category_text": request.form.get("sub_category_text", ""),
            "is_recurring": request.form.get("is_recurring") == "1",
            "notes": request.form.get("notes", ""),
            "investment_asset_id": request.form.get("investment_asset_id", ""),
            "investment_activity_type": request.form.get("investment_activity_type", "BUY"),
            "investment_units": request.form.get("investment_units", "0"),
            "investment_unit_price": request.form.get("investment_unit_price", "0.00"),
            "investment_charges": request.form.get("investment_charges", "0.00"),
        }
        try:
            parsed = _parse_transaction_form(request.form)
            if parsed["account_id"] is None:
                raise ValidationError("Please select an account.")
            with transaction_scope() as tx_session:
                create_transaction(tx_session, user_id=uid, **parsed)
            flash("Transaction recorded.", "success")
            return redirect(url_for("transactions.list_view"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "transactions/form.html",
        mode="create",
        txn=None,
        form_data=form_data,
        accounts=accounts,
        categories=categories,
        assets=assets,
        transaction_types=TRANSACTION_TYPES,
        payment_modes=PAYMENT_MODES,
        payment_mode_labels=PAYMENT_MODE_LABELS,
        activity_types=INVESTMENT_ACTIVITY_TYPES,
        error=error,
    )


@transactions_bp.route("/<int:txn_id>/edit", methods=["GET", "POST"])
@login_required
def edit_transaction(txn_id: int):
    """Edit an existing transaction."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    txn = session.scalar(
        select(Transaction)
        .options(
            joinedload(Transaction.investment_detail),
        )
        .where(Transaction.id == txn_id, Transaction.user_id == uid)
    )
    if txn is None:
        abort(404)

    accounts, categories, assets = _load_form_lookups(session, uid)
    error: str | None = None
    inv = txn.investment_detail

    form_data = {
        "transaction_date": txn.transaction_date,
        "transaction_type": txn.transaction_type,
        "amount": paise_to_rupees(txn.amount_paise),
        "account_id": str(txn.account_id),
        "destination_account_id": str(txn.destination_account_id or ""),
        "category_id": str(txn.category_id or ""),
        "payment_mode": txn.payment_mode,
        "description": txn.description or "",
        "sub_category_text": txn.sub_category_text or "",
        "is_recurring": txn.is_recurring,
        "notes": txn.notes or "",
        "investment_asset_id": str(inv.investment_asset_id) if inv else "",
        "investment_activity_type": inv.activity_type if inv else "BUY",
        "investment_units": inv.units if inv else "0",
        "investment_unit_price": paise_to_rupees(inv.unit_price_paise) if inv else "0.00",
        "investment_charges": paise_to_rupees(inv.charges_paise) if inv else "0.00",
    }

    if request.method == "POST":
        form_data = {
            "transaction_date": request.form.get("transaction_date", ""),
            "transaction_type": request.form.get("transaction_type", txn.transaction_type),
            "amount": request.form.get("amount", ""),
            "account_id": request.form.get("account_id", ""),
            "destination_account_id": request.form.get("destination_account_id", ""),
            "category_id": request.form.get("category_id", ""),
            "payment_mode": request.form.get("payment_mode", "OTHER"),
            "description": request.form.get("description", ""),
            "sub_category_text": request.form.get("sub_category_text", ""),
            "is_recurring": request.form.get("is_recurring") == "1",
            "notes": request.form.get("notes", ""),
            "investment_asset_id": request.form.get("investment_asset_id", ""),
            "investment_activity_type": request.form.get("investment_activity_type", "BUY"),
            "investment_units": request.form.get("investment_units", "0"),
            "investment_unit_price": request.form.get("investment_unit_price", "0.00"),
            "investment_charges": request.form.get("investment_charges", "0.00"),
        }
        try:
            parsed = _parse_transaction_form(request.form)
            if parsed["account_id"] is None:
                raise ValidationError("Please select an account.")
            with transaction_scope() as tx_session:
                update_transaction(tx_session, txn_id, user_id=uid, **parsed)
            flash("Transaction updated.", "success")
            return redirect(url_for("transactions.list_view"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "transactions/form.html",
        mode="edit",
        txn=txn,
        form_data=form_data,
        accounts=accounts,
        categories=categories,
        assets=assets,
        transaction_types=TRANSACTION_TYPES,
        payment_modes=PAYMENT_MODES,
        payment_mode_labels=PAYMENT_MODE_LABELS,
        activity_types=INVESTMENT_ACTIVITY_TYPES,
        error=error,
    )


@transactions_bp.route("/<int:txn_id>/delete", methods=["GET", "POST"])
@login_required
def delete_transaction_view(txn_id: int):
    """Require explicit confirmation before deleting a transaction (no-JS flow)."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    txn = session.scalar(
        select(Transaction)
        .options(
            joinedload(Transaction.account),
            joinedload(Transaction.destination_account),
            joinedload(Transaction.category),
        )
        .where(Transaction.id == txn_id, Transaction.user_id == uid)
    )
    if txn is None:
        abort(404)

    if request.method == "POST":
        with transaction_scope() as tx_session:
            delete_transaction(tx_session, txn_id, user_id=uid)
        flash("Transaction deleted.", "info")
        return redirect(url_for("transactions.list_view"))

    return render_template("transactions/confirm_delete.html", txn=txn)
