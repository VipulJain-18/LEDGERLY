"""Multi-sheet Excel (.xlsx) accounting & cash-flow workbook exporter."""

from __future__ import annotations

import io
from dataclasses import replace
from datetime import date
from decimal import Decimal

import openpyxl
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account
from app.services.balances import compute_account_balances
from app.services.classifier import (
    CATEGORY_META,
    _effective_category_name,
    _txn_inflow_outflow_paise,
    compute_classification_report,
    extract_counterparty,
    extract_ref_from_notes,
    infer_detailed_payment_mode,
)
from app.services.ledger import TransactionFilter, build_transaction_query, resolve_user_id

INR_FORMAT = '\\₹#,##0.00;"-₹"#,##0.00;"-"'
PCT_FORMAT = "0.0%"
COUNT_FORMAT = "#,##0"
DATE_FORMAT = "DD-MMM-YYYY"

FILL_NAVY = PatternFill("solid", fgColor="FF1B365D")
FILL_SUBTITLE = PatternFill("solid", fgColor="FF2C5282")
FILL_WHITE = PatternFill("solid", fgColor="FFFFFFFF")
FILL_ZEBRA = PatternFill("solid", fgColor="FFF8FAFC")
FILL_TOTAL = PatternFill("solid", fgColor="FFEDF2F7")
FILL_BLUE_CARD = PatternFill("solid", fgColor="FFE8F0FE")
FILL_GREEN_CARD = PatternFill("solid", fgColor="FFE6F4EA")
FILL_RED_CARD = PatternFill("solid", fgColor="FFFCE8E6")
FILL_AMBER_CARD = PatternFill("solid", fgColor="FFFEF7E0")

FONT_TITLE = Font(name="Calibri", size=13, bold=True, color="FFFFFFFF")
FONT_SUBTITLE = Font(name="Calibri", size=10, italic=True, color="FFFFFFFF")
FONT_SECTION = Font(name="Calibri", size=11, bold=True, color="FFFFFFFF")
FONT_HEADER = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
FONT_BOLD = Font(name="Calibri", size=10, bold=True, color="FF1E293B")
FONT_REG = Font(name="Calibri", size=10, bold=False, color="FF1E293B")
FONT_KPI_LABEL = Font(name="Calibri", size=9, bold=True, color="FF475569")
FONT_KPI_VALUE = Font(name="Calibri", size=12, bold=True, color="FF14213D")
FONT_GREEN = Font(name="Calibri", size=10, bold=True, color="FF0F6A4F")
FONT_RED = Font(name="Calibri", size=10, bold=True, color="FFB43733")

THIN_BORDER = Border(
    left=Side(style="thin", color="FFD0D7DE"),
    right=Side(style="thin", color="FFD0D7DE"),
    top=Side(style="thin", color="FFD0D7DE"),
    bottom=Side(style="thin", color="FFD0D7DE"),
)
TOTAL_BORDER = Border(
    top=Side(style="medium", color="FF1B365D"),
    bottom=Side(style="double", color="FF1B365D"),
    left=Side(style="thin", color="FFD0D7DE"),
    right=Side(style="thin", color="FFD0D7DE"),
)


def _paise_to_float(paise: int) -> float:
    return float(Decimal(int(paise)) / Decimal(100))


def _style_banner(ws, cell_range: str, text: str, fill: PatternFill, font: Font, height: float) -> None:
    ws.merge_cells(cell_range)
    top_left = cell_range.split(":")[0]
    cell = ws[top_left]
    cell.value = text
    cell.fill = fill
    cell.font = font
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    row_num = int("".join(ch for ch in top_left if ch.isdigit()))
    ws.row_dimensions[row_num].height = height


def export_ledger_workbook_bytes(
    session: Session,
    filters: TransactionFilter | None = None,
    *,
    user_id: int | None = None,
) -> bytes:
    """Generate a 3-sheet dynamically formula-linked Excel workbook (Summary, Base_Statement, Peer_&_Counterparty)."""
    owner_id = resolve_user_id(
        session,
        user_id if user_id is not None else (filters.user_id if filters else None),
    )
    active_filters = replace(filters or TransactionFilter(), user_id=owner_id)

    # Fetch transactions in chronological order for Base_Statement running balance
    stmt, _ = build_transaction_query(active_filters, user_id=owner_id)
    txns_desc = list(session.scalars(stmt).all())
    txns = list(reversed(txns_desc))

    # Determine opening balance for exported scope
    if active_filters.account_id:
        acct = session.scalar(
            select(Account).where(
                Account.id == active_filters.account_id,
                Account.user_id == owner_id,
            )
        )
        acct_title = acct.name if acct else "Selected Account"
        acct_inst = acct.institution if acct and acct.institution else "Ledgerly"
        opening_paise = acct.opening_balance_paise if acct else 0
        if acct and acct.is_liability:
            opening_paise = -opening_paise
    else:
        acct_title = "All Active Accounts"
        acct_inst = "Consolidated Ledger"
        all_accts = list(
            session.scalars(
                select(Account).where(Account.user_id == owner_id, Account.is_active.is_(True))
            ).all()
        )
        opening_paise = sum(
            (-a.opening_balance_paise if a.is_liability else a.opening_balance_paise)
            for a in all_accts
        )

    # Adjust opening balance if start_date filter excludes earlier transactions
    if active_filters.start_date:
        prior_filter = TransactionFilter(
            end_date=active_filters.start_date,
            account_id=active_filters.account_id,
            user_id=owner_id,
        )
        prior_stmt, _ = build_transaction_query(prior_filter, user_id=owner_id)
        for ptxn in session.scalars(prior_stmt).all():
            if ptxn.transaction_date < active_filters.start_date:
                inf, out = _txn_inflow_outflow_paise(ptxn, active_filters.account_id)
                opening_paise += inf - out

    category_rows, bridge_rows, peer_rows = compute_classification_report(
        session, active_filters, user_id=owner_id
    )

    wb = openpyxl.Workbook()
    ws_summary = wb.active
    ws_summary.title = "Summary"
    ws_base = wb.create_sheet("Base_Statement")
    ws_peers = wb.create_sheet("Peer_&_Counterparty")

    for sheet in (ws_summary, ws_base, ws_peers):
        sheet.views.sheetView[0].showGridLines = True

    # =========================================================================
    # SHEET 2: Base_Statement
    # =========================================================================
    n_txns = len(txns)
    start_row = 6
    last_txn_row = start_row + max(n_txns, 1) - 1
    total_row = last_txn_row + 1

    period_desc = (
        f"{txns[0].transaction_date} to {txns[-1].transaction_date}"
        if txns
        else "No transactions in selected period"
    )
    _style_banner(
        ws_base,
        "A1:N1",
        f"{acct_title.upper()} — BASE STATEMENT & PERSONAL ACCOUNTING LEDGER ({acct_inst.upper()})",
        FILL_NAVY,
        FONT_TITLE,
        26,
    )
    _style_banner(
        ws_base,
        "A2:N2",
        f"Period: {period_desc} | Edit 'Category' or 'Sub-Category' to dynamically update the Summary Dashboard",
        FILL_SUBTITLE,
        FONT_SUBTITLE,
        20,
    )

    ws_base.merge_cells("A3:B3")
    ws_base["A3"] = "Opening Balance:"
    ws_base["A3"].font = FONT_BOLD
    ws_base["C3"] = _paise_to_float(opening_paise)
    ws_base["C3"].number_format = INR_FORMAT
    ws_base["C3"].fill = FILL_BLUE_CARD
    ws_base["C3"].font = FONT_BOLD

    ws_base["E3"] = "Total Inflow (Credit):"
    ws_base["E3"].font = FONT_BOLD
    ws_base["F3"] = f"=SUM(K{start_row}:K{last_txn_row})"
    ws_base["F3"].number_format = INR_FORMAT
    ws_base["F3"].fill = FILL_GREEN_CARD
    ws_base["F3"].font = FONT_GREEN

    ws_base["H3"] = "Total Outflow (Debit):"
    ws_base["H3"].font = FONT_BOLD
    ws_base["I3"] = f"=SUM(J{start_row}:J{last_txn_row})"
    ws_base["I3"].number_format = INR_FORMAT
    ws_base["I3"].fill = FILL_RED_CARD
    ws_base["I3"].font = FONT_RED

    ws_base["K3"] = "Computed Closing Bal:"
    ws_base["K3"].font = FONT_BOLD
    ws_base["L3"] = "=C3+F3-I3"
    ws_base["L3"].number_format = INR_FORMAT
    ws_base["L3"].fill = FILL_TOTAL
    ws_base["L3"].font = FONT_BOLD
    ws_base.row_dimensions[3].height = 22

    base_headers = [
        "Txn #",
        "Txn Date",
        "Month",
        "Value Date",
        "Payment Mode",
        "Counterparty / Merchant",
        "Narration / Description",
        "Ref / Cheque No.",
        "Flow Type",
        "Outflow / Debit (₹)",
        "Inflow / Credit (₹)",
        "Statement Balance (₹)",
        "Category",
        "Sub-Category",
    ]
    ws_base.row_dimensions[5].height = 24
    for col_idx, heading in enumerate(base_headers, start=1):
        c = ws_base.cell(row=5, column=col_idx, value=heading)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    running_paise = opening_paise
    month_order: list[str] = []
    seen_months: set[str] = set()
    mode_order: list[str] = []
    seen_modes: set[str] = set()

    if txns:
        for idx, txn in enumerate(txns, start=1):
            r = start_row + idx - 1
            txn_d = date.fromisoformat(txn.transaction_date)
            month_label = txn_d.strftime("%b-%Y")
            if month_label not in seen_months:
                seen_months.add(month_label)
                month_order.append(month_label)

            inflow_p, outflow_p = _txn_inflow_outflow_paise(txn, active_filters.account_id)
            running_paise += inflow_p - outflow_p
            mode_label = infer_detailed_payment_mode(txn.description, txn.payment_mode)
            if mode_label not in seen_modes:
                seen_modes.add(mode_label)
                mode_order.append(mode_label)

            counterparty = extract_counterparty(txn.description, txn.payment_mode)
            ref_no = extract_ref_from_notes(txn.notes)
            cat_name = _effective_category_name(txn)
            sub_cat = txn.sub_category_text or ""

            row_vals = [
                idx,
                txn_d,
                f'=TEXT(B{r},"mmm-yyyy")',
                txn_d,
                mode_label,
                counterparty,
                txn.description or "",
                ref_no,
                f'=IF(K{r}>0,"Inflow","Outflow")',
                _paise_to_float(outflow_p) if outflow_p > 0 else 0.0,
                _paise_to_float(inflow_p) if inflow_p > 0 else 0.0,
                _paise_to_float(running_paise),
                cat_name,
                sub_cat,
            ]
            row_fill = FILL_WHITE if idx % 2 == 1 else FILL_ZEBRA
            for col_idx, val in enumerate(row_vals, start=1):
                cell = ws_base.cell(row=r, column=col_idx, value=val)
                cell.fill = row_fill
                cell.font = FONT_REG
                cell.border = THIN_BORDER
                if col_idx == 1:
                    cell.number_format = COUNT_FORMAT
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_idx in (2, 4):
                    cell.number_format = DATE_FORMAT
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                elif col_idx in (10, 11, 12):
                    cell.number_format = INR_FORMAT
                    cell.alignment = Alignment(horizontal="right", vertical="center")
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")
    else:
        # Empty placeholder row so Excel formulas never break on 0 rows
        for col_idx in range(1, 15):
            cell = ws_base.cell(row=start_row, column=col_idx, value=0.0 if col_idx in (10, 11, 12) else "")
            cell.border = THIN_BORDER
            if col_idx in (10, 11, 12):
                cell.number_format = INR_FORMAT
        ws_base.cell(row=start_row, column=12, value=_paise_to_float(opening_paise))

    # Base_Statement total row
    ws_base.cell(row=total_row, column=1, value="TOTAL").font = FONT_BOLD
    ws_base.cell(row=total_row, column=2, value=f'=COUNTA(A{start_row}:A{last_txn_row})&" Txns"').font = FONT_BOLD
    ws_base.cell(row=total_row, column=10, value=f"=SUM(J{start_row}:J{last_txn_row})").number_format = INR_FORMAT
    ws_base.cell(row=total_row, column=11, value=f"=SUM(K{start_row}:K{last_txn_row})").number_format = INR_FORMAT
    ws_base.cell(row=total_row, column=12, value=f"=L{last_txn_row}").number_format = INR_FORMAT
    for col_idx in range(1, 15):
        c = ws_base.cell(row=total_row, column=col_idx)
        c.fill = FILL_TOTAL
        c.border = TOTAL_BORDER
        if col_idx in (10, 11, 12):
            c.font = FONT_BOLD

    ws_base.freeze_panes = "A6"
    ws_base.auto_filter.ref = f"A5:N{total_row}"

    base_widths = {
        1: 8, 2: 13, 3: 11, 4: 13, 5: 16, 6: 26, 7: 44, 8: 26, 9: 10, 10: 16, 11: 16, 12: 18, 13: 26, 14: 28
    }
    for col_idx, width in base_widths.items():
        ws_base.column_dimensions[get_column_letter(col_idx)].width = width

    # =========================================================================
    # SHEET 1: Summary
    # =========================================================================
    _style_banner(
        ws_summary,
        "B2:K2",
        f"PERSONAL ACCOUNTING & CASH FLOW SUMMARY — {acct_title.upper()}",
        FILL_NAVY,
        FONT_TITLE,
        28,
    )
    _style_banner(
        ws_summary,
        "B3:K3",
        f"Account Scope: {acct_title} ({acct_inst}) | Period: {period_desc} | Dynamically linked to Base_Statement",
        FILL_SUBTITLE,
        FONT_SUBTITLE,
        20,
    )

    kpi_defs = [
        ("B5:C5", "B6:C6", "OPENING BALANCE", "=Base_Statement!C3", FILL_BLUE_CARD),
        ("D5:E5", "D6:E6", "TOTAL INFLOW (CREDITS)", f"=SUM(Base_Statement!K{start_row}:K{last_txn_row})", FILL_GREEN_CARD),
        ("F5:G5", "F6:G6", "TOTAL OUTFLOW (DEBITS)", f"=SUM(Base_Statement!J{start_row}:J{last_txn_row})", FILL_RED_CARD),
        ("H5:I5", "H6:I6", "NET CASH FLOW (SURPLUS / DEFICIT)", "=D6-F6", FILL_AMBER_CARD),
        ("J5:K5", "J6:K6", "CLOSING BALANCE", "=B6+D6-F6", FILL_BLUE_CARD),
    ]
    ws_summary.row_dimensions[5].height = 20
    ws_summary.row_dimensions[6].height = 24
    for lbl_rng, val_rng, label_txt, formula_txt, card_fill in kpi_defs:
        ws_summary.merge_cells(lbl_rng)
        ws_summary.merge_cells(val_rng)
        lc = ws_summary[lbl_rng.split(":")[0]]
        vc = ws_summary[val_rng.split(":")[0]]
        lc.value = label_txt
        lc.font = FONT_KPI_LABEL
        lc.fill = card_fill
        lc.alignment = Alignment(horizontal="center", vertical="center")
        vc.value = formula_txt
        vc.font = FONT_KPI_VALUE
        vc.fill = card_fill
        vc.number_format = INR_FORMAT
        vc.alignment = Alignment(horizontal="center", vertical="center")

    # Row 8 Reconciliation strip
    ws_summary.merge_cells("B8:C8")
    ws_summary["B8"] = "Bank Statement Closing Balance Check:"
    ws_summary["B8"].font = FONT_BOLD
    ws_summary["D8"] = f"=Base_Statement!L{last_txn_row}"
    ws_summary["D8"].number_format = INR_FORMAT
    ws_summary["D8"].font = FONT_BOLD
    ws_summary["F8"] = "Reconciliation Variance:"
    ws_summary["F8"].font = FONT_BOLD
    ws_summary["G8"] = "=ROUND(J6-D8,2)"
    ws_summary["G8"].number_format = INR_FORMAT
    ws_summary["G8"].font = FONT_BOLD
    ws_summary.merge_cells("H8:I8")
    ws_summary["H8"] = '=IF(G8=0,"RECONCILED (0.00 DIFF)","CHECK VARIANCE")'
    ws_summary["H8"].font = FONT_GREEN
    ws_summary["H8"].fill = FILL_GREEN_CARD
    ws_summary["H8"].alignment = Alignment(horizontal="center", vertical="center")

    # Section 1: Category Classification
    sec1_banner_row = 10
    _style_banner(
        ws_summary,
        f"B{sec1_banner_row}:K{sec1_banner_row}",
        f"1. INFLOW & OUTFLOW CLASSIFICATION BY CATEGORY ({n_txns} TRANSACTIONS)",
        FILL_NAVY,
        FONT_SECTION,
        22,
    )
    sec1_headers = [
        "Category",
        "Flow Nature",
        "Txn Count",
        "Total Inflow (₹)",
        "% of Inflow",
        "Total Outflow (₹)",
        "% of Outflow",
        "Net Flow (In - Out) (₹)",
        "Avg Txn Size (₹)",
        "Accounting / Tax Note",
    ]
    sec1_hdr_row = sec1_banner_row + 1
    ws_summary.row_dimensions[sec1_hdr_row].height = 24
    for offset, title in enumerate(sec1_headers):
        c = ws_summary.cell(row=sec1_hdr_row, column=2 + offset, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    cat_start_row = sec1_hdr_row + 1
    display_cats = category_rows or []
    cat_end_row = cat_start_row + max(len(display_cats), 1) - 1
    cat_total_row = cat_end_row + 1

    cat_row_lookup: dict[str, int] = {}
    if display_cats:
        for idx, crow in enumerate(display_cats):
            r = cat_start_row + idx
            cat_row_lookup[crow.category_name] = r
            fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
            vals = [
                crow.category_name,
                crow.flow_nature,
                f"=COUNTIF(Base_Statement!$M${start_row}:$M${last_txn_row}, B{r})",
                f"=SUMIF(Base_Statement!$M${start_row}:$M${last_txn_row}, B{r}, Base_Statement!$K${start_row}:$K${last_txn_row})",
                f"=IF($E${cat_total_row}>0, E{r}/$E${cat_total_row}, 0)",
                f"=SUMIF(Base_Statement!$M${start_row}:$M${last_txn_row}, B{r}, Base_Statement!$J${start_row}:$J${last_txn_row})",
                f"=IF($G${cat_total_row}>0, G{r}/$G${cat_total_row}, 0)",
                f"=E{r}-G{r}",
                f"=IF(D{r}>0, (E{r}+G{r})/D{r}, 0)",
                crow.accounting_note,
            ]
            for offset, val in enumerate(vals):
                cell = ws_summary.cell(row=r, column=2 + offset, value=val)
                cell.fill = fill
                cell.font = FONT_BOLD if offset == 0 else FONT_REG
                cell.border = THIN_BORDER
                if offset == 2:
                    cell.number_format = COUNT_FORMAT
                elif offset in (3, 5, 7, 8):
                    cell.number_format = INR_FORMAT
                elif offset in (4, 6):
                    cell.number_format = PCT_FORMAT
    else:
        ws_summary.cell(row=cat_start_row, column=2, value="No transactions")

    # Section 1 Totals
    tot_vals = [
        "TOTAL ALL CATEGORIES",
        "All Flows",
        f"=SUM(D{cat_start_row}:D{cat_end_row})",
        f"=SUM(E{cat_start_row}:E{cat_end_row})",
        f"=SUM(F{cat_start_row}:F{cat_end_row})",
        f"=SUM(G{cat_start_row}:G{cat_end_row})",
        f"=SUM(H{cat_start_row}:H{cat_end_row})",
        f"=SUM(I{cat_start_row}:I{cat_end_row})",
        f"=IF(D{cat_total_row}>0,(E{cat_total_row}+G{cat_total_row})/D{cat_total_row},0)",
        "100% of statement Debits & Credits classified",
    ]
    for offset, val in enumerate(tot_vals):
        cell = ws_summary.cell(row=cat_total_row, column=2 + offset, value=val)
        cell.fill = FILL_TOTAL
        cell.font = FONT_BOLD
        cell.border = TOTAL_BORDER
        if offset == 2:
            cell.number_format = COUNT_FORMAT
        elif offset in (3, 5, 7, 8):
            cell.number_format = INR_FORMAT
        elif offset in (4, 6):
            cell.number_format = PCT_FORMAT

    # Section 2: Personal Accounting Bridge
    sec2_banner_row = cat_total_row + 2
    _style_banner(
        ws_summary,
        f"B{sec2_banner_row}:K{sec2_banner_row}",
        "2. PERSONAL ACCOUNTING BRIDGE — TRUE LIVING EXPENSES VS. CONTRA, FAMILY & CAPITAL FLOWS",
        FILL_NAVY,
        FONT_SECTION,
        22,
    )
    sec2_hdr_row = sec2_banner_row + 1
    ws_summary.cell(row=sec2_hdr_row, column=2, value="Flow Group")
    ws_summary.merge_cells(f"C{sec2_hdr_row}:E{sec2_hdr_row}")
    ws_summary.cell(row=sec2_hdr_row, column=3, value="Included Categories")
    ws_summary.cell(row=sec2_hdr_row, column=6, value="Inflow (₹)")
    ws_summary.cell(row=sec2_hdr_row, column=7, value="Outflow (₹)")
    ws_summary.cell(row=sec2_hdr_row, column=8, value="Net Impact (₹)")
    ws_summary.merge_cells(f"I{sec2_hdr_row}:K{sec2_hdr_row}")
    ws_summary.cell(row=sec2_hdr_row, column=9, value="Share of Total Outflow")
    for col_idx in range(2, 12):
        c = ws_summary.cell(row=sec2_hdr_row, column=col_idx)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.border = THIN_BORDER

    bridge_start = sec2_hdr_row + 1
    bridge_total_row = bridge_start + len(bridge_rows)
    group_key_map = {
        "A": "CORE_LIVING",
        "B": "PURE_INCOME",
        "C": "PEER_SPLIT",
        "D": "FAMILY",
        "E": "SELF_CONTRA",
        "F": "INVESTMENT",
    }

    for idx, brow in enumerate(bridge_rows):
        r = bridge_start + idx
        fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
        gkey = group_key_map[brow.code]
        matching_cat_rows = [
            cat_row_lookup[cr.category_name]
            for cr in display_cats
            if cr.bridge_group == gkey and cr.category_name in cat_row_lookup
        ]
        inflow_formula = (
            "=" + "+".join(f"E{cr}" for cr in matching_cat_rows) if matching_cat_rows else 0.0
        )
        outflow_formula = (
            "=" + "+".join(f"G{cr}" for cr in matching_cat_rows) if matching_cat_rows else 0.0
        )

        ws_summary.cell(row=r, column=2, value=f"{brow.code}. {brow.group_name}").font = FONT_BOLD
        ws_summary.merge_cells(f"C{r}:E{r}")
        ws_summary.cell(row=r, column=3, value=brow.included_categories).font = FONT_REG
        c_inf = ws_summary.cell(row=r, column=6, value=inflow_formula)
        c_inf.number_format = INR_FORMAT
        c_out = ws_summary.cell(row=r, column=7, value=outflow_formula)
        c_out.number_format = INR_FORMAT
        c_net = ws_summary.cell(row=r, column=8, value=f"=F{r}-G{r}")
        c_net.number_format = INR_FORMAT
        ws_summary.merge_cells(f"I{r}:K{r}")
        c_sh = ws_summary.cell(row=r, column=9, value=f"=IF($G${bridge_total_row}>0, G{r}/$G${bridge_total_row}, 0)")
        c_sh.number_format = PCT_FORMAT

        for col_idx in range(2, 12):
            c = ws_summary.cell(row=r, column=col_idx)
            c.fill = fill
            c.border = THIN_BORDER

    ws_summary.cell(row=bridge_total_row, column=2, value="TOTAL RECONCILED CASH FLOW")
    ws_summary.merge_cells(f"C{bridge_total_row}:E{bridge_total_row}")
    ws_summary.cell(row=bridge_total_row, column=3, value="Matches Base_Statement Totals Exactly")
    ws_summary.cell(row=bridge_total_row, column=6, value=f"=SUM(F{bridge_start}:F{bridge_total_row - 1})").number_format = INR_FORMAT
    ws_summary.cell(row=bridge_total_row, column=7, value=f"=SUM(G{bridge_start}:G{bridge_total_row - 1})").number_format = INR_FORMAT
    ws_summary.cell(row=bridge_total_row, column=8, value=f"=SUM(H{bridge_start}:H{bridge_total_row - 1})").number_format = INR_FORMAT
    ws_summary.merge_cells(f"I{bridge_total_row}:K{bridge_total_row}")
    ws_summary.cell(row=bridge_total_row, column=9, value=f"=SUM(I{bridge_start}:I{bridge_total_row - 1})").number_format = PCT_FORMAT
    for col_idx in range(2, 12):
        c = ws_summary.cell(row=bridge_total_row, column=col_idx)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER

    # Section 3: Monthly Cash Flow Trend
    sec3_banner_row = bridge_total_row + 2
    _style_banner(
        ws_summary,
        f"B{sec3_banner_row}:K{sec3_banner_row}",
        "3. MONTHLY CASH FLOW TREND",
        FILL_NAVY,
        FONT_SECTION,
        22,
    )
    sec3_hdr_row = sec3_banner_row + 1
    sec3_headers = [
        "Month",
        "Txn Count",
        "Monthly Inflow (₹)",
        "Monthly Outflow (₹)",
        "Net Monthly Flow (₹)",
        "Core Living Expense (₹)",
        "Peer & Family Net (₹)",
        "Self & Investment Net (₹)",
        "Cumulative Net Flow (₹)",
        "Month-End Running Bal (₹)",
    ]
    for offset, title in enumerate(sec3_headers):
        c = ws_summary.cell(row=sec3_hdr_row, column=2 + offset, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    m_start = sec3_hdr_row + 1
    months_list = month_order or [date.today().strftime("%b-%Y")]
    m_end = m_start + len(months_list) - 1
    m_total_row = m_end + 1

    core_cats = [c for c, meta in CATEGORY_META.items() if meta[2] == "CORE_LIVING"]
    for idx, m_label in enumerate(months_list):
        r = m_start + idx
        fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
        core_sum_terms = "+".join(
            f'SUMIFS(Base_Statement!$J${start_row}:$J${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "{cn}")'
            for cn in core_cats
        )
        peer_fam_in = (
            f'SUMIFS(Base_Statement!$K${start_row}:$K${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Friends & Peer Settlements")'
            f'+SUMIFS(Base_Statement!$K${start_row}:$K${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Family & Home Remittances")'
        )
        peer_fam_out = (
            f'SUMIFS(Base_Statement!$J${start_row}:$J${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Friends & Peer Settlements")'
            f'+SUMIFS(Base_Statement!$J${start_row}:$J${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Family & Home Remittances")'
        )
        self_inv_in = (
            f'SUMIFS(Base_Statement!$K${start_row}:$K${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Self Transfers & Cash")'
            f'+SUMIFS(Base_Statement!$K${start_row}:$K${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Investments, IPO & Dividends")'
        )
        self_inv_out = (
            f'SUMIFS(Base_Statement!$J${start_row}:$J${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Self Transfers & Cash")'
            f'+SUMIFS(Base_Statement!$J${start_row}:$J${last_txn_row}, Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$M${start_row}:$M${last_txn_row}, "Investments, IPO & Dividends")'
        )
        vals = [
            m_label,
            f"=COUNTIF(Base_Statement!$C${start_row}:$C${last_txn_row}, B{r})",
            f"=SUMIF(Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$K${start_row}:$K${last_txn_row})",
            f"=SUMIF(Base_Statement!$C${start_row}:$C${last_txn_row}, B{r}, Base_Statement!$J${start_row}:$J${last_txn_row})",
            f"=D{r}-E{r}",
            f"={core_sum_terms}",
            f"=({peer_fam_in})-({peer_fam_out})",
            f"=({self_inv_in})-({self_inv_out})",
            f"=SUM($F${m_start}:F{r})",
            f"=$B$6+J{r}",
        ]
        for offset, val in enumerate(vals):
            cell = ws_summary.cell(row=r, column=2 + offset, value=val)
            cell.fill = fill
            cell.font = FONT_BOLD if offset == 0 else FONT_REG
            cell.border = THIN_BORDER
            cell.number_format = COUNT_FORMAT if offset == 1 else (INR_FORMAT if offset >= 2 else "@")

    m_tot_vals = [
        "TOTAL / CLOSING",
        f"=SUM(C{m_start}:C{m_end})",
        f"=SUM(D{m_start}:D{m_end})",
        f"=SUM(E{m_start}:E{m_end})",
        f"=SUM(F{m_start}:F{m_end})",
        f"=SUM(G{m_start}:G{m_end})",
        f"=SUM(H{m_start}:H{m_end})",
        f"=SUM(I{m_start}:I{m_end})",
        f"=J{m_end}",
        f"=K{m_end}",
    ]
    for offset, val in enumerate(m_tot_vals):
        c = ws_summary.cell(row=m_total_row, column=2 + offset, value=val)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER
        if offset == 1:
            c.number_format = COUNT_FORMAT
        elif offset >= 2:
            c.number_format = INR_FORMAT

    # Section 4: Payment Channel / Mode Summary + Chart 1
    sec4_banner_row = m_total_row + 2
    _style_banner(
        ws_summary,
        f"B{sec4_banner_row}:G{sec4_banner_row}",
        "4. PAYMENT CHANNEL / MODE SUMMARY",
        FILL_NAVY,
        FONT_SECTION,
        22,
    )
    sec4_hdr_row = sec4_banner_row + 1
    sec4_headers = [
        "Payment Mode",
        "Txn Count",
        "Total Inflow (₹)",
        "Total Outflow (₹)",
        "Net Flow (₹)",
        "% of Outflow",
    ]
    for offset, title in enumerate(sec4_headers):
        c = ws_summary.cell(row=sec4_hdr_row, column=2 + offset, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    pm_start = sec4_hdr_row + 1
    modes_list = mode_order or ["Other"]
    pm_end = pm_start + len(modes_list) - 1
    pm_total_row = pm_end + 1

    for idx, pm_label in enumerate(modes_list):
        r = pm_start + idx
        fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
        vals = [
            pm_label,
            f"=COUNTIF(Base_Statement!$E${start_row}:$E${last_txn_row}, B{r})",
            f"=SUMIF(Base_Statement!$E${start_row}:$E${last_txn_row}, B{r}, Base_Statement!$K${start_row}:$K${last_txn_row})",
            f"=SUMIF(Base_Statement!$E${start_row}:$E${last_txn_row}, B{r}, Base_Statement!$J${start_row}:$J${last_txn_row})",
            f"=D{r}-E{r}",
            f"=IF($E${pm_total_row}>0, E{r}/$E${pm_total_row}, 0)",
        ]
        for offset, val in enumerate(vals):
            cell = ws_summary.cell(row=r, column=2 + offset, value=val)
            cell.fill = fill
            cell.font = FONT_BOLD if offset == 0 else FONT_REG
            cell.border = THIN_BORDER
            if offset == 1:
                cell.number_format = COUNT_FORMAT
            elif offset in (2, 3, 4):
                cell.number_format = INR_FORMAT
            elif offset == 5:
                cell.number_format = PCT_FORMAT

    pm_tot_vals = [
        "TOTAL ALL MODES",
        f"=SUM(C{pm_start}:C{pm_end})",
        f"=SUM(D{pm_start}:D{pm_end})",
        f"=SUM(E{pm_start}:E{pm_end})",
        f"=SUM(F{pm_start}:F{pm_end})",
        f"=SUM(G{pm_start}:G{pm_end})",
    ]
    for offset, val in enumerate(pm_tot_vals):
        c = ws_summary.cell(row=pm_total_row, column=2 + offset, value=val)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER
        if offset == 1:
            c.number_format = COUNT_FORMAT
        elif offset in (2, 3, 4):
            c.number_format = INR_FORMAT
        elif offset == 5:
            c.number_format = PCT_FORMAT

    # Native OpenPyXL Charts on Summary sheet
    # Chart 1: Monthly Inflow vs Outflow
    chart1 = BarChart()
    chart1.type = "col"
    chart1.grouping = "clustered"
    chart1.title = "Monthly Inflow vs. Outflow (₹)"
    chart1.y_axis.number_format = INR_FORMAT
    chart1.width = 14
    chart1.height = 8.5
    c1_data = Reference(ws_summary, min_col=4, max_col=5, min_row=sec3_hdr_row, max_row=m_end)
    c1_cats = Reference(ws_summary, min_col=2, min_row=m_start, max_row=m_end)
    chart1.add_data(c1_data, titles_from_data=True)
    chart1.set_categories(c1_cats)
    if len(chart1.series) >= 2:
        chart1.series[0].graphicalProperties.solidFill = "168B68"
        chart1.series[1].graphicalProperties.solidFill = "D9534F"
    ws_summary.add_chart(chart1, f"H{sec4_banner_row}")

    charts_bottom_row = max(pm_total_row + 2, sec4_banner_row + 16)

    # Chart 2: Outflow Breakdown by Category
    if display_cats:
        chart2 = BarChart()
        chart2.type = "bar"
        chart2.title = "Outflow Breakdown by Category (₹)"
        chart2.x_axis.number_format = INR_FORMAT
        chart2.legend = None
        chart2.width = 16
        chart2.height = 10
        c2_data = Reference(ws_summary, min_col=7, min_row=sec1_hdr_row, max_row=cat_end_row)
        c2_cats = Reference(ws_summary, min_col=2, min_row=cat_start_row, max_row=cat_end_row)
        chart2.add_data(c2_data, titles_from_data=True)
        chart2.set_categories(c2_cats)
        if chart2.series:
            chart2.series[0].graphicalProperties.solidFill = "1B365D"
        ws_summary.add_chart(chart2, f"B{charts_bottom_row}")

    # Chart 3: Month-End Closing Balance Trend
    chart3 = LineChart()
    chart3.title = "Month-End Closing Balance Trend (₹)"
    chart3.y_axis.number_format = INR_FORMAT
    chart3.legend = None
    chart3.width = 14
    chart3.height = 10
    c3_data = Reference(ws_summary, min_col=11, min_row=sec3_hdr_row, max_row=m_end)
    c3_cats = Reference(ws_summary, min_col=2, min_row=m_start, max_row=m_end)
    chart3.add_data(c3_data, titles_from_data=True)
    chart3.set_categories(c3_cats)
    if chart3.series:
        chart3.series[0].graphicalProperties.line.solidFill = "20A4A6"
        chart3.series[0].graphicalProperties.line.width = 28000
    ws_summary.add_chart(chart3, f"H{charts_bottom_row}")

    summary_widths = {
        1: 3, 2: 30, 3: 18, 4: 16, 5: 18, 6: 16, 7: 18, 8: 18, 9: 18, 10: 18, 11: 42
    }
    for col_idx, width in summary_widths.items():
        ws_summary.column_dimensions[get_column_letter(col_idx)].width = width

    # =========================================================================
    # SHEET 3: Peer_&_Counterparty
    # =========================================================================
    _style_banner(
        ws_peers,
        "B2:I2",
        "PEER, FRIEND & FAMILY NET SETTLEMENT LEDGER (RECEIVABLES & PAYABLES)",
        FILL_NAVY,
        FONT_TITLE,
        26,
    )
    _style_banner(
        ws_peers,
        "B3:I3",
        "Consolidates split-expense settlements, family transfers, and recurring counterparties using SUMIF on Base_Statement",
        FILL_SUBTITLE,
        FONT_SUBTITLE,
        20,
    )
    peer_headers = [
        "Person / Entity",
        "Relationship / Group",
        "Matched Counterparty",
        "Total Received (Inflow) (₹)",
        "Total Sent (Outflow) (₹)",
        "Net Position (Received - Sent) (₹)",
        "Settlement Status",
        "Notes",
    ]
    ws_peers.row_dimensions[5].height = 24
    for offset, title in enumerate(peer_headers):
        c = ws_peers.cell(row=5, column=2 + offset, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    p_start = 6
    p_end = p_start + max(len(peer_rows), 1) - 1
    p_tot_row = p_end + 1

    if peer_rows:
        for idx, prow in enumerate(peer_rows):
            r = p_start + idx
            fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
            exact_key = prow.matched_keyword.strip("*")
            vals = [
                prow.person_entity,
                prow.relationship_group,
                exact_key,
                f"=SUMIF(Base_Statement!$F${start_row}:$F${last_txn_row}, D{r}, Base_Statement!$K${start_row}:$K${last_txn_row})",
                f"=SUMIF(Base_Statement!$F${start_row}:$F${last_txn_row}, D{r}, Base_Statement!$J${start_row}:$J${last_txn_row})",
                f"=E{r}-F{r}",
                f'=IF(ROUND(G{r},2)=0,"Settled",IF(G{r}>0,"Net Received","Net Paid / Receivable"))',
                prow.notes,
            ]
            for offset, val in enumerate(vals):
                c = ws_peers.cell(row=r, column=2 + offset, value=val)
                c.fill = fill
                c.font = FONT_BOLD if offset == 0 else FONT_REG
                c.border = THIN_BORDER
                if offset in (3, 4, 5):
                    c.number_format = INR_FORMAT
    else:
        ws_peers.cell(row=p_start, column=2, value="No peer/family counterparty transactions in scope.")

    ws_peers.cell(row=p_tot_row, column=2, value="TOTAL TRACKED COUNTERPARTIES")
    ws_peers.cell(row=p_tot_row, column=5, value=f"=SUM(E{p_start}:E{p_end})").number_format = INR_FORMAT
    ws_peers.cell(row=p_tot_row, column=6, value=f"=SUM(F{p_start}:F{p_end})").number_format = INR_FORMAT
    ws_peers.cell(row=p_tot_row, column=7, value=f"=SUM(G{p_start}:G{p_end})").number_format = INR_FORMAT
    for col_idx in range(2, 10):
        c = ws_peers.cell(row=p_tot_row, column=col_idx)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER

    peer_widths = {1: 3, 2: 28, 3: 22, 4: 26, 5: 20, 6: 20, 7: 22, 8: 22, 9: 32}
    for col_idx, width in peer_widths.items():
        ws_peers.column_dimensions[get_column_letter(col_idx)].width = width

    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()
