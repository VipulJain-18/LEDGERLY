"""Tests for CSV/XLSX import parsing, duplicate review, and CSV export."""

from __future__ import annotations

import io

import openpyxl

from app.services.exports import export_transactions_csv
from app.services.imports import build_import_preview, commit_import_preview
from app.services.ledger import TransactionFilter, create_account


def test_csv_import_duplicate_detection_and_export(session):
    create_account(
        session,
        name="HDFC Savings",
        account_type="SAVINGS",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )

    csv_payload = (
        "transaction_date,transaction_type,amount_inr,account,category,payment_mode,description\n"
        "2026-04-01,INCOME,75000.00,HDFC Savings,Salary,BANK_TRANSFER,April Salary\n"
        "2026-04-02,EXPENSE,1250.00,HDFC Savings,Groceries,UPI,Local Mart\n"
        "2026-04-02,EXPENSE,1250.00,HDFC Savings,Groceries,UPI,Local Mart\n"
    ).encode("utf-8")

    preview = build_import_preview(
        session,
        filename="april.csv",
        file_bytes=csv_payload,
        auto_create_categories=True,
    )
    assert preview.new_count == 2
    assert preview.duplicate_count == 1
    assert preview.error_count == 0

    # Commit only NEW rows (rows 2 and 3; row 4 is duplicate)
    selected = {r.row_number for r in preview.rows if r.status == "NEW"}
    batch = commit_import_preview(session, preview, selected)
    assert batch.rows_imported == 2
    assert batch.rows_skipped == 1
    assert batch.rows_flagged_duplicate == 1

    # Re-importing the same CSV flags existing rows as DUPLICATE
    second_preview = build_import_preview(
        session,
        filename="april.csv",
        file_bytes=csv_payload,
        auto_create_categories=True,
    )
    assert second_preview.new_count == 0
    assert second_preview.duplicate_count == 3

    exported = export_transactions_csv(session, TransactionFilter(transaction_type="EXPENSE"))
    assert "Local Mart" in exported
    assert "April Salary" not in exported


def test_xlsx_import_parsing(session):
    create_account(
        session,
        name="Axis Bank",
        account_type="SAVINGS",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["date", "type", "amount", "account", "category", "description"])
    ws.append(["2026-04-10", "EXPENSE", "450.75", "Axis Bank", "Dining", "Lunch"])
    stream = io.BytesIO()
    wb.save(stream)

    preview = build_import_preview(
        session,
        filename="statement.xlsx",
        file_bytes=stream.getvalue(),
        auto_create_categories=True,
    )
    assert preview.file_format == "XLSX"
    assert preview.new_count == 1
    assert preview.rows[0].amount_paise == 45075


def test_bank_statement_xlsx_with_metadata_rows_and_debit_credit_columns(session):
    acct = create_account(
        session,
        name="AU Small Finance",
        account_type="SAVINGS",
        opening_balance_paise=0,
        opening_balance_date="2026-04-01",
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    # Bank banner & blank rows above header
    ws.append(["Account Statement", "", "", "", "", "", ""])
    ws.append(["Customer Name: Vipul", "", "", "", "", "", ""])
    ws.append([])
    ws.append(
        [
            "Transaction  Date",
            "Value Date",
            "Description/Narration",
            "Cheque/ Reference No.",
            "Debit (₹)",
            "Credit (₹)",
            "Balance (₹)",
        ]
    )
    ws.append(
        [
            "01 Apr 2026",
            "01 Apr 2026",
            "UPI/DR/609126620631/SHORYA MANGAL/Paid via Navi UPI",
            "UPI00196754438820260401082109",
            "200.00",
            None,
            "27,891.77",
        ]
    )
    ws.append(
        [
            "01 Apr 2026",
            "01 Apr 2026",
            "UPI/DR/609133935807/TRINITYMOTORS/Paid via Navi UPI",
            "UPI00073709446120260401173744",
            260.0,
            "",
            "27,631.77",
        ]
    )
    ws.append(
        [
            "02 Apr 2026",
            "02 Apr 2026",
            "NEFT/CR/SALARY REF",
            "NEFT998877",
            None,
            "15,000.00",
            "42,631.77",
        ]
    )
    # Trailing summary row without date should be skipped cleanly
    ws.append(["", "", "Closing Balance", "", "", "", "42,631.77"])

    stream = io.BytesIO()
    wb.save(stream)

    preview = build_import_preview(
        session,
        filename="bank_statement.xlsx",
        file_bytes=stream.getvalue(),
        default_account_id=acct.id,
        auto_create_categories=True,
    )
    assert preview.new_count == 3
    assert preview.duplicate_count == 0
    assert preview.error_count == 0

    r1, r2, r3 = preview.rows
    assert r1.transaction_date == "2026-04-01"
    assert r1.transaction_type == "EXPENSE"
    assert r1.amount_paise == 20000
    assert r1.payment_mode == "UPI"
    assert "UPI00196754438820260401082109" in r1.notes

    assert r2.transaction_type == "EXPENSE"
    assert r2.amount_paise == 26000

    assert r3.transaction_date == "2026-04-02"
    assert r3.transaction_type == "INCOME"
    assert r3.amount_paise == 1500000
    assert r3.payment_mode == "BANK_TRANSFER"

    selected = {r.row_number for r in preview.rows}
    batch = commit_import_preview(session, preview, selected)
    assert batch.rows_imported == 3


def test_import_can_create_new_account_inline_when_none_exist(session):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Transaction  Date", "Description/Narration", "Debit (₹)", "Credit (₹)"])
    ws.append(["01 Apr 2026", "UPI/DR/TEST", "200.00", ""])
    stream = io.BytesIO()
    wb.save(stream)

    preview = build_import_preview(
        session,
        filename="au.xlsx",
        file_bytes=stream.getvalue(),
        new_account_name="AU Savings Bank",
        new_account_type="SAVINGS",
    )
    assert preview.new_count == 1
    assert preview.rows[0].account_name == "AU Savings Bank"

    batch = commit_import_preview(session, preview, {r.row_number for r in preview.rows})
    assert batch.rows_imported == 1
