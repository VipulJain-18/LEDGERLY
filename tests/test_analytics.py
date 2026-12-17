"""Tests for cash flow analytics, savings rate, charts, and projections."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.services.analytics import (
    compute_asset_allocation,
    compute_expense_by_category,
    compute_holding_allocation,
    compute_monthly_cashflow,
    compute_period_summary,
    compute_savings_rate,
)
from app.services.charts import (
    generate_cashflow_chart,
    generate_expense_breakdown_chart,
    generate_holding_allocation_chart,
    generate_projection_chart,
)
from app.services.ledger import (
    create_account,
    create_category,
    create_investment_asset,
    create_transaction,
)
from app.services.projections import compute_projection, compute_runway_months


def test_savings_rate_handles_zero_income():
    assert compute_savings_rate(0, 5000) is None
    assert compute_savings_rate(100000, 25000) == Decimal("75.0")


def test_analytics_excludes_transfers_and_investments(session, tmp_path):
    bank = create_account(
        session,
        name="HDFC",
        account_type="SAVINGS",
        opening_balance_paise=500000,
        opening_balance_date="2026-04-01",
    )
    wallet = create_account(
        session,
        name="Wallet",
        account_type="WALLET",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )
    sal_cat = create_category(session, name="Test Salary", category_type="INCOME")
    food_cat = create_category(session, name="Test Food", category_type="EXPENSE")

    today_str = date.today().isoformat()
    create_transaction(
        session,
        transaction_date=today_str,
        transaction_type="INCOME",
        amount_paise=1000000,
        account_id=bank.id,
        category_id=sal_cat.id,
    )
    create_transaction(
        session,
        transaction_date=today_str,
        transaction_type="EXPENSE",
        amount_paise=300000,
        account_id=bank.id,
        category_id=food_cat.id,
    )
    create_transaction(
        session,
        transaction_date=today_str,
        transaction_type="TRANSFER",
        amount_paise=200000,
        account_id=bank.id,
        destination_account_id=wallet.id,
    )
    create_transaction(
        session,
        transaction_date=today_str,
        transaction_type="INVESTMENT",
        amount_paise=250000,
        account_id=bank.id,
    )

    summary = compute_period_summary(session)
    assert summary.income_paise == 1000000
    assert summary.expense_paise == 300000
    assert summary.surplus_paise == 700000
    assert summary.savings_rate_percent == Decimal("70.0")

    breakdown = compute_expense_by_category(session)
    assert len(breakdown) == 1
    assert breakdown[0].category_name == "Test Food"
    assert breakdown[0].share_percent == Decimal("100.0")

    create_investment_asset(
        session,
        name="Gold ETF",
        asset_class="GOLD",
        current_value_paise=400000,
        valuation_date=today_str,
    )
    create_investment_asset(
        session,
        name="LG ELECTRONICS INDIA LTD",
        asset_class="EQUITY",
        current_value_paise=600000,
        valuation_date=today_str,
    )
    alloc = compute_asset_allocation(session)
    assert len(alloc) == 2

    holding_alloc = compute_holding_allocation(session)
    assert [h.name for h in holding_alloc] == ["LG ELECTRONICS INDIA LTD", "Gold ETF"]
    assert holding_alloc[0].share_percent == Decimal("60.0")
    assert holding_alloc[1].share_percent == Decimal("40.0")

    series = compute_monthly_cashflow(session, months=6)
    assert len(series) == 6
    assert series[-1].income_paise == 1000000

    # Charts generate valid PNG files
    p1 = generate_cashflow_chart(series, tmp_path / "cashflow.png")
    p2 = generate_expense_breakdown_chart(breakdown, tmp_path / "expenses.png")
    p3 = generate_holding_allocation_chart(holding_alloc, tmp_path / "alloc.png")
    assert p1.exists() and p1.stat().st_size > 0
    assert p2.exists() and p2.stat().st_size > 0
    assert p3.exists() and p3.stat().st_size > 0


def test_runway_and_projection_calculations(tmp_path):
    assert compute_runway_months(600000, 0) is None
    assert compute_runway_months(600000, 150000) == Decimal("4.0")

    linear = compute_projection(
        liquid_balance_paise=600000,
        average_monthly_expense_paise=150000,
        starting_corpus_paise=1000000,
        monthly_surplus_paise=50000,
        months=12,
        annual_return_percent="0",
    )
    assert linear.future_corpus_paise == 1600000
    assert linear.estimated_growth_paise == 0

    compounded = compute_projection(
        liquid_balance_paise=600000,
        average_monthly_expense_paise=150000,
        starting_corpus_paise=1000000,
        monthly_surplus_paise=50000,
        months=24,
        annual_return_percent="12",
    )
    assert compounded.future_corpus_paise > compounded.total_contributions_paise
    chart = generate_projection_chart(compounded, tmp_path / "proj.png")
    assert chart.exists() and chart.stat().st_size > 0
