"""Investment holdings and valuation snapshot routes."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.extensions import db_session, transaction_scope
from app.models import (
    ASSET_CLASS_LABELS,
    ASSET_CLASSES,
    INVESTMENT_ACCOUNT_TYPES,
    Account,
    InvestmentAsset,
)
from app.services.analytics import compute_asset_allocation
from app.services.auth import get_current_user, login_required
from app.services.investment_io import (
    build_investment_import_preview,
    commit_investment_preview,
    export_investments_workbook_bytes,
    load_investment_preview,
    save_investment_preview,
)
from app.services.ledger import (
    ValidationError,
    create_investment_asset,
    record_valuation_snapshot,
    update_investment_asset,
)
from app.services.money import paise_to_rupees, rupees_to_paise

investments_bp = Blueprint("investments", __name__, url_prefix="/investments")


def _parse_int_opt(raw: str | None) -> int | None:
    cleaned = (raw or "").strip()
    return int(cleaned) if cleaned.isdigit() else None


@investments_bp.route("")
@login_required
def list_investments():
    """Render portfolio summary, asset allocation, and holdings table."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    assets = list(
        session.scalars(
            select(InvestmentAsset)
            .options(joinedload(InvestmentAsset.investment_account))
            .where(InvestmentAsset.user_id == uid)
            .order_by(InvestmentAsset.is_active.desc(), InvestmentAsset.asset_class, InvestmentAsset.name)
        ).all()
    )
    allocation = compute_asset_allocation(session, user_id=uid)

    total_current_paise = sum(a.current_value_paise for a in assets if a.is_active)
    total_cost_paise = 0
    asset_rows = []
    for a in assets:
        units_dec = Decimal(a.units or "0")
        cost_basis = int((units_dec * Decimal(a.average_cost_paise)).quantize(Decimal("1")))
        if a.is_active:
            total_cost_paise += cost_basis
        gain = a.current_value_paise - cost_basis if cost_basis > 0 else 0
        asset_rows.append(
            {
                "asset": a,
                "cost_basis_paise": cost_basis,
                "gain_paise": gain,
            }
        )

    return render_template(
        "investments/list.html",
        asset_rows=asset_rows,
        allocation=allocation,
        total_current_paise=total_current_paise,
        total_cost_paise=total_cost_paise,
        total_gain_paise=total_current_paise - total_cost_paise,
    )


@investments_bp.route("/new", methods=["GET", "POST"])
@login_required
def new_asset():
    """Create a new tracked investment holding."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    inv_accounts = list(
        session.scalars(
            select(Account)
            .where(
                Account.user_id == uid,
                Account.account_type.in_(INVESTMENT_ACCOUNT_TYPES),
                Account.is_active.is_(True),
            )
            .order_by(Account.name)
        ).all()
    )
    error: str | None = None
    form_data = {
        "name": "",
        "asset_class": "MUTUAL_FUND",
        "symbol_or_identifier": "",
        "investment_account_id": "",
        "units": "0",
        "average_cost": "0.00",
        "current_value": "0.00",
        "valuation_date": date.today().isoformat(),
        "maturity_date": "",
        "notes": "",
        "is_active": True,
    }

    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "asset_class": request.form.get("asset_class", "MUTUAL_FUND"),
            "symbol_or_identifier": request.form.get("symbol_or_identifier", ""),
            "investment_account_id": request.form.get("investment_account_id", ""),
            "units": request.form.get("units", "0"),
            "average_cost": request.form.get("average_cost", "0"),
            "current_value": request.form.get("current_value", "0"),
            "valuation_date": request.form.get("valuation_date", ""),
            "maturity_date": request.form.get("maturity_date", ""),
            "notes": request.form.get("notes", ""),
            "is_active": request.form.get("is_active") == "1",
        }
        try:
            avg_cost_paise = rupees_to_paise(form_data["average_cost"] or "0", allow_zero=True)
            cur_val_paise = rupees_to_paise(form_data["current_value"] or "0", allow_zero=True)
            with transaction_scope() as tx_session:
                create_investment_asset(
                    tx_session,
                    name=form_data["name"],
                    asset_class=form_data["asset_class"],
                    symbol_or_identifier=form_data["symbol_or_identifier"],
                    investment_account_id=_parse_int_opt(form_data["investment_account_id"]),
                    units=form_data["units"] or "0",
                    average_cost_paise=avg_cost_paise,
                    current_value_paise=cur_val_paise,
                    valuation_date=form_data["valuation_date"] or None,
                    maturity_date=form_data["maturity_date"] or None,
                    notes=form_data["notes"],
                    is_active=form_data["is_active"],
                    user_id=uid,
                )
            flash("Investment asset added.", "success")
            return redirect(url_for("investments.list_investments"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "investments/form.html",
        mode="create",
        asset=None,
        form_data=form_data,
        asset_classes=ASSET_CLASSES,
        asset_class_labels=ASSET_CLASS_LABELS,
        inv_accounts=inv_accounts,
        error=error,
    )


@investments_bp.route("/<int:asset_id>/edit", methods=["GET", "POST"])
@login_required
def edit_asset(asset_id: int):
    """Edit an existing investment holding."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    asset = session.scalar(
        select(InvestmentAsset).where(
            InvestmentAsset.id == asset_id, InvestmentAsset.user_id == uid
        )
    )
    if asset is None:
        abort(404)

    inv_accounts = list(
        session.scalars(
            select(Account)
            .where(
                Account.user_id == uid,
                Account.account_type.in_(INVESTMENT_ACCOUNT_TYPES),
            )
            .order_by(Account.name)
        ).all()
    )
    error: str | None = None
    form_data = {
        "name": asset.name,
        "asset_class": asset.asset_class,
        "symbol_or_identifier": asset.symbol_or_identifier or "",
        "investment_account_id": str(asset.investment_account_id or ""),
        "units": asset.units,
        "average_cost": paise_to_rupees(asset.average_cost_paise),
        "current_value": paise_to_rupees(asset.current_value_paise),
        "valuation_date": asset.valuation_date or "",
        "maturity_date": asset.maturity_date or "",
        "notes": asset.notes or "",
        "is_active": asset.is_active,
    }

    if request.method == "POST":
        form_data = {
            "name": request.form.get("name", ""),
            "asset_class": request.form.get("asset_class", asset.asset_class),
            "symbol_or_identifier": request.form.get("symbol_or_identifier", ""),
            "investment_account_id": request.form.get("investment_account_id", ""),
            "units": request.form.get("units", "0"),
            "average_cost": request.form.get("average_cost", "0"),
            "current_value": request.form.get("current_value", "0"),
            "valuation_date": request.form.get("valuation_date", ""),
            "maturity_date": request.form.get("maturity_date", ""),
            "notes": request.form.get("notes", ""),
            "is_active": request.form.get("is_active") == "1",
        }
        try:
            avg_cost_paise = rupees_to_paise(form_data["average_cost"] or "0", allow_zero=True)
            cur_val_paise = rupees_to_paise(form_data["current_value"] or "0", allow_zero=True)
            with transaction_scope() as tx_session:
                update_investment_asset(
                    tx_session,
                    asset_id,
                    name=form_data["name"],
                    asset_class=form_data["asset_class"],
                    symbol_or_identifier=form_data["symbol_or_identifier"],
                    investment_account_id=_parse_int_opt(form_data["investment_account_id"]),
                    units=form_data["units"] or "0",
                    average_cost_paise=avg_cost_paise,
                    current_value_paise=cur_val_paise,
                    valuation_date=form_data["valuation_date"] or None,
                    maturity_date=form_data["maturity_date"] or None,
                    notes=form_data["notes"],
                    is_active=form_data["is_active"],
                    user_id=uid,
                )
            flash("Investment asset updated.", "success")
            return redirect(url_for("investments.list_investments"))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "investments/form.html",
        mode="edit",
        asset=asset,
        form_data=form_data,
        asset_classes=ASSET_CLASSES,
        asset_class_labels=ASSET_CLASS_LABELS,
        inv_accounts=inv_accounts,
        error=error,
    )


@investments_bp.route("/<int:asset_id>/valuation", methods=["GET", "POST"])
@login_required
def record_valuation(asset_id: int):
    """Record a valuation snapshot and show historical snapshots for the holding."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    asset = session.scalar(
        select(InvestmentAsset)
        .options(joinedload(InvestmentAsset.valuation_snapshots))
        .where(InvestmentAsset.id == asset_id, InvestmentAsset.user_id == uid)
    )
    if asset is None:
        abort(404)

    error: str | None = None
    form_data = {
        "valuation_date": date.today().isoformat(),
        "value_inr": paise_to_rupees(asset.current_value_paise),
        "units": asset.units,
        "source": "Manual Valuation",
        "notes": "",
    }

    if request.method == "POST":
        form_data = {
            "valuation_date": request.form.get("valuation_date", ""),
            "value_inr": request.form.get("value_inr", "0"),
            "units": request.form.get("units", asset.units),
            "source": request.form.get("source", ""),
            "notes": request.form.get("notes", ""),
        }
        try:
            value_paise = rupees_to_paise(form_data["value_inr"], allow_zero=True)
            with transaction_scope() as tx_session:
                record_valuation_snapshot(
                    tx_session,
                    investment_asset_id=asset_id,
                    valuation_date=form_data["valuation_date"],
                    value_paise=value_paise,
                    units=form_data["units"],
                    source=form_data["source"],
                    notes=form_data["notes"],
                    user_id=uid,
                )
            flash("Valuation snapshot recorded.", "success")
            return redirect(url_for("investments.record_valuation", asset_id=asset_id))
        except (ValueError, ValidationError) as exc:
            error = str(exc)

    return render_template(
        "investments/valuation.html",
        asset=asset,
        form_data=form_data,
        error=error,
    )


def _inv_preview_dir():
    return current_app.config["INSTANCE_DIR"] / "import_previews"


@investments_bp.route("/import", methods=["GET"])
@login_required
def import_page():
    """Render Groww/Excel holdings import upload form."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    inv_accounts = list(
        session.scalars(
            select(Account)
            .where(
                Account.user_id == uid,
                Account.account_type.in_(INVESTMENT_ACCOUNT_TYPES),
                Account.is_active.is_(True),
            )
            .order_by(Account.name)
        ).all()
    )
    return render_template(
        "investments/import.html",
        inv_accounts=inv_accounts,
        asset_classes=ASSET_CLASSES,
        asset_class_labels=ASSET_CLASS_LABELS,
        inv_account_types=INVESTMENT_ACCOUNT_TYPES,
    )


@investments_bp.route("/import/preview", methods=["POST"])
@login_required
def preview_import():
    """Parse Groww/Excel holdings file and render preview before committing."""
    uploaded = request.files.get("holdings_file")
    if uploaded is None or not uploaded.filename:
        flash("Please choose a .xlsx or .csv holdings statement to upload.", "danger")
        return redirect(url_for("investments.import_page"))

    default_asset_class = request.form.get("default_asset_class", "EQUITY").strip()
    default_account_id = _parse_int_opt(request.form.get("default_account_id"))
    new_account_name = request.form.get("new_account_name", "").strip() or None
    new_account_type = request.form.get("new_account_type", "EQUITY").strip() or "EQUITY"
    valuation_date_override = request.form.get("valuation_date_override", "").strip() or None

    file_bytes = uploaded.read()
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    try:
        preview = build_investment_import_preview(
            session,
            filename=uploaded.filename,
            file_bytes=file_bytes,
            default_asset_class=default_asset_class,
            default_account_id=default_account_id,
            new_account_name=new_account_name,
            new_account_type=new_account_type,
            valuation_date_override=valuation_date_override,
            user_id=uid,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("investments.import_page"))

    save_investment_preview(preview, _inv_preview_dir())
    return render_template(
        "investments/import_review.html",
        preview=preview,
        asset_class_labels=ASSET_CLASS_LABELS,
    )


@investments_bp.route("/import/commit", methods=["POST"])
@login_required
def commit_import():
    """Commit approved holdings from the Groww/Excel import review screen."""
    uid = get_current_user().id  # type: ignore[union-attr]
    token = request.form.get("preview_token", "").strip()
    preview_dir = _inv_preview_dir()
    preview = load_investment_preview(token, preview_dir)
    if preview is None or (preview.user_id is not None and preview.user_id != uid):
        flash("Investment import preview expired or was not found. Please upload again.", "danger")
        return redirect(url_for("investments.import_page"))

    selected_rows = {
        int(val) for val in request.form.getlist("include_row") if val.isdigit()
    }

    with transaction_scope() as session:
        created_cnt, updated_cnt = commit_investment_preview(
            session, preview, selected_rows, user_id=uid
        )

    preview_file = preview_dir / f"inv_{preview.token}.json"
    if preview_file.exists():
        preview_file.unlink()

    flash(
        f"Holdings import completed: {created_cnt} added, {updated_cnt} updated with valuation snapshot.",
        "success",
    )
    return redirect(url_for("investments.list_investments"))


@investments_bp.route("/export.xlsx")
@login_required
def export_excel():
    """Download Groww-compatible Holdings Statement + Asset Allocation Excel workbook."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    xlsx_bytes = export_investments_workbook_bytes(session, user_id=uid)
    filename = f"ledgerly-investments-{date.today().isoformat()}.xlsx"
    response = make_response(xlsx_bytes)
    response.headers["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response
