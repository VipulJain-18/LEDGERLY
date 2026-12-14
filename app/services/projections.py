"""Runway and future corpus projection service with explicit assumptions."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from app.services.analytics import MonthlyCashflowPoint


@dataclass(frozen=True)
class ProjectionPoint:
    """Milestone snapshot in a future corpus projection."""

    month: int
    label: str
    projected_corpus_paise: int
    total_contributed_paise: int
    estimated_growth_paise: int


@dataclass(frozen=True)
class ProjectionResult:
    """Complete runway and future corpus estimate with all visible assumptions."""

    liquid_balance_paise: int
    average_monthly_expense_paise: int
    runway_months: Decimal | None
    starting_corpus_paise: int
    monthly_surplus_paise: int
    months: int
    annual_return_percent: Decimal
    future_corpus_paise: int
    total_contributions_paise: int
    estimated_growth_paise: int
    schedule: list[ProjectionPoint]


def compute_average_monthly_metrics(
    monthly_series: list[MonthlyCashflowPoint],
) -> tuple[int, int]:
    """Compute average monthly expense and surplus across active months."""
    active_months = [
        p for p in monthly_series if p.income_paise > 0 or p.expense_paise > 0
    ]
    if not active_months:
        return 0, 0
    count = Decimal(len(active_months))
    avg_expense = int(
        (Decimal(sum(p.expense_paise for p in active_months)) / count).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    avg_surplus = int(
        (Decimal(sum(p.surplus_paise for p in active_months)) / count).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    return avg_expense, avg_surplus


def compute_runway_months(
    liquid_balance_paise: int, average_monthly_expense_paise: int
) -> Decimal | None:
    """Compute emergency runway in months, or None when average expenses <= 0."""
    if average_monthly_expense_paise <= 0:
        return None
    if liquid_balance_paise <= 0:
        return Decimal("0.0")
    runway = Decimal(liquid_balance_paise) / Decimal(average_monthly_expense_paise)
    return runway.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def compute_projection(
    *,
    liquid_balance_paise: int,
    average_monthly_expense_paise: int,
    starting_corpus_paise: int,
    monthly_surplus_paise: int,
    months: int = 60,
    annual_return_percent: Decimal | str = Decimal("0"),
) -> ProjectionResult:
    """Compute linear or monthly-compounded corpus projection using Decimal math."""
    safe_months = max(1, min(int(months), 600))
    rate_pct = Decimal(str(annual_return_percent))
    if rate_pct < Decimal("0"):
        raise ValueError("Assumed annual return cannot be negative.")

    corpus = Decimal(int(starting_corpus_paise))
    surplus = Decimal(int(monthly_surplus_paise))
    monthly_rate = rate_pct / Decimal("100") / Decimal("12")

    schedule: list[ProjectionPoint] = [
        ProjectionPoint(
            month=0,
            label="Now",
            projected_corpus_paise=int(corpus),
            total_contributed_paise=int(corpus),
            estimated_growth_paise=0,
        )
    ]

    step_interval = 12 if safe_months >= 24 else max(1, safe_months // 6)
    balance = corpus
    for m in range(1, safe_months + 1):
        if monthly_rate > 0:
            balance = balance * (Decimal("1") + monthly_rate) + surplus
        else:
            balance = balance + surplus

        if m % step_interval == 0 or m == safe_months:
            rounded_balance = int(balance.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            contributed = int(corpus + (surplus * Decimal(m)))
            growth = rounded_balance - contributed
            label = f"Yr {m // 12}" if m % 12 == 0 else f"Mo {m}"
            schedule.append(
                ProjectionPoint(
                    month=m,
                    label=label,
                    projected_corpus_paise=rounded_balance,
                    total_contributed_paise=contributed,
                    estimated_growth_paise=growth,
                )
            )

    final_corpus = schedule[-1].projected_corpus_paise
    total_contributed = int(corpus + (surplus * Decimal(safe_months)))
    estimated_growth = final_corpus - total_contributed

    return ProjectionResult(
        liquid_balance_paise=int(liquid_balance_paise),
        average_monthly_expense_paise=int(average_monthly_expense_paise),
        runway_months=compute_runway_months(
            liquid_balance_paise, average_monthly_expense_paise
        ),
        starting_corpus_paise=int(starting_corpus_paise),
        monthly_surplus_paise=int(monthly_surplus_paise),
        months=safe_months,
        annual_return_percent=rate_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        future_corpus_paise=final_corpus,
        total_contributions_paise=total_contributed,
        estimated_growth_paise=estimated_growth,
        schedule=schedule,
    )
