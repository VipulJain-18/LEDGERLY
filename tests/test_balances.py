"""Tests for account balances and consolidated net worth calculations."""

from __future__ import annotations

from app.services.balances import (
    compute_account_balances,
    compute_data_freshness,
    compute_net_worth_summary,
)
from app.services.ledger import (
    create_account,
    create_investment_asset,
    create_transaction,
    record_valuation_snapshot,
)


def test_account_balances_and_net_worth(session):
    savings = create_account(
        session,
        name="HDFC Savings",
        account_type="SAVINGS",
        opening_balance_paise=1000000,  # ₹10,000
        opening_balance_date="2026-04-01",
    )
    cash = create_account(
        session,
        name="Wallet Cash",
        account_type="CASH",
        opening_balance_paise=100000,  # ₹1,000
        opening_balance_date="2026-04-01",
    )
    card = create_account(
        session,
        name="Credit Card",
        account_type="LIABILITY",
        opening_balance_paise=200000,  # ₹2,000 owed
        opening_balance_date="2026-04-01",
    )
    asset = create_investment_asset(
        session,
        name="Parag Parikh Flexi Cap",
        asset_class="MUTUAL_FUND",
        units="100",
        average_cost_paise=5000,
        current_value_paise=600000,  # ₹6,000
        valuation_date="2026-04-01",
    )

    # Income +₹5,000 into HDFC
    create_transaction(
        session,
        transaction_date="2026-04-02",
        transaction_type="INCOME",
        amount_paise=500000,
        account_id=savings.id,
    )
    # Expense -₹1,200 from HDFC
    create_transaction(
        session,
        transaction_date="2026-04-03",
        transaction_type="EXPENSE",
        amount_paise=120000,
        account_id=savings.id,
    )
    # Transfer ₹500 from HDFC to Cash (neutral to total liquid)
    create_transaction(
        session,
        transaction_date="2026-04-04",
        transaction_type="TRANSFER",
        amount_paise=50000,
        account_id=savings.id,
        destination_account_id=cash.id,
    )
    # Expense ₹1,000 on Credit Card (increases debt to ₹3,000)
    create_transaction(
        session,
        transaction_date="2026-04-05",
        transaction_type="EXPENSE",
        amount_paise=100000,
        account_id=card.id,
    )
    # Pay ₹1,500 from HDFC to Credit Card (reduces debt to ₹1,500)
    create_transaction(
        session,
        transaction_date="2026-04-06",
        transaction_type="TRANSFER",
        amount_paise=150000,
        account_id=savings.id,
        destination_account_id=card.id,
    )
    # Investment BUY ₹2,000 from HDFC; update valuation to ₹8,500
    create_transaction(
        session,
        transaction_date="2026-04-07",
        transaction_type="INVESTMENT",
        amount_paise=200000,
        account_id=savings.id,
        investment_asset_id=asset.id,
        investment_activity_type="BUY",
        investment_units="25",
    )
    record_valuation_snapshot(
        session,
        investment_asset_id=asset.id,
        valuation_date="2026-04-08",
        value_paise=850000,
    )

    balances = {b.account.name: b for b in compute_account_balances(session)}
    # HDFC: 10000 + 5000 - 1200 - 500 - 1500 - 2000 = 9800 -> 980000 paise
    assert balances["HDFC Savings"].current_balance_paise == 980000
    # Cash: 1000 + 500 = 1500 -> 150000 paise
    assert balances["Wallet Cash"].current_balance_paise == 150000
    # Card owed: 2000 + 1000 - 1500 = 1500 -> 150000 paise
    assert balances["Credit Card"].outstanding_liability_paise == 150000
    assert balances["HDFC Savings"].last_transaction_date == "2026-04-07"
    assert balances["Wallet Cash"].last_transaction_date == "2026-04-04"
    assert balances["Credit Card"].last_transaction_date == "2026-04-06"

    freshness = compute_data_freshness(session)
    assert freshness.latest_transaction_date == "2026-04-07"
    assert freshness.latest_valuation_date == "2026-04-08"
    assert freshness.transaction_count == 6

    nw = compute_net_worth_summary(session)
    assert nw.liquid_balance_paise == 980000 + 150000
    assert nw.total_investments_paise == 850000
    assert nw.liabilities_paise == 150000
    assert nw.net_worth_paise == (980000 + 150000) + 850000 - 150000
