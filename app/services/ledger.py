"""Validated ledger CRUD services for accounts, categories, transactions, and investments."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from flask import g, has_request_context
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    ACCOUNT_TYPES,
    ASSET_CLASSES,
    CATEGORY_TYPES,
    INVESTMENT_ACTIVITY_TYPES,
    PAYMENT_MODES,
    TRANSACTION_TYPES,
    Account,
    AppSetting,
    Category,
    InvestmentAsset,
    InvestmentTransaction,
    Transaction,
    User,
    ValuationSnapshot,
)
from app.services.money import parse_decimal_units


class ValidationError(ValueError):
    """Raised when domain validation fails for a ledger operation."""


def resolve_user_id(session: Session, user_id: int | None = None) -> int:
    """Resolve explicit user_id, active Flask request user, or fallback default user."""
    if user_id is not None:
        return int(user_id)
    if has_request_context():
        current = getattr(g, "current_user", None)
        if current is not None:
            return int(current.id)
    fallback = session.scalar(
        select(User.id).order_by(User.is_admin.desc(), User.id.asc()).limit(1)
    )
    if fallback is None:
        raise ValidationError("No user account exists in the database.")
    return int(fallback)


def validate_iso_date(value: str, field_name: str = "Date") -> str:
    """Validate and return an ISO YYYY-MM-DD date string."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValidationError(f"{field_name} is required.")
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(f"{field_name} must be a valid YYYY-MM-DD date.") from exc
    return parsed.isoformat()


def create_account(
    session: Session,
    *,
    name: str,
    account_type: str,
    opening_balance_paise: int,
    opening_balance_date: str,
    institution: str | None = None,
    account_number_last4: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> Account:
    """Create a validated INR account."""
    owner_id = resolve_user_id(session, user_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Account name is required.")
    if account_type not in ACCOUNT_TYPES:
        raise ValidationError("Invalid account type.")
    iso_date = validate_iso_date(opening_balance_date, "Opening balance date")

    last4 = (account_number_last4 or "").strip() or None
    if last4 is not None and (len(last4) != 4 or not last4.isdigit()):
        raise ValidationError("Account last 4 digits must be exactly 4 numeric digits.")

    existing = session.scalar(
        select(Account).where(
            Account.user_id == owner_id,
            func.lower(Account.name) == clean_name.lower(),
        )
    )
    if existing is not None:
        raise ValidationError(f"An account named '{clean_name}' already exists.")

    account = Account(
        user_id=owner_id,
        name=clean_name,
        account_type=account_type,
        institution=(institution or "").strip() or None,
        account_number_last4=last4,
        currency="INR",
        opening_balance_paise=int(opening_balance_paise),
        opening_balance_date=iso_date,
        is_active=bool(is_active),
        notes=(notes or "").strip() or None,
    )
    session.add(account)
    session.flush()
    return account


def update_account(
    session: Session,
    account_id: int,
    *,
    name: str,
    account_type: str,
    opening_balance_paise: int,
    opening_balance_date: str,
    institution: str | None = None,
    account_number_last4: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> Account:
    """Update an existing account after domain validation."""
    owner_id = resolve_user_id(session, user_id)
    account = session.scalar(
        select(Account).where(Account.id == account_id, Account.user_id == owner_id)
    )
    if account is None:
        raise ValidationError("Account not found.")

    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Account name is required.")
    if account_type not in ACCOUNT_TYPES:
        raise ValidationError("Invalid account type.")
    iso_date = validate_iso_date(opening_balance_date, "Opening balance date")

    last4 = (account_number_last4 or "").strip() or None
    if last4 is not None and (len(last4) != 4 or not last4.isdigit()):
        raise ValidationError("Account last 4 digits must be exactly 4 numeric digits.")

    duplicate = session.scalar(
        select(Account).where(
            Account.user_id == owner_id,
            func.lower(Account.name) == clean_name.lower(),
            Account.id != account_id,
        )
    )
    if duplicate is not None:
        raise ValidationError(f"Another account named '{clean_name}' already exists.")

    account.name = clean_name
    account.account_type = account_type
    account.institution = (institution or "").strip() or None
    account.account_number_last4 = last4
    account.opening_balance_paise = int(opening_balance_paise)
    account.opening_balance_date = iso_date
    account.is_active = bool(is_active)
    account.notes = (notes or "").strip() or None
    session.flush()
    return account


def create_category(
    session: Session,
    *,
    name: str,
    category_type: str,
    parent_id: int | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> Category:
    """Create a validated income or expense category."""
    owner_id = resolve_user_id(session, user_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Category name is required.")
    if category_type not in CATEGORY_TYPES:
        raise ValidationError("Category type must be INCOME or EXPENSE.")

    if parent_id is not None:
        parent = session.scalar(
            select(Category).where(Category.id == parent_id, Category.user_id == owner_id)
        )
        if parent is None:
            raise ValidationError("Parent category not found.")
        if parent.category_type != category_type:
            raise ValidationError("Parent category must have the same type (INCOME/EXPENSE).")

    dup = session.scalar(
        select(Category).where(
            Category.user_id == owner_id,
            func.lower(Category.name) == clean_name.lower(),
            Category.category_type == category_type,
            func.coalesce(Category.parent_id, 0) == (parent_id or 0),
        )
    )
    if dup is not None:
        raise ValidationError(f"Category '{clean_name}' already exists at this level.")

    category = Category(
        user_id=owner_id,
        name=clean_name,
        category_type=category_type,
        parent_id=parent_id,
        is_active=bool(is_active),
    )
    session.add(category)
    session.flush()
    return category


def update_category(
    session: Session,
    category_id: int,
    *,
    name: str,
    parent_id: int | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> Category:
    """Update an existing category, preventing cycles in parent hierarchy."""
    owner_id = resolve_user_id(session, user_id)
    category = session.scalar(
        select(Category).where(Category.id == category_id, Category.user_id == owner_id)
    )
    if category is None:
        raise ValidationError("Category not found.")

    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Category name is required.")

    if parent_id is not None:
        if parent_id == category_id:
            raise ValidationError("A category cannot be its own parent.")
        parent = session.scalar(
            select(Category).where(Category.id == parent_id, Category.user_id == owner_id)
        )
        if parent is None:
            raise ValidationError("Parent category not found.")
        if parent.category_type != category.category_type:
            raise ValidationError("Parent category must match the category type.")
        # Walk up ancestors to prevent cycles
        cursor = parent
        while cursor is not None:
            if cursor.id == category_id:
                raise ValidationError("Circular parent category relationship is not allowed.")
            cursor = cursor.parent

    dup = session.scalar(
        select(Category).where(
            Category.user_id == owner_id,
            func.lower(Category.name) == clean_name.lower(),
            Category.category_type == category.category_type,
            func.coalesce(Category.parent_id, 0) == (parent_id or 0),
            Category.id != category_id,
        )
    )
    if dup is not None:
        raise ValidationError(f"Category '{clean_name}' already exists at this level.")

    category.name = clean_name
    category.parent_id = parent_id
    category.is_active = bool(is_active)
    session.flush()
    return category


def _apply_investment_asset_delta(
    asset: InvestmentAsset,
    activity_type: str,
    units_str: str,
    amount_paise: int,
    reverse: bool = False,
) -> None:
    """Update asset unit balance on BUY/SELL investment transactions."""
    delta_units = Decimal(units_str)
    if delta_units <= 0:
        return
    current_units = Decimal(asset.units or "0")
    if reverse:
        if activity_type == "BUY":
            new_units = max(Decimal("0"), current_units - delta_units)
            asset.units = parse_decimal_units(new_units)
        elif activity_type in ("SELL", "MATURITY"):
            asset.units = parse_decimal_units(current_units + delta_units)
        return

    if activity_type == "BUY":
        total_cost_before = current_units * Decimal(asset.average_cost_paise)
        new_units = current_units + delta_units
        if new_units > 0:
            avg_cost = (total_cost_before + Decimal(amount_paise)) / new_units
            asset.average_cost_paise = max(0, int(avg_cost.quantize(Decimal("1"))))
        asset.units = parse_decimal_units(new_units)
    elif activity_type in ("SELL", "MATURITY"):
        new_units = max(Decimal("0"), current_units - delta_units)
        asset.units = parse_decimal_units(new_units)


def _validate_transaction_inputs(
    session: Session,
    *,
    user_id: int,
    transaction_date: str,
    transaction_type: str,
    amount_paise: int,
    account_id: int,
    destination_account_id: int | None,
    category_id: int | None,
    payment_mode: str,
) -> tuple[str, int | None, int | None]:
    """Validate common transaction rules and return normalized (date, dest_id, cat_id)."""
    iso_date = validate_iso_date(transaction_date, "Transaction date")
    if transaction_type not in TRANSACTION_TYPES:
        raise ValidationError("Invalid transaction type.")
    if int(amount_paise) <= 0:
        raise ValidationError("Transaction amount must be greater than zero.")
    if payment_mode not in PAYMENT_MODES:
        raise ValidationError("Invalid payment mode.")

    source_acct = session.scalar(
        select(Account).where(Account.id == account_id, Account.user_id == user_id)
    )
    if source_acct is None:
        raise ValidationError("Selected account does not exist.")

    norm_dest_id: int | None = None
    norm_cat_id: int | None = category_id

    if transaction_type == "TRANSFER":
        if destination_account_id is None:
            raise ValidationError("Transfers require a destination account.")
        if destination_account_id == account_id:
            raise ValidationError("Source and destination accounts must be different.")
        dest_acct = session.scalar(
            select(Account).where(
                Account.id == destination_account_id, Account.user_id == user_id
            )
        )
        if dest_acct is None:
            raise ValidationError("Destination account does not exist.")
        norm_dest_id = destination_account_id
        norm_cat_id = None
    else:
        if destination_account_id is not None:
            raise ValidationError("Destination account is only allowed for transfers.")
        if transaction_type in ("INCOME", "EXPENSE"):
            if norm_cat_id is not None:
                category = session.scalar(
                    select(Category).where(
                        Category.id == norm_cat_id, Category.user_id == user_id
                    )
                )
                if category is None:
                    raise ValidationError("Selected category does not exist.")
                if category.category_type != transaction_type:
                    raise ValidationError(
                        f"Category '{category.name}' is {category.category_type}, "
                        f"which does not match {transaction_type}."
                    )
        else:
            # INVESTMENT transactions do not require an income/expense category
            norm_cat_id = None

    return iso_date, norm_dest_id, norm_cat_id


def create_transaction(
    session: Session,
    *,
    transaction_date: str,
    transaction_type: str,
    amount_paise: int,
    account_id: int,
    destination_account_id: int | None = None,
    category_id: int | None = None,
    payment_mode: str = "OTHER",
    description: str | None = None,
    sub_category_text: str | None = None,
    is_recurring: bool = False,
    notes: str | None = None,
    import_batch_id: int | None = None,
    import_fingerprint: str | None = None,
    investment_asset_id: int | None = None,
    investment_activity_type: str = "BUY",
    investment_units: str = "0",
    investment_unit_price_paise: int = 0,
    investment_charges_paise: int = 0,
    user_id: int | None = None,
) -> Transaction:
    """Create a validated ledger transaction and optional linked investment detail."""
    owner_id = resolve_user_id(session, user_id)
    iso_date, norm_dest_id, norm_cat_id = _validate_transaction_inputs(
        session,
        user_id=owner_id,
        transaction_date=transaction_date,
        transaction_type=transaction_type,
        amount_paise=amount_paise,
        account_id=account_id,
        destination_account_id=destination_account_id,
        category_id=category_id,
        payment_mode=payment_mode,
    )

    txn = Transaction(
        user_id=owner_id,
        transaction_date=iso_date,
        transaction_type=transaction_type,
        amount_paise=int(amount_paise),
        account_id=account_id,
        destination_account_id=norm_dest_id,
        category_id=norm_cat_id,
        payment_mode=payment_mode,
        description=(description or "").strip() or None,
        sub_category_text=(sub_category_text or "").strip() or None,
        is_recurring=bool(is_recurring),
        notes=(notes or "").strip() or None,
        import_batch_id=import_batch_id,
        import_fingerprint=import_fingerprint,
    )
    session.add(txn)
    session.flush()

    if transaction_type == "INVESTMENT" and investment_asset_id is not None:
        if investment_activity_type not in INVESTMENT_ACTIVITY_TYPES:
            raise ValidationError("Invalid investment activity type.")
        asset = session.scalar(
            select(InvestmentAsset).where(
                InvestmentAsset.id == investment_asset_id,
                InvestmentAsset.user_id == owner_id,
            )
        )
        if asset is None:
            raise ValidationError("Selected investment asset does not exist.")
        norm_units = parse_decimal_units(investment_units or "0", allow_zero=True)
        inv_txn = InvestmentTransaction(
            transaction_id=txn.id,
            investment_asset_id=asset.id,
            activity_type=investment_activity_type,
            units=norm_units,
            unit_price_paise=max(0, int(investment_unit_price_paise)),
            charges_paise=max(0, int(investment_charges_paise)),
        )
        session.add(inv_txn)
        _apply_investment_asset_delta(
            asset, investment_activity_type, norm_units, int(amount_paise), reverse=False
        )
        session.flush()

    return txn


def update_transaction(
    session: Session,
    transaction_id: int,
    *,
    transaction_date: str,
    transaction_type: str,
    amount_paise: int,
    account_id: int,
    destination_account_id: int | None = None,
    category_id: int | None = None,
    payment_mode: str = "OTHER",
    description: str | None = None,
    sub_category_text: str | None = None,
    is_recurring: bool = False,
    notes: str | None = None,
    investment_asset_id: int | None = None,
    investment_activity_type: str = "BUY",
    investment_units: str = "0",
    investment_unit_price_paise: int = 0,
    investment_charges_paise: int = 0,
    user_id: int | None = None,
) -> Transaction:
    """Update an existing transaction and synchronize any linked investment record."""
    owner_id = resolve_user_id(session, user_id)
    txn = session.scalar(
        select(Transaction).where(
            Transaction.id == transaction_id, Transaction.user_id == owner_id
        )
    )
    if txn is None:
        raise ValidationError("Transaction not found.")

    iso_date, norm_dest_id, norm_cat_id = _validate_transaction_inputs(
        session,
        user_id=owner_id,
        transaction_date=transaction_date,
        transaction_type=transaction_type,
        amount_paise=amount_paise,
        account_id=account_id,
        destination_account_id=destination_account_id,
        category_id=category_id,
        payment_mode=payment_mode,
    )

    # Reverse previous investment unit adjustment if any
    if txn.investment_detail is not None:
        prev_detail = txn.investment_detail
        _apply_investment_asset_delta(
            prev_detail.investment_asset,
            prev_detail.activity_type,
            prev_detail.units,
            txn.amount_paise,
            reverse=True,
        )
        txn.investment_detail = None
        session.flush()

    txn.transaction_date = iso_date
    txn.transaction_type = transaction_type
    txn.amount_paise = int(amount_paise)
    txn.account_id = account_id
    txn.destination_account_id = norm_dest_id
    txn.category_id = norm_cat_id
    txn.payment_mode = payment_mode
    txn.description = (description or "").strip() or None
    txn.sub_category_text = (sub_category_text or "").strip() or None
    txn.is_recurring = bool(is_recurring)
    txn.notes = (notes or "").strip() or None

    if transaction_type == "INVESTMENT" and investment_asset_id is not None:
        if investment_activity_type not in INVESTMENT_ACTIVITY_TYPES:
            raise ValidationError("Invalid investment activity type.")
        asset = session.scalar(
            select(InvestmentAsset).where(
                InvestmentAsset.id == investment_asset_id,
                InvestmentAsset.user_id == owner_id,
            )
        )
        if asset is None:
            raise ValidationError("Selected investment asset does not exist.")
        norm_units = parse_decimal_units(investment_units or "0", allow_zero=True)
        inv_txn = InvestmentTransaction(
            transaction_id=txn.id,
            investment_asset_id=asset.id,
            activity_type=investment_activity_type,
            units=norm_units,
            unit_price_paise=max(0, int(investment_unit_price_paise)),
            charges_paise=max(0, int(investment_charges_paise)),
        )
        txn.investment_detail = inv_txn
        session.add(inv_txn)
        _apply_investment_asset_delta(
            asset, investment_activity_type, norm_units, int(amount_paise), reverse=False
        )

    session.flush()
    return txn


def delete_transaction(
    session: Session, transaction_id: int, *, user_id: int | None = None
) -> None:
    """Delete a transaction (only called after explicit user confirmation)."""
    owner_id = resolve_user_id(session, user_id)
    txn = session.scalar(
        select(Transaction).where(
            Transaction.id == transaction_id, Transaction.user_id == owner_id
        )
    )
    if txn is None:
        raise ValidationError("Transaction not found.")
    if txn.investment_detail is not None:
        detail = txn.investment_detail
        _apply_investment_asset_delta(
            detail.investment_asset,
            detail.activity_type,
            detail.units,
            txn.amount_paise,
            reverse=True,
        )
    session.delete(txn)
    session.flush()


@dataclass(frozen=True)
class TransactionFilter:
    """Query filter options for listing and exporting transactions."""

    start_date: str | None = None
    end_date: str | None = None
    transaction_type: str | None = None
    account_id: int | None = None
    category_id: int | None = None
    payment_mode: str | None = None
    search: str | None = None
    user_id: int | None = None


@dataclass(frozen=True)
class PaginatedTransactions:
    """Paginated result set of transactions."""

    items: list[Transaction]
    total_count: int
    page: int
    per_page: int
    total_pages: int


def build_transaction_query(filters: TransactionFilter, user_id: int | None = None):
    """Build a filtered SQLAlchemy Select statement for transactions."""
    conditions = []
    effective_user_id = filters.user_id if filters.user_id is not None else user_id
    if effective_user_id is None and has_request_context():
        current = getattr(g, "current_user", None)
        if current is not None:
            effective_user_id = int(current.id)
    if effective_user_id is not None:
        conditions.append(Transaction.user_id == int(effective_user_id))
    if filters.start_date:
        conditions.append(Transaction.transaction_date >= filters.start_date)
    if filters.end_date:
        conditions.append(Transaction.transaction_date <= filters.end_date)
    if filters.transaction_type and filters.transaction_type in TRANSACTION_TYPES:
        conditions.append(Transaction.transaction_type == filters.transaction_type)
    if filters.account_id:
        conditions.append(
            or_(
                Transaction.account_id == filters.account_id,
                Transaction.destination_account_id == filters.account_id,
            )
        )
    if filters.category_id:
        conditions.append(Transaction.category_id == filters.category_id)
    if filters.payment_mode and filters.payment_mode in PAYMENT_MODES:
        conditions.append(Transaction.payment_mode == filters.payment_mode)
    if filters.search:
        term = f"%{filters.search.strip()}%"
        conditions.append(
            or_(
                Transaction.description.ilike(term),
                Transaction.notes.ilike(term),
                Transaction.sub_category_text.ilike(term),
            )
        )

    stmt = (
        select(Transaction)
        .options(
            joinedload(Transaction.account),
            joinedload(Transaction.destination_account),
            joinedload(Transaction.category).joinedload(Category.parent),
            joinedload(Transaction.investment_detail).joinedload(
                InvestmentTransaction.investment_asset
            ),
        )
        .order_by(Transaction.transaction_date.desc(), Transaction.id.desc())
    )
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return stmt, conditions


def list_transactions(
    session: Session,
    filters: TransactionFilter,
    *,
    page: int = 1,
    per_page: int = 25,
    user_id: int | None = None,
) -> PaginatedTransactions:
    """Return filtered and paginated transactions."""
    owner_id = resolve_user_id(session, user_id if user_id is not None else filters.user_id)
    stmt, conditions = build_transaction_query(filters, user_id=owner_id)

    count_stmt = select(func.count(Transaction.id))
    if conditions:
        count_stmt = count_stmt.where(and_(*conditions))
    total_count = int(session.scalar(count_stmt) or 0)

    safe_per_page = max(1, min(per_page, 200))
    total_pages = max(1, (total_count + safe_per_page - 1) // safe_per_page)
    safe_page = max(1, min(page, total_pages))

    items = list(
        session.scalars(
            stmt.offset((safe_page - 1) * safe_per_page).limit(safe_per_page)
        ).all()
    )
    return PaginatedTransactions(
        items=items,
        total_count=total_count,
        page=safe_page,
        per_page=safe_per_page,
        total_pages=total_pages,
    )


def create_investment_asset(
    session: Session,
    *,
    name: str,
    asset_class: str,
    symbol_or_identifier: str | None = None,
    investment_account_id: int | None = None,
    units: str = "0",
    average_cost_paise: int = 0,
    current_value_paise: int = 0,
    valuation_date: str | None = None,
    maturity_date: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> InvestmentAsset:
    """Create a tracked investment holding and optional initial valuation snapshot."""
    owner_id = resolve_user_id(session, user_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Investment asset name is required.")
    if asset_class not in ASSET_CLASSES:
        raise ValidationError("Invalid asset class.")

    if investment_account_id is not None:
        acct = session.scalar(
            select(Account).where(
                Account.id == investment_account_id, Account.user_id == owner_id
            )
        )
        if acct is None:
            raise ValidationError("Linked investment account does not exist.")

    norm_units = parse_decimal_units(units or "0", allow_zero=True)
    val_date = validate_iso_date(valuation_date, "Valuation date") if valuation_date else None
    mat_date = validate_iso_date(maturity_date, "Maturity date") if maturity_date else None

    if average_cost_paise < 0 or current_value_paise < 0:
        raise ValidationError("Cost and value cannot be negative.")

    asset = InvestmentAsset(
        user_id=owner_id,
        name=clean_name,
        asset_class=asset_class,
        symbol_or_identifier=(symbol_or_identifier or "").strip() or None,
        investment_account_id=investment_account_id,
        units=norm_units,
        average_cost_paise=int(average_cost_paise),
        current_value_paise=int(current_value_paise),
        valuation_date=val_date,
        maturity_date=mat_date,
        is_active=bool(is_active),
        notes=(notes or "").strip() or None,
    )
    session.add(asset)
    session.flush()

    if val_date is not None and current_value_paise >= 0:
        session.add(
            ValuationSnapshot(
                investment_asset_id=asset.id,
                valuation_date=val_date,
                units=norm_units,
                value_paise=int(current_value_paise),
                source="Initial valuation",
            )
        )
        session.flush()

    return asset


def update_investment_asset(
    session: Session,
    asset_id: int,
    *,
    name: str,
    asset_class: str,
    symbol_or_identifier: str | None = None,
    investment_account_id: int | None = None,
    units: str = "0",
    average_cost_paise: int = 0,
    current_value_paise: int = 0,
    valuation_date: str | None = None,
    maturity_date: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
    user_id: int | None = None,
) -> InvestmentAsset:
    """Update an existing investment asset."""
    owner_id = resolve_user_id(session, user_id)
    asset = session.scalar(
        select(InvestmentAsset).where(
            InvestmentAsset.id == asset_id, InvestmentAsset.user_id == owner_id
        )
    )
    if asset is None:
        raise ValidationError("Investment asset not found.")

    clean_name = (name or "").strip()
    if not clean_name:
        raise ValidationError("Investment asset name is required.")
    if asset_class not in ASSET_CLASSES:
        raise ValidationError("Invalid asset class.")

    if investment_account_id is not None:
        acct = session.scalar(
            select(Account).where(
                Account.id == investment_account_id, Account.user_id == owner_id
            )
        )
        if acct is None:
            raise ValidationError("Linked investment account does not exist.")

    norm_units = parse_decimal_units(units or "0", allow_zero=True)
    val_date = validate_iso_date(valuation_date, "Valuation date") if valuation_date else None
    mat_date = validate_iso_date(maturity_date, "Maturity date") if maturity_date else None

    if average_cost_paise < 0 or current_value_paise < 0:
        raise ValidationError("Cost and value cannot be negative.")

    asset.name = clean_name
    asset.asset_class = asset_class
    asset.symbol_or_identifier = (symbol_or_identifier or "").strip() or None
    asset.investment_account_id = investment_account_id
    asset.units = norm_units
    asset.average_cost_paise = int(average_cost_paise)
    asset.current_value_paise = int(current_value_paise)
    asset.valuation_date = val_date
    asset.maturity_date = mat_date
    asset.is_active = bool(is_active)
    asset.notes = (notes or "").strip() or None
    session.flush()
    return asset


def record_valuation_snapshot(
    session: Session,
    *,
    investment_asset_id: int,
    valuation_date: str,
    value_paise: int,
    units: str | None = None,
    source: str | None = None,
    notes: str | None = None,
    user_id: int | None = None,
) -> ValuationSnapshot:
    """Insert or update a valuation snapshot and refresh asset current value if latest."""
    owner_id = resolve_user_id(session, user_id)
    asset = session.scalar(
        select(InvestmentAsset).where(
            InvestmentAsset.id == investment_asset_id,
            InvestmentAsset.user_id == owner_id,
        )
    )
    if asset is None:
        raise ValidationError("Investment asset not found.")
    iso_date = validate_iso_date(valuation_date, "Valuation date")
    if int(value_paise) < 0:
        raise ValidationError("Valuation cannot be negative.")

    norm_units = (
        parse_decimal_units(units, allow_zero=True) if units is not None else asset.units
    )

    snapshot = session.scalar(
        select(ValuationSnapshot).where(
            ValuationSnapshot.investment_asset_id == investment_asset_id,
            ValuationSnapshot.valuation_date == iso_date,
        )
    )
    if snapshot is None:
        snapshot = ValuationSnapshot(
            investment_asset_id=investment_asset_id,
            valuation_date=iso_date,
            units=norm_units,
            value_paise=int(value_paise),
            source=(source or "").strip() or None,
            notes=(notes or "").strip() or None,
        )
        session.add(snapshot)
    else:
        snapshot.units = norm_units
        snapshot.value_paise = int(value_paise)
        snapshot.source = (source or "").strip() or None
        snapshot.notes = (notes or "").strip() or None

    if asset.valuation_date is None or iso_date >= asset.valuation_date:
        asset.current_value_paise = int(value_paise)
        asset.valuation_date = iso_date
        asset.units = norm_units

    session.flush()
    return snapshot


def get_app_setting(
    session: Session, key: str, default: str = "", *, user_id: int | None = None
) -> str:
    """Fetch a per-user configuration setting value from app_settings."""
    owner_id = resolve_user_id(session, user_id)
    setting = session.get(AppSetting, (owner_id, key))
    return setting.setting_value if setting is not None else default


def set_app_setting(
    session: Session, key: str, value: str, *, user_id: int | None = None
) -> None:
    """Insert or update a per-user configuration setting value in app_settings."""
    owner_id = resolve_user_id(session, user_id)
    setting = session.get(AppSetting, (owner_id, key))
    if setting is None:
        session.add(AppSetting(user_id=owner_id, setting_key=key, setting_value=value))
    else:
        setting.setting_value = value
    session.flush()
