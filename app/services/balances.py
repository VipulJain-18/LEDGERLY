"""Account balance and net worth calculation service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import (
    INVESTMENT_ACCOUNT_TYPES,
    LIABILITY_ACCOUNT_TYPES,
    LIQUID_ACCOUNT_TYPES,
    Account,
    ImportBatch,
    InvestmentAsset,
    InvestmentTransaction,
    Transaction,
)
from app.services.ledger import resolve_user_id

INFLOW_INVESTMENT_ACTIVITIES = ("SELL", "DIVIDEND", "INTEREST", "MATURITY")
NON_CASH_INVESTMENT_ACTIVITIES = ("SPLIT", "BONUS")


@dataclass(frozen=True)
class AccountBalanceSummary:
    """Computed balance breakdown for a single account."""

    account: Account
    opening_balance_paise: int
    income_paise: int
    expense_paise: int
    transfers_in_paise: int
    transfers_out_paise: int
    investment_inflows_paise: int
    investment_outflows_paise: int
    current_balance_paise: int
    outstanding_liability_paise: int
    last_transaction_date: str | None = None


@dataclass(frozen=True)
class DataFreshnessSummary:
    """Tracks the latest dates up to which ledger and investment data are updated."""

    latest_transaction_date: str | None
    transaction_count: int
    latest_valuation_date: str | None
    last_import_filename: str | None
    last_import_at: str | None
    last_import_rows: int


def format_short_date(iso_date: str | None) -> str:
    """Format YYYY-MM-DD as '12 Dec 2026', or '—' when empty."""
    if not iso_date:
        return "—"
    try:
        return date.fromisoformat(iso_date[:10]).strftime("%d %b %Y")
    except ValueError:
        return iso_date


@dataclass(frozen=True)
class NetWorthSummary:
    """Consolidated net worth breakdown across liquid, investment, and liability accounts."""

    liquid_balance_paise: int
    investment_assets_paise: int
    investment_accounts_cash_paise: int
    total_investments_paise: int
    liabilities_paise: int
    net_worth_paise: int


def compute_account_balances(
    session: Session,
    *,
    include_inactive: bool = False,
    as_of_date: str | None = None,
    user_id: int | None = None,
) -> list[AccountBalanceSummary]:
    """Compute exact balances for a user's accounts using opening balance and ledger movements."""
    owner_id = resolve_user_id(session, user_id)
    acct_stmt = (
        select(Account)
        .where(Account.user_id == owner_id)
        .order_by(Account.is_active.desc(), Account.account_type, Account.name)
    )
    if not include_inactive:
        acct_stmt = acct_stmt.where(Account.is_active.is_(True))
    accounts = list(session.scalars(acct_stmt).all())
    if not accounts:
        return []

    date_filter = [Transaction.user_id == owner_id]
    if as_of_date:
        date_filter.append(Transaction.transaction_date <= as_of_date)

    # Aggregate source-account movements (INCOME, EXPENSE, TRANSFER out, INVESTMENT out/in)
    inv_activity = InvestmentTransaction.activity_type
    inv_inflow_expr = case(
        (
            (Transaction.transaction_type == "INVESTMENT")
            & (inv_activity.in_(INFLOW_INVESTMENT_ACTIVITIES)),
            Transaction.amount_paise,
        ),
        else_=0,
    )
    inv_outflow_expr = case(
        (
            (Transaction.transaction_type == "INVESTMENT")
            & (
                inv_activity.is_(None)
                | (~inv_activity.in_(INFLOW_INVESTMENT_ACTIVITIES + NON_CASH_INVESTMENT_ACTIVITIES))
            ),
            Transaction.amount_paise,
        ),
        else_=0,
    )

    src_stmt = (
        select(
            Transaction.account_id,
            func.coalesce(
                func.sum(
                    case((Transaction.transaction_type == "INCOME", Transaction.amount_paise), else_=0)
                ),
                0,
            ).label("income"),
            func.coalesce(
                func.sum(
                    case((Transaction.transaction_type == "EXPENSE", Transaction.amount_paise), else_=0)
                ),
                0,
            ).label("expense"),
            func.coalesce(
                func.sum(
                    case((Transaction.transaction_type == "TRANSFER", Transaction.amount_paise), else_=0)
                ),
                0,
            ).label("transfers_out"),
            func.coalesce(func.sum(inv_inflow_expr), 0).label("inv_in"),
            func.coalesce(func.sum(inv_outflow_expr), 0).label("inv_out"),
            func.max(Transaction.transaction_date).label("max_src_date"),
        )
        .outerjoin(
            InvestmentTransaction,
            InvestmentTransaction.transaction_id == Transaction.id,
        )
        .where(*date_filter)
        .group_by(Transaction.account_id)
    )
    src_rows = {row.account_id: row for row in session.execute(src_stmt)}

    # Aggregate incoming transfers per destination_account_id
    dst_stmt = (
        select(
            Transaction.destination_account_id,
            func.coalesce(func.sum(Transaction.amount_paise), 0).label("transfers_in"),
            func.max(Transaction.transaction_date).label("max_dst_date"),
        )
        .where(
            Transaction.transaction_type == "TRANSFER",
            Transaction.destination_account_id.is_not(None),
            *date_filter,
        )
        .group_by(Transaction.destination_account_id)
    )
    dst_rows = {
        row.destination_account_id: (int(row.transfers_in), row.max_dst_date)
        for row in session.execute(dst_stmt)
    }

    summaries: list[AccountBalanceSummary] = []
    for account in accounts:
        src = src_rows.get(account.id)
        income = int(src.income) if src else 0
        expense = int(src.expense) if src else 0
        transfers_out = int(src.transfers_out) if src else 0
        inv_in = int(src.inv_in) if src else 0
        inv_out = int(src.inv_out) if src else 0
        max_src_date = src.max_src_date if src else None
        transfers_in, max_dst_date = dst_rows.get(account.id, (0, None))
        last_txn_date = max(
            [d for d in (max_src_date, max_dst_date) if d],
            default=None,
        )

        net_delta = income - expense - transfers_out + transfers_in - inv_out + inv_in

        if account.account_type in LIABILITY_ACCOUNT_TYPES:
            # For liability accounts, opening_balance_paise represents opening debt owed;
            # expenses/outgoing transfers increase debt while repayments/income decrease it.
            outstanding = int(account.opening_balance_paise) - net_delta
            current_balance = -outstanding
        else:
            outstanding = 0
            current_balance = int(account.opening_balance_paise) + net_delta

        summaries.append(
            AccountBalanceSummary(
                account=account,
                opening_balance_paise=int(account.opening_balance_paise),
                income_paise=income,
                expense_paise=expense,
                transfers_in_paise=transfers_in,
                transfers_out_paise=transfers_out,
                investment_inflows_paise=inv_in,
                investment_outflows_paise=inv_out,
                current_balance_paise=current_balance,
                outstanding_liability_paise=outstanding,
                last_transaction_date=last_txn_date,
            )
        )

    return summaries


def compute_data_freshness(
    session: Session, *, user_id: int | None = None
) -> DataFreshnessSummary:
    """Return latest transaction date, investment valuation date, and last completed import for a user."""
    owner_id = resolve_user_id(session, user_id)
    txn_row = session.execute(
        select(
            func.max(Transaction.transaction_date).label("max_date"),
            func.count(Transaction.id).label("cnt"),
        ).where(Transaction.user_id == owner_id)
    ).one()
    latest_val_date = session.scalar(
        select(func.max(InvestmentAsset.valuation_date)).where(
            InvestmentAsset.user_id == owner_id,
            InvestmentAsset.is_active.is_(True),
        )
    )
    last_batch = session.scalar(
        select(ImportBatch)
        .where(ImportBatch.user_id == owner_id, ImportBatch.status == "COMPLETED")
        .order_by(ImportBatch.id.desc())
        .limit(1)
    )
    return DataFreshnessSummary(
        latest_transaction_date=txn_row.max_date,
        transaction_count=int(txn_row.cnt or 0),
        latest_valuation_date=latest_val_date,
        last_import_filename=last_batch.source_filename if last_batch else None,
        last_import_at=(last_batch.completed_at or last_batch.created_at) if last_batch else None,
        last_import_rows=int(last_batch.rows_imported) if last_batch else 0,
    )


def compute_net_worth_summary(
    session: Session, *, user_id: int | None = None
) -> NetWorthSummary:
    """Compute consolidated liquid, investment, liability, and net worth totals for a user."""
    owner_id = resolve_user_id(session, user_id)
    account_summaries = compute_account_balances(
        session, include_inactive=False, user_id=owner_id
    )

    liquid_paise = sum(
        s.current_balance_paise
        for s in account_summaries
        if s.account.account_type in LIQUID_ACCOUNT_TYPES
    )
    inv_cash_paise = sum(
        s.current_balance_paise
        for s in account_summaries
        if s.account.account_type in INVESTMENT_ACCOUNT_TYPES
    )
    liabilities_paise = sum(
        s.outstanding_liability_paise
        for s in account_summaries
        if s.account.account_type in LIABILITY_ACCOUNT_TYPES
    )

    assets_value = session.scalar(
        select(func.coalesce(func.sum(InvestmentAsset.current_value_paise), 0)).where(
            InvestmentAsset.user_id == owner_id,
            InvestmentAsset.is_active.is_(True),
        )
    )
    assets_paise = int(assets_value or 0)
    total_investments = assets_paise + inv_cash_paise
    net_worth = liquid_paise + total_investments - liabilities_paise

    return NetWorthSummary(
        liquid_balance_paise=liquid_paise,
        investment_assets_paise=assets_paise,
        investment_accounts_cash_paise=inv_cash_paise,
        total_investments_paise=total_investments,
        liabilities_paise=liabilities_paise,
        net_worth_paise=net_worth,
    )
