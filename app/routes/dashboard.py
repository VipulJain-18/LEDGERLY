"""Decision-support dashboard and server-side PNG chart routes."""

from __future__ import annotations

from datetime import date

from flask import Blueprint, abort, make_response, render_template, request

from app.extensions import db_session
from app.services.analytics import (
    compute_expense_by_category,
    compute_holding_allocation,
    compute_monthly_cashflow,
    compute_period_summary,
)
from app.services.auth import get_current_user, login_required
from app.services.balances import compute_account_balances, compute_net_worth_summary
from app.services.charts import (
    generate_cashflow_chart,
    generate_expense_breakdown_chart,
    generate_holding_allocation_chart,
)
from app.services.ledger import get_app_setting, validate_iso_date

dashboard_bp = Blueprint("dashboard", __name__)


def _subtract_months_start(ref: date, months_back: int) -> str:
    total = ref.year * 12 + (ref.month - 1) - (months_back - 1)
    y, m = total // 12, (total % 12) + 1
    return date(y, m, 1).isoformat()


def _resolve_period(
    period_key: str, raw_start: str | None, raw_end: str | None
) -> tuple[str, str | None, str | None, int, str]:
    today = date.today()
    key = (period_key or "12_months").strip()

    if key == "current_month":
        start = today.replace(day=1).isoformat()
        end = today.isoformat()
        return key, start, end, 6, today.strftime("%B %Y")
    if key == "3_months":
        start = _subtract_months_start(today, 3)
        return key, start, today.isoformat(), 3, "Last 3 Months"
    if key == "6_months":
        start = _subtract_months_start(today, 6)
        return key, start, today.isoformat(), 6, "Last 6 Months"
    if key == "all_time":
        return key, None, None, 12, "All Time"
    if key == "custom" and (raw_start or raw_end):
        start_val = None
        end_val = None
        try:
            if raw_start:
                start_val = validate_iso_date(raw_start, "Start date")
            if raw_end:
                end_val = validate_iso_date(raw_end, "End date")
        except ValueError:
            start_val, end_val = None, None
        label = f"{start_val or 'Start'} to {end_val or 'Today'}"
        return "custom", start_val, end_val, 12, label

    # Default: 12_months
    start = _subtract_months_start(today, 12)
    return "12_months", start, today.isoformat(), 12, "Last 12 Months"


@dashboard_bp.route("/")
@dashboard_bp.route("/dashboard")
@login_required
def index():
    """Render the decision-support dashboard."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    default_period_setting = get_app_setting(
        session, "dashboard_default_period", "12_months", user_id=uid
    )
    normalized_default = (
        "12_months" if default_period_setting == "12 months" else default_period_setting
    )

    period_key, start_date, end_date, chart_months, period_label = _resolve_period(
        request.args.get("period", normalized_default),
        request.args.get("start_date"),
        request.args.get("end_date"),
    )

    net_worth = compute_net_worth_summary(session, user_id=uid)
    account_balances = compute_account_balances(session, include_inactive=False, user_id=uid)
    period_summary = compute_period_summary(
        session, start_date=start_date, end_date=end_date, user_id=uid
    )
    monthly_series = compute_monthly_cashflow(session, months=chart_months, user_id=uid)
    expense_breakdown = compute_expense_by_category(
        session, start_date=start_date, end_date=end_date, user_id=uid
    )
    holding_allocation = compute_holding_allocation(session, user_id=uid)

    return render_template(
        "dashboard.html",
        period_key=period_key,
        start_date=start_date or "",
        end_date=end_date or "",
        chart_months=chart_months,
        period_label=period_label,
        net_worth=net_worth,
        account_balances=account_balances,
        period_summary=period_summary,
        monthly_series=monthly_series,
        expense_breakdown=expense_breakdown,
        holding_allocation=holding_allocation,
    )


@dashboard_bp.route("/dashboard/charts/<chart_name>.png")
@login_required
def chart_image(chart_name: str):
    """Generate and serve a server-side Matplotlib PNG chart without caching stale data."""
    from flask import current_app

    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    charts_dir = current_app.config["CHARTS_DIR"]
    charts_dir.mkdir(parents=True, exist_ok=True)

    period_key, start_date, end_date, chart_months, _ = _resolve_period(
        request.args.get("period", "12_months"),
        request.args.get("start_date"),
        request.args.get("end_date"),
    )

    if chart_name == "cashflow":
        series = compute_monthly_cashflow(session, months=chart_months, user_id=uid)
        out_path = generate_cashflow_chart(series, charts_dir / f"user_{uid}_cashflow.png")
    elif chart_name == "expenses":
        items = compute_expense_by_category(
            session, start_date=start_date, end_date=end_date, user_id=uid
        )
        out_path = generate_expense_breakdown_chart(items, charts_dir / f"user_{uid}_expenses.png")
    elif chart_name == "allocation":
        items = compute_holding_allocation(session, user_id=uid)
        out_path = generate_holding_allocation_chart(items, charts_dir / f"user_{uid}_allocation.png")
    else:
        abort(404)

    png_bytes = out_path.read_bytes()
    response = make_response(png_bytes)
    response.headers["Content-Type"] = "image/png"
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response
