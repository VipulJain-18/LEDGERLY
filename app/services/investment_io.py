"""Excel & CSV import/export for investment holdings (Groww-compatible)."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import openpyxl
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ASSET_CLASS_LABELS,
    ASSET_CLASSES,
    INVESTMENT_ACCOUNT_TYPES,
    Account,
    InvestmentAsset,
)
from app.services.ledger import (
    ValidationError,
    create_account,
    create_investment_asset,
    record_valuation_snapshot,
    resolve_user_id,
    update_investment_asset,
    validate_iso_date,
)
from app.services.money import parse_decimal_units, rupees_to_paise

INR_FORMAT = '\\₹#,##0.00;"-₹"#,##0.00;"-"'
PCT_FORMAT = "0.0%"
QTY_FORMAT = "#,##0.####"

FILL_NAVY = PatternFill("solid", fgColor="FF1B365D")
FILL_SUBTITLE = PatternFill("solid", fgColor="FF2C5282")
FILL_WHITE = PatternFill("solid", fgColor="FFFFFFFF")
FILL_ZEBRA = PatternFill("solid", fgColor="FFF8FAFC")
FILL_TOTAL = PatternFill("solid", fgColor="FFEDF2F7")
FILL_CARD = PatternFill("solid", fgColor="FFE8F0FE")

FONT_TITLE = Font(name="Calibri", size=13, bold=True, color="FFFFFFFF")
FONT_SUBTITLE = Font(name="Calibri", size=10, italic=True, color="FFFFFFFF")
FONT_HEADER = Font(name="Calibri", size=10, bold=True, color="FFFFFFFF")
FONT_BOLD = Font(name="Calibri", size=10, bold=True, color="FF1E293B")
FONT_REG = Font(name="Calibri", size=10, bold=False, color="FF1E293B")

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

INV_HEADER_ALIASES = {
    "stock_name": "name",
    "scheme_name": "name",
    "fund_name": "name",
    "asset_name": "name",
    "stock_asset_name": "name",
    "security_name": "name",
    "name": "name",
    "isin": "symbol",
    "symbol": "symbol",
    "isin_identifier": "symbol",
    "symbol_or_identifier": "symbol",
    "folio": "symbol",
    "folio_no": "symbol",
    "quantity": "units",
    "qty": "units",
    "units": "units",
    "average_buy_price": "avg_price",
    "avg_buy_price": "avg_price",
    "average_cost": "avg_price",
    "avg_cost": "avg_price",
    "average_cost_per_unit": "avg_price",
    "avg_nav": "avg_price",
    "buy_price": "avg_price",
    "buy_value": "buy_value",
    "invested_value": "buy_value",
    "invested_amount": "buy_value",
    "cost_value": "buy_value",
    "closing_price": "closing_price",
    "ltp": "closing_price",
    "current_nav": "closing_price",
    "closing_value": "current_value",
    "current_value": "current_value",
    "market_value": "current_value",
    "present_value": "current_value",
    "asset_class": "asset_class",
    "category": "asset_class",
    "valuation_date": "valuation_date",
    "as_on_date": "valuation_date",
    "maturity_date": "maturity_date",
    "notes": "notes",
}


@dataclass
class InvestmentPreviewRow:
    """Normalized holding row for import review."""

    row_number: int
    status: str  # NEW | UPDATE | ERROR
    error: str | None
    existing_asset_id: int | None
    name: str
    symbol_or_identifier: str
    asset_class: str
    units: str
    average_cost_paise: int
    buy_value_paise: int
    current_value_paise: int
    unrealized_pnl_paise: int
    valuation_date: str


@dataclass
class InvestmentImportPreview:
    """Complete parsed Groww/Excel investment statement preview."""

    token: str
    filename: str
    file_format: str
    statement_date: str
    client_code: str
    holder_name: str
    default_account_id: int | None
    pending_account_name: str
    pending_account_type: str
    rows: list[InvestmentPreviewRow]
    new_count: int
    update_count: int
    error_count: int
    user_id: int | None = None


def _norm_inv_header(raw: object) -> str:
    text = str(raw or "").strip().lower()
    text = re.sub(r"\(\s*(?:₹|rs\.?|inr)\s*\)", "", text)
    text = text.replace("₹", "")
    text = re.sub(r"[/.\-]+", " ", text)
    text = re.sub(r"\s+", "_", text.strip())
    return text.strip("_")


def _extract_statement_metadata(matrix: list[list[object]]) -> tuple[str, str, str]:
    """Extract holder name, client code, and 'as on DD-MM-YYYY' date from Groww headers."""
    holder_name = ""
    client_code = ""
    statement_date = date.today().isoformat()

    for row in matrix[:15]:
        cells = [str(c or "").strip() for c in row if c is not None and str(c).strip() != ""]
        if not cells:
            continue
        joined = " ".join(cells)
        if cells[0].lower() == "name" and len(cells) >= 2:
            holder_name = cells[1]
        elif "unique client code" in cells[0].lower() and len(cells) >= 2:
            client_code = cells[1]
        date_match = re.search(r"as\s+on\s+(\d{2}[-/]\d{2}[-/]\d{4}|\d{4}-\d{2}-\d{2})", joined, re.I)
        if date_match:
            raw_d = date_match.group(1).replace("/", "-")
            for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
                try:
                    statement_date = datetime.strptime(raw_d, fmt).date().isoformat()
                    break
                except ValueError:
                    continue

    return holder_name, client_code, statement_date


def _find_inv_header_row(matrix: list[list[object]]) -> int:
    for idx, row in enumerate(matrix[:60]):
        cols = {
            INV_HEADER_ALIASES.get(_norm_inv_header(c))
            for c in row
            if c is not None and str(c).strip() != ""
        }
        cols.discard(None)
        if "name" in cols and ("units" in cols or "current_value" in cols):
            return idx
    raise ValueError(
        "Could not find a holdings table header (expected 'Stock Name' / 'Asset Name' and 'Quantity' / 'Closing value')."
    )


def _read_inv_matrix(file_bytes: bytes, file_format: str) -> list[list[object]]:
    if file_format == "CSV":
        text = file_bytes.decode("utf-8-sig")
        return [list(r) for r in csv.reader(io.StringIO(text))]
    if file_format == "XLSX":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError(
                "Could not read Excel workbook. Please ensure it is saved as a valid .xlsx or .csv file."
            ) from exc
        try:
            ws = wb.active
            return [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    raise ValueError("Only .xlsx and .csv files are supported.")


def _parse_money_cell(raw: object) -> int:
    if raw is None or str(raw).strip() in {"", "-", "--"}:
        return 0
    return rupees_to_paise(str(raw), allow_zero=True)


def build_investment_import_preview(
    session: Session,
    *,
    filename: str,
    file_bytes: bytes,
    default_asset_class: str = "EQUITY",
    default_account_id: int | None = None,
    new_account_name: str | None = None,
    new_account_type: str = "EQUITY",
    valuation_date_override: str | None = None,
    user_id: int | None = None,
) -> InvestmentImportPreview:
    """Parse Groww or generic holdings Excel/CSV into an import review preview."""
    owner_id = resolve_user_id(session, user_id)
    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        file_format = "XLSX"
    elif lower.endswith(".csv"):
        file_format = "CSV"
    else:
        raise ValueError("Only .xlsx and .csv files are supported.")

    if default_asset_class not in ASSET_CLASSES:
        default_asset_class = "EQUITY"

    matrix = _read_inv_matrix(file_bytes, file_format)
    if not matrix:
        raise ValueError("Uploaded file is empty.")

    holder_name, client_code, detected_date = _extract_statement_metadata(matrix)
    effective_date = (
        validate_iso_date(valuation_date_override, "Valuation date")
        if (valuation_date_override or "").strip()
        else detected_date
    )

    header_idx = _find_inv_header_row(matrix)
    header_cells = matrix[header_idx]
    col_map: list[tuple[int, str]] = []
    seen_cols: set[str] = set()
    for c_idx, raw_hdr in enumerate(header_cells):
        canon = INV_HEADER_ALIASES.get(_norm_inv_header(raw_hdr))
        if canon and canon not in seen_cols:
            col_map.append((c_idx, canon))
            seen_cols.add(canon)

    # If file uses 'Scheme Name' / 'Folio', default asset class to MUTUAL_FUND unless explicit
    hdr_joined = " ".join(str(h or "").lower() for h in header_cells)
    if "scheme" in hdr_joined or "folio" in hdr_joined:
        if default_asset_class == "EQUITY":
            default_asset_class = "MUTUAL_FUND"

    existing_assets = list(
        session.scalars(
            select(InvestmentAsset).where(InvestmentAsset.user_id == owner_id)
        ).all()
    )
    by_symbol = {
        a.symbol_or_identifier.strip().upper(): a
        for a in existing_assets
        if a.symbol_or_identifier
    }
    by_name = {a.name.strip().lower(): a for a in existing_assets}

    if default_account_id is not None:
        owned_acct = session.scalar(
            select(Account).where(Account.id == default_account_id, Account.user_id == owner_id)
        )
        if owned_acct is None:
            default_account_id = None

    pending_account_name = ""
    if default_account_id is None and (new_account_name or "").strip():
        clean_acct = new_account_name.strip()  # type: ignore[union-attr]
        existing_acct = session.scalar(
            select(Account).where(
                Account.user_id == owner_id,
                Account.name.ilike(clean_acct),
            )
        )
        if existing_acct is not None:
            default_account_id = existing_acct.id
        else:
            pending_account_name = clean_acct

    if new_account_type not in INVESTMENT_ACCOUNT_TYPES:
        new_account_type = "EQUITY"

    preview_rows: list[InvestmentPreviewRow] = []
    for row_num, raw_vals in enumerate(matrix[header_idx + 1 :], start=header_idx + 2):
        if not any(v is not None and str(v).strip() != "" for v in raw_vals):
            continue
        row = {
            canon: (raw_vals[c_idx] if c_idx < len(raw_vals) else None)
            for c_idx, canon in col_map
        }
        name_raw = str(row.get("name") or "").strip()
        if not name_raw or name_raw.lower() in {"total", "grand total"}:
            continue

        try:
            symbol_raw = str(row.get("symbol") or "").strip()
            units_str = parse_decimal_units(
                str(row.get("units") if row.get("units") is not None else "0"),
                allow_zero=True,
            )
            units_dec = Decimal(units_str)

            avg_price_paise = _parse_money_cell(row.get("avg_price"))
            buy_value_paise = _parse_money_cell(row.get("buy_value"))
            closing_price_paise = _parse_money_cell(row.get("closing_price"))
            current_value_paise = _parse_money_cell(row.get("current_value"))

            if current_value_paise == 0 and closing_price_paise > 0 and units_dec > 0:
                current_value_paise = int(
                    (Decimal(closing_price_paise) * units_dec).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
            if avg_price_paise == 0 and buy_value_paise > 0 and units_dec > 0:
                avg_price_paise = int(
                    (Decimal(buy_value_paise) / units_dec).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )
            if buy_value_paise == 0 and avg_price_paise > 0 and units_dec > 0:
                buy_value_paise = int(
                    (Decimal(avg_price_paise) * units_dec).quantize(
                        Decimal("1"), rounding=ROUND_HALF_UP
                    )
                )

            raw_ac = str(row.get("asset_class") or "").strip().upper().replace(" ", "_")
            asset_class = raw_ac if raw_ac in ASSET_CLASSES else default_asset_class

            row_val_date = effective_date
            if row.get("valuation_date") not in (None, ""):
                raw_vd = str(row["valuation_date"]).strip()
                try:
                    row_val_date = validate_iso_date(raw_vd, "Valuation date")
                except ValueError:
                    row_val_date = effective_date

            matched = None
            if symbol_raw:
                matched = by_symbol.get(symbol_raw.upper())
            if matched is None:
                matched = by_name.get(name_raw.lower())

            status = "UPDATE" if matched is not None else "NEW"
            preview_rows.append(
                InvestmentPreviewRow(
                    row_number=row_num,
                    status=status,
                    error=None,
                    existing_asset_id=matched.id if matched else None,
                    name=name_raw,
                    symbol_or_identifier=symbol_raw,
                    asset_class=asset_class,
                    units=units_str,
                    average_cost_paise=avg_price_paise,
                    buy_value_paise=buy_value_paise,
                    current_value_paise=current_value_paise,
                    unrealized_pnl_paise=current_value_paise - buy_value_paise,
                    valuation_date=row_val_date,
                )
            )
        except Exception as exc:
            preview_rows.append(
                InvestmentPreviewRow(
                    row_number=row_num,
                    status="ERROR",
                    error=str(exc),
                    existing_asset_id=None,
                    name=name_raw,
                    symbol_or_identifier=str(row.get("symbol") or ""),
                    asset_class=default_asset_class,
                    units="0",
                    average_cost_paise=0,
                    buy_value_paise=0,
                    current_value_paise=0,
                    unrealized_pnl_paise=0,
                    valuation_date=effective_date,
                )
            )

    if not preview_rows:
        raise ValueError("No holding rows found in the uploaded statement.")

    return InvestmentImportPreview(
        token=uuid.uuid4().hex,
        filename=filename,
        file_format=file_format,
        statement_date=effective_date,
        client_code=client_code,
        holder_name=holder_name,
        default_account_id=default_account_id,
        pending_account_name=pending_account_name,
        pending_account_type=new_account_type,
        rows=preview_rows,
        new_count=sum(1 for r in preview_rows if r.status == "NEW"),
        update_count=sum(1 for r in preview_rows if r.status == "UPDATE"),
        error_count=sum(1 for r in preview_rows if r.status == "ERROR"),
        user_id=owner_id,
    )


def save_investment_preview(preview: InvestmentImportPreview, preview_dir: Path) -> Path:
    preview_dir.mkdir(parents=True, exist_ok=True)
    target = preview_dir / f"inv_{preview.token}.json"
    payload = asdict(preview)
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def load_investment_preview(token: str, preview_dir: Path) -> InvestmentImportPreview | None:
    safe = "".join(ch for ch in token if ch.isalnum())
    if not safe:
        return None
    target = preview_dir / f"inv_{safe}.json"
    if not target.exists():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    rows = [InvestmentPreviewRow(**r) for r in data.pop("rows")]
    return InvestmentImportPreview(rows=rows, **data)


def commit_investment_preview(
    session: Session,
    preview: InvestmentImportPreview,
    selected_row_numbers: set[int],
    *,
    user_id: int | None = None,
) -> tuple[int, int]:
    """Create/update investment holdings and valuation snapshots atomically."""
    owner_id = resolve_user_id(session, user_id if user_id is not None else preview.user_id)
    if preview.user_id is not None and preview.user_id != owner_id:
        raise ValidationError("Investment import preview does not belong to the active user.")

    account_id = preview.default_account_id
    if account_id is None and preview.pending_account_name:
        existing_acct = session.scalar(
            select(Account).where(
                Account.user_id == owner_id,
                Account.name.ilike(preview.pending_account_name),
            )
        )
        if existing_acct is not None:
            account_id = existing_acct.id
        else:
            created_acct = create_account(
                session,
                name=preview.pending_account_name,
                account_type=preview.pending_account_type or "EQUITY",
                opening_balance_paise=0,
                opening_balance_date=preview.statement_date,
                institution="Groww" if "groww" in preview.pending_account_name.lower() else None,
                user_id=owner_id,
            )
            account_id = created_acct.id

    created_count = 0
    updated_count = 0
    note_tag = f"Imported from {preview.filename}"
    if preview.client_code:
        note_tag += f" (UCC: {preview.client_code})"

    for row in preview.rows:
        if row.status == "ERROR" or row.row_number not in selected_row_numbers:
            continue

        if row.existing_asset_id is not None:
            asset = session.scalar(
                select(InvestmentAsset).where(
                    InvestmentAsset.id == row.existing_asset_id,
                    InvestmentAsset.user_id == owner_id,
                )
            )
            if asset is not None:
                update_investment_asset(
                    session,
                    asset.id,
                    name=row.name,
                    asset_class=row.asset_class,
                    symbol_or_identifier=row.symbol_or_identifier or asset.symbol_or_identifier,
                    investment_account_id=account_id or asset.investment_account_id,
                    units=row.units,
                    average_cost_paise=row.average_cost_paise,
                    current_value_paise=row.current_value_paise,
                    valuation_date=row.valuation_date,
                    notes=asset.notes or note_tag,
                    is_active=True,
                    user_id=owner_id,
                )
                record_valuation_snapshot(
                    session,
                    investment_asset_id=asset.id,
                    valuation_date=row.valuation_date,
                    value_paise=row.current_value_paise,
                    units=row.units,
                    source=f"Statement Import ({preview.filename})",
                    user_id=owner_id,
                )
                updated_count += 1
                continue

        create_investment_asset(
            session,
            name=row.name,
            asset_class=row.asset_class,
            symbol_or_identifier=row.symbol_or_identifier or None,
            investment_account_id=account_id,
            units=row.units,
            average_cost_paise=row.average_cost_paise,
            current_value_paise=row.current_value_paise,
            valuation_date=row.valuation_date,
            notes=note_tag,
            is_active=True,
            user_id=owner_id,
        )
        created_count += 1

    return created_count, updated_count


def export_investments_workbook_bytes(
    session: Session, *, user_id: int | None = None
) -> bytes:
    """Export active investment holdings in Groww-compatible Holdings_Statement + Asset_Allocation Excel."""
    owner_id = resolve_user_id(session, user_id)
    assets = list(
        session.scalars(
            select(InvestmentAsset)
            .where(InvestmentAsset.user_id == owner_id, InvestmentAsset.is_active.is_(True))
            .order_by(InvestmentAsset.asset_class, InvestmentAsset.name)
        ).all()
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Holdings_Statement"
    ws_alloc = wb.create_sheet("Asset_Allocation")

    as_on_dates = [a.valuation_date for a in assets if a.valuation_date]
    as_on = max(as_on_dates) if as_on_dates else date.today().isoformat()

    # Groww-compatible top metadata & Summary block
    ws["A1"] = "Name"
    ws["A1"].font = FONT_BOLD
    ws["B1"] = "Ledgerly Portfolio"
    ws["A2"] = "Statement Type"
    ws["A2"].font = FONT_BOLD
    ws["B2"] = f"Holdings statement as on {date.fromisoformat(as_on).strftime('%d-%m-%Y')}"

    ws["A4"] = "Summary"
    ws["A4"].font = Font(name="Calibri", size=11, bold=True, color="FF1B365D")

    start_row = 10
    last_row = start_row + max(len(assets), 1) - 1
    total_row = last_row + 1

    ws["A5"] = "Invested Value"
    ws["A5"].font = FONT_BOLD
    ws["B5"] = f"=SUM(E{start_row}:E{last_row})"
    ws["B5"].number_format = INR_FORMAT
    ws["B5"].fill = FILL_CARD
    ws["B5"].font = FONT_BOLD

    ws["A6"] = "Closing Value"
    ws["A6"].font = FONT_BOLD
    ws["B6"] = f"=SUM(G{start_row}:G{last_row})"
    ws["B6"].number_format = INR_FORMAT
    ws["B6"].fill = FILL_CARD
    ws["B6"].font = FONT_BOLD

    ws["A7"] = "Unrealised P&L"
    ws["A7"].font = FONT_BOLD
    ws["B7"] = "=B6-B5"
    ws["B7"].number_format = INR_FORMAT
    ws["B7"].fill = FILL_CARD
    ws["B7"].font = FONT_BOLD

    headers = [
        "Stock Name",
        "ISIN",
        "Quantity",
        "Average buy price",
        "Buy value",
        "Closing price",
        "Closing value",
        "Unrealised P&L",
        "Asset Class",
        "Valuation Date",
    ]
    hdr_row = 9
    ws.row_dimensions[hdr_row].height = 24
    for col_idx, title in enumerate(headers, start=1):
        c = ws.cell(row=hdr_row, column=col_idx, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = THIN_BORDER

    if assets:
        for idx, asset in enumerate(assets):
            r = start_row + idx
            units_float = float(Decimal(asset.units or "0"))
            avg_float = float(Decimal(asset.average_cost_paise) / Decimal(100))
            cur_float = float(Decimal(asset.current_value_paise) / Decimal(100))
            fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA

            vals = [
                asset.name,
                asset.symbol_or_identifier or "",
                units_float,
                avg_float,
                f"=C{r}*D{r}",
                f"=IF(C{r}>0, G{r}/C{r}, 0)",
                cur_float,
                f"=G{r}-E{r}",
                ASSET_CLASS_LABELS.get(asset.asset_class, asset.asset_class),
                asset.valuation_date or as_on,
            ]
            for col_idx, val in enumerate(vals, start=1):
                c = ws.cell(row=r, column=col_idx, value=val)
                c.fill = fill
                c.font = FONT_BOLD if col_idx == 1 else FONT_REG
                c.border = THIN_BORDER
                if col_idx == 3:
                    c.number_format = QTY_FORMAT
                elif col_idx in (4, 5, 6, 7, 8):
                    c.number_format = INR_FORMAT
    else:
        for col_idx in range(1, 11):
            c = ws.cell(row=start_row, column=col_idx, value=0.0 if col_idx in (3, 4, 5, 6, 7, 8) else "")
            c.border = THIN_BORDER
            if col_idx in (4, 5, 6, 7, 8):
                c.number_format = INR_FORMAT

    ws.cell(row=total_row, column=1, value="TOTAL")
    ws.cell(row=total_row, column=5, value=f"=SUM(E{start_row}:E{last_row})").number_format = INR_FORMAT
    ws.cell(row=total_row, column=7, value=f"=SUM(G{start_row}:G{last_row})").number_format = INR_FORMAT
    ws.cell(row=total_row, column=8, value=f"=SUM(H{start_row}:H{last_row})").number_format = INR_FORMAT
    for col_idx in range(1, 11):
        c = ws.cell(row=total_row, column=col_idx)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER

    ws.freeze_panes = "A10"
    ws.auto_filter.ref = f"A9:J{total_row}"
    widths = {1: 32, 2: 18, 3: 12, 4: 18, 5: 18, 6: 16, 7: 18, 8: 18, 9: 20, 10: 14}
    for col_idx, w in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    # Sheet 2: Asset_Allocation
    ws_alloc.merge_cells("B2:G2")
    ws_alloc["B2"] = "INVESTMENT ASSET ALLOCATION SUMMARY"
    ws_alloc["B2"].fill = FILL_NAVY
    ws_alloc["B2"].font = FONT_TITLE
    ws_alloc["B2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws_alloc.row_dimensions[2].height = 26

    alloc_headers = ["Asset Class", "Holdings Count", "Invested Value (₹)", "Closing Value (₹)", "Unrealised P&L (₹)", "Allocation %"]
    for offset, title in enumerate(alloc_headers):
        c = ws_alloc.cell(row=4, column=2 + offset, value=title)
        c.fill = FILL_NAVY
        c.font = FONT_HEADER
        c.border = THIN_BORDER

    present_classes = sorted({ASSET_CLASS_LABELS.get(a.asset_class, a.asset_class) for a in assets}) or ["Equities"]
    a_start = 5
    a_end = a_start + len(present_classes) - 1
    a_tot = a_end + 1

    for idx, label in enumerate(present_classes):
        r = a_start + idx
        fill = FILL_WHITE if idx % 2 == 0 else FILL_ZEBRA
        vals = [
            label,
            f"=COUNTIF(Holdings_Statement!$I${start_row}:$I${last_row}, B{r})",
            f"=SUMIF(Holdings_Statement!$I${start_row}:$I${last_row}, B{r}, Holdings_Statement!$E${start_row}:$E${last_row})",
            f"=SUMIF(Holdings_Statement!$I${start_row}:$I${last_row}, B{r}, Holdings_Statement!$G${start_row}:$G${last_row})",
            f"=E{r}-D{r}",
            f"=IF($E${a_tot}>0, E{r}/$E${a_tot}, 0)",
        ]
        for offset, val in enumerate(vals):
            c = ws_alloc.cell(row=r, column=2 + offset, value=val)
            c.fill = fill
            c.font = FONT_BOLD if offset == 0 else FONT_REG
            c.border = THIN_BORDER
            if offset == 1:
                c.number_format = "#,##0"
            elif offset in (2, 3, 4):
                c.number_format = INR_FORMAT
            elif offset == 5:
                c.number_format = PCT_FORMAT

    tot_alloc = [
        "TOTAL",
        f"=SUM(C{a_start}:C{a_end})",
        f"=SUM(D{a_start}:D{a_end})",
        f"=SUM(E{a_start}:E{a_end})",
        f"=SUM(F{a_start}:F{a_end})",
        f"=SUM(G{a_start}:G{a_end})",
    ]
    for offset, val in enumerate(tot_alloc):
        c = ws_alloc.cell(row=a_tot, column=2 + offset, value=val)
        c.fill = FILL_TOTAL
        c.font = FONT_BOLD
        c.border = TOTAL_BORDER
        if offset == 1:
            c.number_format = "#,##0"
        elif offset in (2, 3, 4):
            c.number_format = INR_FORMAT
        elif offset == 5:
            c.number_format = PCT_FORMAT

    chart = BarChart()
    chart.type = "col"
    chart.title = "Closing Value by Asset Class (₹)"
    chart.y_axis.number_format = INR_FORMAT
    chart.legend = None
    chart.width = 14
    chart.height = 8
    chart.add_data(Reference(ws_alloc, min_col=5, min_row=4, max_row=a_end), titles_from_data=True)
    chart.set_categories(Reference(ws_alloc, min_col=2, min_row=a_start, max_row=a_end))
    if chart.series:
        chart.series[0].graphicalProperties.solidFill = "20A4A6"
    ws_alloc.add_chart(chart, f"B{a_tot + 2}")

    for col_idx, w in {1: 3, 2: 24, 3: 16, 4: 20, 5: 20, 6: 20, 7: 16}.items():
        ws_alloc.column_dimensions[get_column_letter(col_idx)].width = w

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
