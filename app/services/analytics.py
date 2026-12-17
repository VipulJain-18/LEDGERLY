"""Cash flow, savings rate, expense breakdown, and asset allocation analytics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models import ASSET_CLASS_LABELS, Category, InvestmentAsset, Transaction
from app.services.ledger import resolve_user_id


@dataclass(frozen=True)
class PeriodSummary:
    """Income, expense, surplus, and savings rate for a date window."""

    income_paise: int
    expense_paise: int
    surplus_paise: int
    savings_rate_percent: Decimal | None


@dataclass(frozen=True)
class MonthlyCashflowPoint:
    """Single month cash flow summary."""

    month_key: str  # YYYY-MM
    month_label: str  # e.g., Apr 2026
    income_paise: int
    expense_paise: int
    surplus_paise: int
    savings_rate_percent: Decimal | None


@dataclass(frozen=True)
class CategoryBreakdownItem:
    """Aggregated expense total for one category."""

    category_id: int | None
    category_name: str
    total_paise: int
    share_percent: Decimal


@dataclass(frozen=True)
class AssetAllocationItem:
    """Aggregated active investment value for one asset class."""

    asset_class: str
    label: str
    total_paise: int
    share_percent: Decimal


@dataclass(frozen=True)
class HoldingAllocationItem:
    """Individual active investment holding share/scheme breakdown."""

    asset_id: int
    name: str
    symbol: str
    asset_class: str
    asset_class_label: str
    total_paise: int
    share_percent: Decimal


def compute_savings_rate(income_paise: int, expense_paise: int) -> Decimal | None:
    """Calculate Savings Rate (%) = (Income - Expenses) / Income * 100, or None if income == 0."""
    if income_paise <= 0:
        return None
    rate = (Decimal(income_paise - expense_paise) / Decimal(income_paise)) * Decimal("100")
    return rate.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def compute_period_summary(
    session: Session,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    user_id: int | None = None,
) -> PeriodSummary:
    """Compute consolidated income, expenses, surplus, and savings rate.

    Transfers and investment purchases are strictly excluded from income/expense totals.
    """
    owner_id = resolve_user_id(session, user_id)
    conditions = [
        Transaction.user_id == owner_id,
        Transaction.transaction_type.in_(("INCOME", "EXPENSE")),
    ]
    if start_date:
        conditions.append(Transaction.transaction_date >= start_date)
    if end_date:
        conditions.append(Transaction.transaction_date <= end_date)

    row = session.execute(
        select(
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
        ).where(and_(*conditions))
    ).one()

    income = int(row.income or 0)
    expense = int(row.expense or 0)
    surplus = income - expense
    return PeriodSummary(
        income_paise=income,
        expense_paise=expense,
        surplus_paise=surplus,
        savings_rate_percent=compute_savings_rate(income, expense),
    )


def _subtract_months(year: int, month: int, delta: int) -> tuple[int, int]:
    total_months = year * 12 + (month - 1) - delta
    return total_months // 12, (total_months % 12) + 1


def compute_monthly_cashflow(
    session: Session,
    *,
    months: int = 12,
    end_date: date | None = None,
    user_id: int | None = None,
) -> list[MonthlyCashflowPoint]:
    """Return chronological monthly income, expense, surplus, and savings rate series."""
    owner_id = resolve_user_id(session, user_id)
    ref_date = end_date or date.today()
    safe_months = max(1, min(months, 36))

    month_keys: list[str] = []
    for offset in range(safe_months - 1, -1, -1):
        y, m = _subtract_months(ref_date.year, ref_date.month, offset)
        month_keys.append(f"{y:04d}-{m:02d}")

    start_bound = f"{month_keys[0]}-01"
    end_bound = ref_date.isoformat()

    month_expr = func.substr(Transaction.transaction_date, 1, 7)
    rows = session.execute(
        select(
            month_expr.label("month_key"),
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
        )
        .where(
            Transaction.user_id == owner_id,
            Transaction.transaction_type.in_(("INCOME", "EXPENSE")),
            Transaction.transaction_date >= start_bound,
            Transaction.transaction_date <= end_bound,
        )
        .group_by(month_expr)
    ).all()

    by_month = {
        r.month_key: (int(r.income or 0), int(r.expense or 0))
        for r in rows
    }

    series: list[MonthlyCashflowPoint] = []
    for key in month_keys:
        income, expense = by_month.get(key, (0, 0))
        year_num, month_num = int(key[:4]), int(key[5:7])
        label = date(year_num, month_num, 1).strftime("%b %Y")
        series.append(
            MonthlyCashflowPoint(
                month_key=key,
                month_label=label,
                income_paise=income,
                expense_paise=expense,
                surplus_paise=income - expense,
                savings_rate_percent=compute_savings_rate(income, expense),
            )
        )
    return series


def compute_expense_by_category(
    session: Session,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    user_id: int | None = None,
) -> list[CategoryBreakdownItem]:
    """Aggregate EXPENSE transactions by category for the given period."""
    owner_id = resolve_user_id(session, user_id)
    conditions = [
        Transaction.user_id == owner_id,
        Transaction.transaction_type == "EXPENSE",
    ]
    if start_date:
        conditions.append(Transaction.transaction_date >= start_date)
    if end_date:
        conditions.append(Transaction.transaction_date <= end_date)

    rows = session.execute(
        select(
            Transaction.category_id,
            Category.name,
            func.coalesce(func.sum(Transaction.amount_paise), 0).label("total"),
        )
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(and_(*conditions))
        .group_by(Transaction.category_id, Category.name)
        .order_by(func.sum(Transaction.amount_paise).desc())
    ).all()

    grand_total = sum(int(r.total or 0) for r in rows)
    if grand_total <= 0:
        return []

    items: list[CategoryBreakdownItem] = []
    for r in rows:
        total = int(r.total or 0)
        if total <= 0:
            continue
        share = ((Decimal(total) / Decimal(grand_total)) * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        items.append(
            CategoryBreakdownItem(
                category_id=r.category_id,
                category_name=r.name or "Uncategorized",
                total_paise=total,
                share_percent=share,
            )
        )
    return items


def compute_asset_allocation(
    session: Session, *, user_id: int | None = None
) -> list[AssetAllocationItem]:
    """Group active investment holdings by asset class."""
    owner_id = resolve_user_id(session, user_id)
    rows = session.execute(
        select(
            InvestmentAsset.asset_class,
            func.coalesce(func.sum(InvestmentAsset.current_value_paise), 0).label("total"),
        )
        .where(
            InvestmentAsset.user_id == owner_id,
            InvestmentAsset.is_active.is_(True),
        )
        .group_by(InvestmentAsset.asset_class)
        .order_by(func.sum(InvestmentAsset.current_value_paise).desc())
    ).all()

    grand_total = sum(int(r.total or 0) for r in rows)
    if grand_total <= 0:
        return []

    items: list[AssetAllocationItem] = []
    for r in rows:
        total = int(r.total or 0)
        if total <= 0:
            continue
        share = ((Decimal(total) / Decimal(grand_total)) * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        items.append(
            AssetAllocationItem(
                asset_class=r.asset_class,
                label=ASSET_CLASS_LABELS.get(r.asset_class, r.asset_class),
                total_paise=total,
                share_percent=share,
            )
        )
    return items


def compute_holding_allocation(
    session: Session, *, user_id: int | None = None
) -> list[HoldingAllocationItem]:
    """Return active investment holdings individually by share/scheme name and portfolio %."""
    owner_id = resolve_user_id(session, user_id)
    assets = list(
        session.scalars(
            select(InvestmentAsset)
            .where(
                InvestmentAsset.user_id == owner_id,
                InvestmentAsset.is_active.is_(True),
                InvestmentAsset.current_value_paise > 0,
            )
            .order_by(InvestmentAsset.current_value_paise.desc(), InvestmentAsset.name)
        ).all()
    )
    grand_total = sum(int(a.current_value_paise or 0) for a in assets)
    if grand_total <= 0:
        return []

    items: list[HoldingAllocationItem] = []
    for asset in assets:
        total = int(asset.current_value_paise)
        share = ((Decimal(total) / Decimal(grand_total)) * Decimal("100")).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        items.append(
            HoldingAllocationItem(
                asset_id=asset.id,
                name=asset.name,
                symbol=asset.symbol_or_identifier or "",
                asset_class=asset.asset_class,
                asset_class_label=ASSET_CLASS_LABELS.get(asset.asset_class, asset.asset_class),
                total_paise=total,
                share_percent=share,
            )
        )
    return items
