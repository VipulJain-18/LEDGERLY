"""CSV and multi-sheet Excel export routes for filtered or complete ledger downloads."""

from __future__ import annotations

from datetime import date

from flask import Blueprint, make_response

from app.extensions import db_session
from app.routes.transactions import extract_transaction_filter
from app.services.auth import get_current_user, login_required
from app.services.excel_export import export_ledger_workbook_bytes
from app.services.exports import export_transactions_csv

exports_bp = Blueprint("exports", __name__, url_prefix="/exports")


@exports_bp.route("/transactions.csv")
@login_required
def export_transactions():
    """Download filtered or full ledger transactions as UTF-8 CSV."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    filters = extract_transaction_filter(user_id=uid)
    csv_text = export_transactions_csv(session, filters, user_id=uid)

    filename = f"ledgerly-transactions-{date.today().isoformat()}.csv"
    response = make_response(csv_text)
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response


@exports_bp.route("/ledger.xlsx")
@login_required
def export_excel():
    """Download 3-sheet dynamically linked Excel workbook (Summary, Base_Statement, Peer_&_Counterparty)."""
    session = db_session()
    uid = get_current_user().id  # type: ignore[union-attr]
    filters = extract_transaction_filter(user_id=uid)
    xlsx_bytes = export_ledger_workbook_bytes(session, filters, user_id=uid)

    filename = f"ledgerly-accounting-report-{date.today().isoformat()}.xlsx"
    response = make_response(xlsx_bytes)
    response.headers["Content-Type"] = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response.headers["Content-Disposition"] = f"attachment; filename={filename}"
    return response
