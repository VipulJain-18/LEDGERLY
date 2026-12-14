"""Tests for SQLite PRAGMAs and validated ledger CRUD rules."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.services.ledger import (
    TransactionFilter,
    ValidationError,
    create_account,
    create_category,
    create_investment_asset,
    create_transaction,
    delete_transaction,
    list_transactions,
    update_transaction,
)


def test_sqlite_pragmas_enabled(session):
    fk = session.execute(text("PRAGMA foreign_keys")).scalar()
    mode = session.execute(text("PRAGMA journal_mode")).scalar()
    timeout = session.execute(text("PRAGMA busy_timeout")).scalar()
    assert fk == 1
    assert str(mode).lower() == "wal"
    assert timeout == 5000


def test_transfer_validation_rules(session):
    bank = create_account(
        session,
        name="HDFC Savings",
        account_type="SAVINGS",
        opening_balance_paise=100000,
        opening_balance_date="2026-04-01",
    )
    wallet = create_account(
        session,
        name="UPI Wallet",
        account_type="WALLET",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )

    # Same account transfer rejected
    with pytest.raises(ValidationError):
        create_transaction(
            session,
            transaction_date="2026-04-02",
            transaction_type="TRANSFER",
            amount_paise=5000,
            account_id=bank.id,
            destination_account_id=bank.id,
        )

    # Transfer missing destination rejected
    with pytest.raises(ValidationError):
        create_transaction(
            session,
            transaction_date="2026-04-02",
            transaction_type="TRANSFER",
            amount_paise=5000,
            account_id=bank.id,
            destination_account_id=None,
        )

    # Valid transfer clears category_id
    expense_cat = create_category(session, name="Test Exp", category_type="EXPENSE")
    txn = create_transaction(
        session,
        transaction_date="2026-04-02",
        transaction_type="TRANSFER",
        amount_paise=5000,
        account_id=bank.id,
        destination_account_id=wallet.id,
        category_id=expense_cat.id,
        description="Top up wallet",
    )
    assert txn.destination_account_id == wallet.id
    assert txn.category_id is None


def test_category_type_mismatch_rejected(session):
    bank = create_account(
        session,
        name="ICICI Savings",
        account_type="SAVINGS",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )
    income_cat = create_category(session, name="Bonus", category_type="INCOME")

    with pytest.raises(ValidationError):
        create_transaction(
            session,
            transaction_date="2026-04-05",
            transaction_type="EXPENSE",
            amount_paise=10000,
            account_id=bank.id,
            category_id=income_cat.id,
        )


def test_investment_transaction_updates_asset_units_and_reverses_on_delete(session):
    bank = create_account(
        session,
        name="SBI Savings",
        account_type="SAVINGS",
        opening_balance_paise=5000000,
        opening_balance_date="2026-04-01",
    )
    asset = create_investment_asset(
        session,
        name="Nifty 50 Index",
        asset_class="MUTUAL_FUND",
        units="10",
        average_cost_paise=10000,
        current_value_paise=100000,
        valuation_date="2026-04-01",
    )
    txn = create_transaction(
        session,
        transaction_date="2026-04-05",
        transaction_type="INVESTMENT",
        amount_paise=50000,
        account_id=bank.id,
        investment_asset_id=asset.id,
        investment_activity_type="BUY",
        investment_units="5",
    )
    assert asset.units == "15"

    update_transaction(
        session,
        txn.id,
        transaction_date="2026-04-05",
        transaction_type="INVESTMENT",
        amount_paise=100000,
        account_id=bank.id,
        investment_asset_id=asset.id,
        investment_activity_type="BUY",
        investment_units="10",
    )
    assert asset.units == "20"

    delete_transaction(session, txn.id)
    assert asset.units == "10"

    listed = list_transactions(session, TransactionFilter())
    assert listed.total_count == 0
