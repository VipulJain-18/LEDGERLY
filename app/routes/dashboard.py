"""Decision-support dashboard, projection controls, and server-side PNG chart routes."""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from flask import (
    Blueprint,
    abort,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)

from app.extensions import db_session, transaction_scope
from app.services.analytics import (
    compute_asset_allocation,
    compute_expense_by_category,
    compute_monthly_cashflow,
    compute_period_summary,
)
from app.services.auth import login_required
from app.services.balances import compute_account_balances, compute_net_worth_summary
from app.services.charts import (
    generate_asset_allocation_chart,
    generate_cashflow_chart,
    generate_expense_breakdown_chart,
    generate_projection_chart,
)
from app.services.ledger import get_app_setting, set_app_setting, validate_iso_date
from app.services.money import paise_to_rupees, rupees_to_paise
from app.services.projections import (
    compute_average_monthly_metrics,
    compute_projection,
)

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


def _build_projection_inputs(session, net_worth, monthly_series):
    avg_expense, avg_surplus = compute_average_monthly_metrics(monthly_series)

    default_months_str = get_app_setting(session, "projection_months", "60")
    default_return_str = get_app_setting(session, "projection_annual_return_percent", "0")

    raw_months = request.args.get("proj_months", default_months_str).strip()
    raw_return = request.args.get("proj_return", default_return_str).strip()
    raw_surplus = request.args.get("proj_surplus", "").strip()
    raw_corpus = request.args.get("proj_corpus", "").strip()

    proj_error: str | None = None
    try:
        months = max(1, min(int(raw_months or default_months_str), 600))
    except ValueError:
        months = 60
        proj_error = "Projection months must be a whole number; using 60 months."

    try:
        annual_return = Decimal(raw_return or default_return_str)
        if annual_return < 0:
            raise ValueError()
    except (InvalidOperation, ValueError):
        annual_return = Decimal("0")
        proj_error = "Annual return must be a non-negative number; using 0%."

    default_corpus = max(0, net_worth.total_investments_paise + max(0, net_worth.liquid_balance_paise))
    if raw_corpus:
        try:
            starting_corpus = rupees_to_paise(raw_corpus, allow_zero=True)
        except ValueError:
            starting_corpus = default_corpus
            proj_error = "Invalid starting corpus amount; using current investable corpus."
    else:
        starting_corpus = default_corpus

    if raw_surplus:
        try:
            monthly_surplus = rupees_to_paise(raw_surplus, allow_zero=True, allow_negative=True)
        except ValueError:
            monthly_surplus = avg_surplus
            proj_error = "Invalid monthly surplus amount; using historical average."
    else:
        monthly_surplus = avg_surplus

    projection = compute_projection(
        liquid_balance_paise=net_worth.liquid_balance_paise,
        average_monthly_expense_paise=avg_expense,
        starting_corpus_paise=starting_corpus,
        monthly_surplus_paise=monthly_surplus,
        months=months,
        annual_return_percent=annual_return,
    )
    return projection, proj_error


@dashboard_bp.route("/")
@dashboard_bp.route("/dashboard")
@login_required
def index():
    """Render the decision-support dashboard."""
    session = db_session()
    default_period_setting = get_app_setting(session, "dashboard_default_period", "12_months")
    normalized_default = (
        "12_months" if default_period_setting == "12 months" else default_period_setting
    )

    period_key, start_date, end_date, chart_months, period_label = _resolve_period(
        request.args.get("period", normalized_default),
        request.args.get("start_date"),
        request.args.get("end_date"),
    )

    net_worth = compute_net_worth_summary(session)
    account_balances = compute_account_balances(session, include_inactive=False)
    period_summary = compute_period_summary(session, start_date=start_date, end_date=end_date)
    monthly_series = compute_monthly_cashflow(session, months=chart_months)
    expense_breakdown = compute_expense_by_category(
        session, start_date=start_date, end_date=end_date
    )
    asset_allocation = compute_asset_allocation(session)
    projection, proj_error = _build_projection_inputs(session, net_worth, monthly_series)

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
        asset_allocation=asset_allocation,
        projection=projection,
        proj_error=proj_error,
        proj_corpus_input=paise_to_rupees(projection.starting_corpus_paise),
        proj_surplus_input=paise_to_rupees(projection.monthly_surplus_paise),
    )


@dashboard_bp.route("/dashboard/assumptions", methods=["POST"])
@login_required
def save_assumptions():
    """Persist default projection assumptions in app_settings."""
    raw_months = request.form.get("proj_months", "60").strip()
    raw_return = request.form.get("proj_return", "0").strip()
    try:
        months = max(1, min(int(raw_months), 600))
        ret = Decimal(raw_return)
        if ret < 0:
            raise ValueError()
    except (ValueError, InvalidOperation):
        flash("Please enter valid non-negative projection defaults.", "danger")
        return redirect(url_for("dashboard.index"))

    with transaction_scope() as session:
        set_app_setting(session, "projection_months", str(months))
        set_app_setting(session, "projection_annual_return_percent", str(ret))

    flash("Default projection assumptions saved.", "success")
    return redirect(
        url_for(
            "dashboard.index",
            period=request.form.get("period", "12_months"),
            proj_months=months,
            proj_return=str(ret),
            proj_corpus=request.form.get("proj_corpus", ""),
            proj_surplus=request.form.get("proj_surplus", ""),
        )
    )


@dashboard_bp.route("/dashboard/charts/<chart_name>.png")
@login_required
def chart_image(chart_name: str):
    """Generate and serve a server-side Matplotlib PNG chart without caching stale data."""
    from flask import current_app

    session = db_session()
    charts_dir = current_app.config["CHARTS_DIR"]
    charts_dir.mkdir(parents=True, exist_ok=True)

    period_key, start_date, end_date, chart_months, _ = _resolve_period(
        request.args.get("period", "12_months"),
        request.args.get("start_date"),
        request.args.get("end_date"),
    )

    if chart_name == "cashflow":
        series = compute_monthly_cashflow(session, months=chart_months)
        out_path = generate_cashflow_chart(series, charts_dir / "cashflow.png")
    elif chart_name == "expenses":
        items = compute_expense_by_category(session, start_date=start_date, end_date=end_date)
        out_path = generate_expense_breakdown_chart(items, charts_dir / "expenses.png")
    elif chart_name == "allocation":
        items = compute_asset_allocation(session)
        out_path = generate_asset_allocation_chart(items, charts_dir / "allocation.png")
    elif chart_name == "projection":
        net_worth = compute_net_worth_summary(session)
        series = compute_monthly_cashflow(session, months=chart_months)
        projection, _ = _build_projection_inputs(session, net_worth, series)
        out_path = generate_projection_chart(projection, charts_dir / "projection.png")
    else:
        abort(404)

    png_bytes = out_path.read_bytes()
    response = make_response(png_bytes)
    response.headers["Content-Type"] = "image/png"
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response
