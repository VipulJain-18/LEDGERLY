"""CSV/Excel import routes with duplicate review and batch audit history."""

from __future__ import annotations

from flask import (
    Blueprint,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import select

from app.extensions import db_session, transaction_scope
from app.models import Account, ImportBatch
from app.services.auth import get_current_user, login_required
from app.services.imports import (
    build_import_preview,
    commit_import_preview,
    load_preview_from_disk,
    save_preview_to_disk,
)

imports_bp = Blueprint("imports", __name__, url_prefix="/imports")


def _preview_dir():
    return current_app.config["INSTANCE_DIR"] / "import_previews"


@imports_bp.route("")
@login_required
def index():
    """Render upload form and past import batch history."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    accounts = list(
        session.scalars(
            select(Account)
            .where(Account.user_id == uid, Account.is_active.is_(True))
            .order_by(Account.name)
        ).all()
    )
    batches = list(
        session.scalars(
            select(ImportBatch)
            .where(ImportBatch.user_id == uid)
            .order_by(ImportBatch.id.desc())
            .limit(25)
        ).all()
    )
    return render_template("imports/index.html", accounts=accounts, batches=batches)


@imports_bp.route("/sample.csv")
@login_required
def download_sample_csv():
    """Provide a sample CSV template matching Ledgerly import columns."""
    sample = (
        "transaction_date,transaction_type,amount_inr,account,destination_account,category,sub_category,payment_mode,description,is_recurring,notes\n"
        "2026-04-01,INCOME,85000.00,HDFC Savings,,Salary,,BANK_TRANSFER,April Salary,1,Monthly salary credit\n"
        "2026-04-03,EXPENSE,2450.50,HDFC Savings,,Groceries,Fresh Produce,UPI,Supermarket groceries,0,\n"
        "2026-04-05,TRANSFER,15000.00,HDFC Savings,Zerodha Cash,,,BANK_TRANSFER,Monthly investment funding,1,\n"
    )
    resp = make_response(sample)
    resp.headers["Content-Type"] = "text/csv; charset=utf-8"
    resp.headers["Content-Disposition"] = "attachment; filename=ledgerly_sample_import.csv"
    return resp


@imports_bp.route("/preview", methods=["POST"])
@login_required
def preview_import():
    """Parse uploaded CSV/XLSX and display duplicate review screen."""
    uploaded = request.files.get("import_file")
    if uploaded is None or not uploaded.filename:
        flash("Please choose a .csv or .xlsx file to upload.", "danger")
        return redirect(url_for("imports.index"))

    raw_acct = request.form.get("default_account_id", "").strip()
    default_account_id = int(raw_acct) if raw_acct.isdigit() else None
    new_account_name = request.form.get("new_account_name", "").strip() or None
    new_account_type = request.form.get("new_account_type", "SAVINGS").strip() or "SAVINGS"
    auto_create_categories = request.form.get("auto_create_categories") == "1"
    auto_classify = request.form.get("auto_classify", "1") == "1"
    account_holder_hint = request.form.get("account_holder_hint", "").strip()

    file_bytes = uploaded.read()
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    try:
        preview = build_import_preview(
            session,
            filename=uploaded.filename,
            file_bytes=file_bytes,
            default_account_id=default_account_id,
            new_account_name=new_account_name,
            new_account_type=new_account_type,
            auto_create_categories=auto_create_categories,
            auto_classify=auto_classify,
            account_holder_hint=account_holder_hint,
            user_id=uid,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("imports.index"))

    save_preview_to_disk(preview, _preview_dir())
    return render_template("imports/review.html", preview=preview)


@imports_bp.route("/commit", methods=["POST"])
@login_required
def commit_import():
    """Commit user-approved rows from the duplicate review screen."""
    uid = get_current_user().id  # type: ignore[union-attr]
    token = request.form.get("preview_token", "").strip()
    preview_dir = _preview_dir()
    preview = load_preview_from_disk(token, preview_dir)
    if preview is None or (preview.user_id is not None and preview.user_id != uid):
        flash("Import preview session expired or was not found. Please upload again.", "danger")
        return redirect(url_for("imports.index"))

    selected_rows = {
        int(val)
        for val in request.form.getlist("include_row")
        if val.isdigit()
    }

    with transaction_scope() as session:
        batch = commit_import_preview(session, preview, selected_rows, user_id=uid)

    preview_file = preview_dir / f"{preview.token}.json"
    if preview_file.exists():
        preview_file.unlink()

    flash(
        f"Import completed: {batch.rows_imported} imported, {batch.rows_skipped} skipped "
        f"({batch.rows_flagged_duplicate} flagged as potential duplicates).",
        "success",
    )
    return redirect(url_for("imports.index"))
