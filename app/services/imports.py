"""CSV and Excel transaction import with bank-statement detection and SHA-256 duplicate review."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    PAYMENT_MODES,
    TRANSACTION_TYPES,
    Account,
    Category,
    ImportBatch,
    Transaction,
)
from app.services.classifier import classify_transaction_text, load_custom_rules
from app.services.ledger import (
    ValidationError,
    create_account,
    create_category,
    create_transaction,
    resolve_user_id,
    validate_iso_date,
)
from app.services.money import rupees_to_paise


def _normalize_header_key(raw_key: object) -> str:
    """Normalize spreadsheet header strings for flexible bank-statement matching."""
    text = str(raw_key or "").strip().lower()
    # Collapse repeated spaces/newlines/tabs
    text = re.sub(r"\s+", " ", text)
    # Remove currency markers like (₹), (rs.), (inr)
    text = re.sub(r"\(\s*(?:₹|rs\.?|inr)\s*\)", "", text)
    text = text.replace("₹", "")
    # Replace punctuation/slashes/dots with spaces then underscores
    text = re.sub(r"[/.\-]+", " ", text)
    text = re.sub(r"\s+", "_", text.strip())
    return text.strip("_")


HEADER_ALIASES = {
    # Date columns
    "transaction_date": "date",
    "txn_date": "date",
    "date": "date",
    "tran_date": "date",
    "trans_date": "date",
    "posting_date": "date",
    # Type columns
    "transaction_type": "type",
    "txn_type": "type",
    "type": "type",
    "dr_cr": "dr_cr",
    "cr_dr": "dr_cr",
    # Single-column amount
    "amount_inr": "amount",
    "amount_rupees": "amount",
    "amount": "amount",
    "txn_amount": "amount",
    "transaction_amount": "amount",
    "amount_paise": "amount_paise",
    # Split Debit / Credit columns (standard Indian bank statements)
    "debit": "debit",
    "debit_amount": "debit",
    "debit_amt": "debit",
    "withdrawal": "debit",
    "withdrawal_amt": "debit",
    "withdrawals": "debit",
    "dr": "debit",
    "credit": "credit",
    "credit_amount": "credit",
    "credit_amt": "credit",
    "deposit": "credit",
    "deposit_amt": "credit",
    "deposits": "credit",
    "cr": "credit",
    # Account columns
    "account": "account",
    "account_name": "account",
    "source_account": "account",
    "destination_account": "destination_account",
    "to_account": "destination_account",
    # Category columns
    "category": "category",
    "category_name": "category",
    "sub_category": "sub_category",
    "sub_category_text": "sub_category",
    "subcategory": "sub_category",
    # Payment mode
    "payment_mode": "payment_mode",
    "mode": "payment_mode",
    # Description / narration
    "description": "description",
    "narration": "description",
    "description_narration": "description",
    "particulars": "description",
    "details": "description",
    "remarks": "description",
    "merchant": "description",
    # Reference / cheque number (stored into notes)
    "reference": "reference",
    "ref_no": "reference",
    "reference_no": "reference",
    "cheque_reference_no": "reference",
    "cheque_no": "reference",
    "chq_ref_no": "reference",
    "utr": "reference",
    # Notes / recurring
    "notes": "notes",
    "is_recurring": "is_recurring",
    "recurring": "is_recurring",
}

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d %b %Y",
    "%d-%b-%Y",
    "%d/%b/%Y",
    "%d %B %Y",
    "%d-%B-%Y",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%Y/%m/%d",
    "%d %b %y",
    "%d-%b-%y",
    "%d-%m-%y",
    "%d/%m/%y",
)


@dataclass
class PreviewRow:
    """Normalized row produced during step-1 upload parsing for duplicate review."""

    row_number: int
    status: str  # NEW | DUPLICATE | ERROR
    error: str | None
    transaction_date: str
    transaction_type: str
    amount_paise: int
    account_name: str
    account_id: int | None
    destination_account_name: str
    destination_account_id: int | None
    category_name: str
    category_id: int | None
    sub_category_text: str
    payment_mode: str
    description: str
    notes: str
    is_recurring: bool
    fingerprint: str | None
    duplicate_reason: str | None = None


@dataclass
class ImportPreview:
    """Complete parsed upload ready for user review."""

    token: str
    filename: str
    file_format: str
    auto_create_categories: bool
    rows: list[PreviewRow]
    new_count: int
    duplicate_count: int
    error_count: int
    pending_account_name: str = ""
    pending_account_type: str = "SAVINGS"
    user_id: int | None = None


def compute_import_fingerprint(
    *,
    transaction_date: str,
    amount_paise: int,
    transaction_type: str,
    account_name: str,
    description: str,
    notes: str,
    category_name: str,
) -> str:
    """Compute a normalized SHA-256 fingerprint for duplicate detection."""
    parts = [
        transaction_date.strip(),
        str(int(amount_paise)),
        transaction_type.strip().upper(),
        " ".join(account_name.strip().lower().split()),
        " ".join(description.strip().lower().split()),
        " ".join(notes.strip().lower().split()),
        " ".join(category_name.strip().lower().split()),
    ]
    payload = "|".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _normalize_cell_date(raw: object) -> str:
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    if isinstance(raw, date):
        return raw.isoformat()
    text = re.sub(r"\s+", " ", str(raw or "").strip())
    if not text:
        raise ValueError("Date is missing.")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return validate_iso_date(text, "Date")


def _normalize_payment_mode(raw: object, description: str = "") -> str:
    text = str(raw or "").strip().upper().replace(" ", "_")
    if text in PAYMENT_MODES:
        return text
    aliases = {
        "NEFT": "BANK_TRANSFER",
        "IMPS": "BANK_TRANSFER",
        "RTGS": "BANK_TRANSFER",
        "NETBANKING": "NET_BANKING",
        "CREDIT_CARD": "CARD",
        "DEBIT_CARD": "CARD",
    }
    if text in aliases:
        return aliases[text]

    # Infer payment mode from bank statement narration when omitted
    desc_upper = description.upper()
    if "UPI" in desc_upper:
        return "UPI"
    if any(tok in desc_upper for tok in ("NEFT", "IMPS", "RTGS", "FT/", "TRF")):
        return "BANK_TRANSFER"
    if any(tok in desc_upper for tok in ("ACH", "ECS", "NACH", "SI/", "AUTODEBIT")):
        return "AUTO_DEBIT"
    if any(tok in desc_upper for tok in ("POS", "CARD", "VISA", "MASTERCARD", "RUPAY")):
        return "CARD"
    if any(tok in desc_upper for tok in ("CHQ", "CHEQUE", "CLG")):
        return "CHEQUE"
    if any(tok in desc_upper for tok in ("ATM", "CASH")):
        return "CASH"
    return "OTHER"


def _normalize_bool(raw: object) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "yes", "y"}


def _parse_optional_amount_paise(raw: object) -> int:
    """Parse an optional Debit/Credit cell into paise (0 if blank or '-')."""
    if raw is None:
        return 0
    if isinstance(raw, (int, Decimal)):
        if raw == 0:
            return 0
        return rupees_to_paise(raw, allow_zero=True)
    text = str(raw).strip()
    if not text or text in {"-", "--", "—", "nil", "NIL", "NA", "N/A"}:
        return 0
    return rupees_to_paise(text, allow_zero=True)


def _find_header_index(rows: list[list[object]]) -> int:
    """Locate the table header row, skipping bank metadata/banner rows at the top."""
    best_idx = 0
    best_score = -1

    for idx, row in enumerate(rows[:60]):
        canonical_cols = set()
        for cell in row:
            norm = _normalize_header_key(cell)
            canonical = HEADER_ALIASES.get(norm)
            if canonical:
                canonical_cols.add(canonical)
        score = len(canonical_cols)
        has_date = "date" in canonical_cols
        has_money = bool(canonical_cols & {"amount", "amount_paise", "debit", "credit"})
        if has_date and has_money:
            return idx
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx


def _rows_from_matrix(matrix: list[list[object]]) -> tuple[list[tuple[int, dict[str, object]]], set[str]]:
    """Convert a 2D sheet/CSV matrix into (1-based excel_row_number, canonical_row) pairs."""
    if not matrix:
        raise ValueError("Uploaded file is empty.")

    header_idx = _find_header_index(matrix)
    header_cells = matrix[header_idx]
    col_mapping: list[tuple[int, str]] = []
    seen_canonical: set[str] = set()
    for col_idx, raw_header in enumerate(header_cells):
        norm = _normalize_header_key(raw_header)
        canonical = HEADER_ALIASES.get(norm)
        if canonical and canonical not in seen_canonical:
            col_mapping.append((col_idx, canonical))
            seen_canonical.add(canonical)

    if "date" not in seen_canonical:
        raise ValueError(
            "Could not find a Date column (e.g., 'Transaction Date' or 'transaction_date') in the file."
        )

    parsed_rows: list[tuple[int, dict[str, object]]] = []
    for row_offset, raw_vals in enumerate(matrix[header_idx + 1 :], start=header_idx + 2):
        if not any(v is not None and str(v).strip() != "" for v in raw_vals):
            continue
        row_dict: dict[str, object] = {}
        for col_idx, canonical in col_mapping:
            row_dict[canonical] = raw_vals[col_idx] if col_idx < len(raw_vals) else None
        parsed_rows.append((row_offset, row_dict))

    return parsed_rows, seen_canonical


def _read_raw_rows(file_bytes: bytes, file_format: str) -> tuple[list[tuple[int, dict[str, object]]], set[str]]:
    if file_format == "CSV":
        text = file_bytes.decode("utf-8-sig")
        matrix = [list(row) for row in csv.reader(io.StringIO(text))]
        return _rows_from_matrix(matrix)

    if file_format == "XLSX":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        except Exception as exc:
            raise ValueError(
                "Could not read Excel workbook. If your bank exported a legacy .xls or HTML file, please save it as .xlsx or .csv first."
            ) from exc
        try:
            ws = wb.active
            matrix = [list(row) for row in ws.iter_rows(values_only=True)]
            return _rows_from_matrix(matrix)
        finally:
            wb.close()

    raise ValueError("Unsupported file format. Upload a .csv or .xlsx file.")


def _is_non_transaction_summary_row(row: dict[str, object]) -> bool:
    """Detect trailing totals, disclaimers, or blank balance-only bank summary rows."""
    raw_date = str(row.get("date") or "").strip()
    desc = str(row.get("description") or "").strip().lower()
    has_amount = any(
        str(row.get(k) or "").strip() not in {"", "-", "--", "—"}
        for k in ("amount", "amount_paise", "debit", "credit")
    )
    if not raw_date and not has_amount:
        return True
    if not raw_date and any(
        kw in desc
        for kw in (
            "opening balance",
            "closing balance",
            "total",
            "statement summary",
            "generated on",
            "end of statement",
            "page ",
        )
    ):
        return True
    return False


def build_import_preview(
    session: Session,
    *,
    filename: str,
    file_bytes: bytes,
    default_account_id: int | None = None,
    new_account_name: str | None = None,
    new_account_type: str = "SAVINGS",
    auto_create_categories: bool = True,
    auto_classify: bool = True,
    account_holder_hint: str = "",
    user_id: int | None = None,
) -> ImportPreview:
    """Parse CSV/XLSX bytes, validate rows, and flag existing or in-file duplicates."""
    owner_id = resolve_user_id(session, user_id)
    lower_name = (filename or "").lower()
    if lower_name.endswith(".csv"):
        file_format = "CSV"
    elif lower_name.endswith(".xlsx"):
        file_format = "XLSX"
    else:
        raise ValueError("Only .csv and .xlsx files are supported.")

    raw_rows, detected_cols = _read_raw_rows(file_bytes, file_format)
    if not raw_rows:
        raise ValueError("Uploaded file contains no transaction rows.")

    accounts_by_name = {
        a.name.strip().lower(): a
        for a in session.scalars(select(Account).where(Account.user_id == owner_id)).all()
    }
    default_account = (
        session.scalar(
            select(Account).where(
                Account.id == default_account_id, Account.user_id == owner_id
            )
        )
        if default_account_id
        else None
    )
    clean_new_acct = (new_account_name or "").strip()
    pending_account_name = ""

    if default_account is None and clean_new_acct:
        matched = accounts_by_name.get(clean_new_acct.lower())
        if matched is not None:
            default_account = matched
        else:
            pending_account_name = clean_new_acct

    if "account" not in detected_cols and default_account is None and not pending_account_name:
        if not accounts_by_name:
            raise ValueError(
                "No accounts exist yet. Enter a New Account Name below (e.g., AU Bank Savings) or create an account first."
            )
        raise ValueError(
            "This file does not contain an Account column. Select a Default Account or enter a New Account Name."
        )
    categories = list(session.scalars(select(Category).where(Category.user_id == owner_id)).all())
    categories_by_key = {
        (c.category_type, c.name.strip().lower()): c for c in categories
    }

    existing_fingerprints = set(
        session.scalars(
            select(Transaction.import_fingerprint).where(
                Transaction.user_id == owner_id,
                Transaction.import_fingerprint.is_not(None),
            )
        ).all()
    )
    custom_rules = load_custom_rules(session, user_id=owner_id) if auto_classify else []
    seen_in_file: set[str] = set()

    preview_rows: list[PreviewRow] = []
    for row_number, row in raw_rows:
        if _is_non_transaction_summary_row(row):
            continue

        try:
            iso_date = _normalize_cell_date(row.get("date"))

            # Determine transaction type & amount (supports explicit type/amount OR Debit/Credit columns)
            raw_type = str(row.get("type") or "").strip().upper()
            if raw_type:
                if raw_type not in TRANSACTION_TYPES:
                    raise ValueError(
                        f"Invalid transaction type {raw_type!r}; expected INCOME, EXPENSE, TRANSFER, or INVESTMENT."
                    )
                txn_type = raw_type
                if row.get("amount") not in (None, ""):
                    amount_paise = rupees_to_paise(str(row["amount"]))
                elif row.get("amount_paise") not in (None, ""):
                    amount_paise = int(str(row["amount_paise"]).strip())
                    if amount_paise <= 0:
                        raise ValueError("amount_paise must be greater than zero.")
                else:
                    debit_paise = _parse_optional_amount_paise(row.get("debit"))
                    credit_paise = _parse_optional_amount_paise(row.get("credit"))
                    amount_paise = debit_paise or credit_paise
                    if amount_paise <= 0:
                        raise ValueError("Amount is missing.")
            elif "debit" in detected_cols or "credit" in detected_cols:
                debit_paise = _parse_optional_amount_paise(row.get("debit"))
                credit_paise = _parse_optional_amount_paise(row.get("credit"))
                if debit_paise > 0 and credit_paise > 0:
                    raise ValueError("Both Debit and Credit are populated on the same row.")
                if debit_paise > 0:
                    txn_type = "EXPENSE"
                    amount_paise = debit_paise
                elif credit_paise > 0:
                    txn_type = "INCOME"
                    amount_paise = credit_paise
                else:
                    raise ValueError("Both Debit and Credit amounts are empty or zero.")
            elif "dr_cr" in detected_cols and row.get("amount") not in (None, ""):
                dr_cr = str(row.get("dr_cr") or "").strip().upper()
                amount_paise = rupees_to_paise(str(row["amount"]))
                if dr_cr in {"DR", "DEBIT", "D"}:
                    txn_type = "EXPENSE"
                elif dr_cr in {"CR", "CREDIT", "C"}:
                    txn_type = "INCOME"
                else:
                    raise ValueError(f"Unrecognized Dr/Cr indicator {dr_cr!r}.")
            else:
                raise ValueError("Transaction type and amount columns are missing.")

            acct_name_raw = str(row.get("account") or "").strip()
            resolved_account_id: int | None = None
            resolved_account_name = ""
            if acct_name_raw:
                account = accounts_by_name.get(acct_name_raw.lower())
                if account is None:
                    raise ValueError(f"Unknown account {acct_name_raw!r}.")
                resolved_account_id = account.id
                resolved_account_name = account.name
            elif default_account is not None:
                resolved_account_id = default_account.id
                resolved_account_name = default_account.name
            elif pending_account_name:
                resolved_account_id = None
                resolved_account_name = pending_account_name
            else:
                raise ValueError("Account is missing and no default account was selected.")

            dest_name_raw = str(row.get("destination_account") or "").strip()
            dest_account_id: int | None = None
            if txn_type == "TRANSFER":
                if not dest_name_raw:
                    raise ValueError("Transfer requires destination_account.")
                dest_acct = accounts_by_name.get(dest_name_raw.lower())
                if dest_acct is None:
                    raise ValueError(f"Unknown destination account {dest_name_raw!r}.")
                if resolved_account_id is not None and dest_acct.id == resolved_account_id:
                    raise ValueError("Transfer source and destination accounts cannot match.")
                dest_account_id = dest_acct.id
            elif dest_name_raw:
                raise ValueError("destination_account is only valid for TRANSFER rows.")

            cat_name_raw = str(row.get("category") or "").strip()
            cat_id: int | None = None
            if txn_type in ("INCOME", "EXPENSE") and cat_name_raw:
                cat_obj = categories_by_key.get((txn_type, cat_name_raw.lower()))
                if cat_obj is not None:
                    cat_id = cat_obj.id
                elif not auto_create_categories:
                    raise ValueError(f"Unknown {txn_type.lower()} category {cat_name_raw!r}.")

            sub_cat = str(row.get("sub_category") or "").strip()
            description = re.sub(r"\s+", " ", str(row.get("description") or "").strip())
            payment_mode = _normalize_payment_mode(row.get("payment_mode"), description)

            if (
                auto_classify
                and not cat_name_raw
                and txn_type in ("INCOME", "EXPENSE")
                and description
            ):
                cls_res = classify_transaction_text(
                    description=description,
                    transaction_type=txn_type,
                    payment_mode=payment_mode,
                    account_name=resolved_account_name,
                    account_holder_hint=account_holder_hint,
                    custom_rules=custom_rules,
                )
                if cls_res.category_name != "Uncategorized":
                    cat_name_raw = cls_res.category_name
                    if not sub_cat:
                        sub_cat = cls_res.sub_category_text
                    cat_obj = categories_by_key.get((txn_type, cat_name_raw.lower()))
                    if cat_obj is not None:
                        cat_id = cat_obj.id

            ref_no = str(row.get("reference") or "").strip()
            notes = str(row.get("notes") or "").strip()
            if ref_no:
                notes = f"{notes} | Ref: {ref_no}".strip(" |") if notes else f"Ref: {ref_no}"

            is_recurring = _normalize_bool(row.get("is_recurring"))

            fp = compute_import_fingerprint(
                transaction_date=iso_date,
                amount_paise=amount_paise,
                transaction_type=txn_type,
                account_name=resolved_account_name,
                description=description,
                notes=notes,
                category_name=cat_name_raw,
            )

            status = "NEW"
            dup_reason: str | None = None
            if fp in existing_fingerprints:
                status = "DUPLICATE"
                dup_reason = "Matches an existing transaction in the ledger."
            elif fp in seen_in_file:
                status = "DUPLICATE"
                dup_reason = "Duplicate row inside this uploaded file."
            seen_in_file.add(fp)

            preview_rows.append(
                PreviewRow(
                    row_number=row_number,
                    status=status,
                    error=None,
                    transaction_date=iso_date,
                    transaction_type=txn_type,
                    amount_paise=amount_paise,
                    account_name=resolved_account_name,
                    account_id=resolved_account_id,
                    destination_account_name=dest_name_raw,
                    destination_account_id=dest_account_id,
                    category_name=cat_name_raw,
                    category_id=cat_id,
                    sub_category_text=sub_cat,
                    payment_mode=payment_mode,
                    description=description,
                    notes=notes,
                    is_recurring=is_recurring,
                    fingerprint=fp,
                    duplicate_reason=dup_reason,
                )
            )
        except Exception as exc:
            preview_rows.append(
                PreviewRow(
                    row_number=row_number,
                    status="ERROR",
                    error=str(exc),
                    transaction_date=str(row.get("date") or ""),
                    transaction_type=str(row.get("type") or ""),
                    amount_paise=0,
                    account_name=str(row.get("account") or (default_account.name if default_account else "")),
                    account_id=default_account.id if default_account else None,
                    destination_account_name=str(row.get("destination_account") or ""),
                    destination_account_id=None,
                    category_name=str(row.get("category") or ""),
                    category_id=None,
                    sub_category_text=str(row.get("sub_category") or ""),
                    payment_mode="OTHER",
                    description=str(row.get("description") or ""),
                    notes=str(row.get("notes") or ""),
                    is_recurring=False,
                    fingerprint=None,
                )
            )

    if not preview_rows:
        raise ValueError("No valid or parseable transaction rows were found in the file.")

    return ImportPreview(
        token=uuid.uuid4().hex,
        filename=filename,
        file_format=file_format,
        auto_create_categories=auto_create_categories,
        rows=preview_rows,
        new_count=sum(1 for r in preview_rows if r.status == "NEW"),
        duplicate_count=sum(1 for r in preview_rows if r.status == "DUPLICATE"),
        error_count=sum(1 for r in preview_rows if r.status == "ERROR"),
        pending_account_name=pending_account_name,
        pending_account_type=new_account_type,
        user_id=owner_id,
    )


def save_preview_to_disk(preview: ImportPreview, preview_dir: Path) -> Path:
    """Persist an ImportPreview JSON file outside the cookie session."""
    preview_dir.mkdir(parents=True, exist_ok=True)
    target = preview_dir / f"{preview.token}.json"
    payload = {
        "token": preview.token,
        "filename": preview.filename,
        "file_format": preview.file_format,
        "auto_create_categories": preview.auto_create_categories,
        "new_count": preview.new_count,
        "duplicate_count": preview.duplicate_count,
        "error_count": preview.error_count,
        "pending_account_name": preview.pending_account_name,
        "pending_account_type": preview.pending_account_type,
        "user_id": preview.user_id,
        "rows": [asdict(r) for r in preview.rows],
    }
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def load_preview_from_disk(token: str, preview_dir: Path) -> ImportPreview | None:
    """Load a persisted ImportPreview by token."""
    safe_token = "".join(ch for ch in token if ch.isalnum())
    if not safe_token:
        return None
    target = preview_dir / f"{safe_token}.json"
    if not target.exists():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    rows = [PreviewRow(**item) for item in data["rows"]]
    return ImportPreview(
        token=data["token"],
        filename=data["filename"],
        file_format=data["file_format"],
        auto_create_categories=bool(data.get("auto_create_categories", True)),
        rows=rows,
        new_count=int(data["new_count"]),
        duplicate_count=int(data["duplicate_count"]),
        error_count=int(data["error_count"]),
        pending_account_name=str(data.get("pending_account_name", "")),
        pending_account_type=str(data.get("pending_account_type", "SAVINGS")),
        user_id=data.get("user_id"),
    )


def commit_import_preview(
    session: Session,
    preview: ImportPreview,
    selected_row_numbers: set[int],
    *,
    user_id: int | None = None,
) -> ImportBatch:
    """Commit approved preview rows atomically and write an ImportBatch audit record."""
    owner_id = resolve_user_id(session, user_id if user_id is not None else preview.user_id)
    if preview.user_id is not None and preview.user_id != owner_id:
        raise ValidationError("Import preview does not belong to the active user.")

    batch = ImportBatch(
        user_id=owner_id,
        source_filename=preview.filename,
        source_format=preview.file_format,
        rows_seen=len(preview.rows),
        rows_flagged_duplicate=preview.duplicate_count,
        status="STARTED",
    )
    session.add(batch)
    session.flush()

    categories_by_key = {
        (c.category_type, c.name.strip().lower()): c
        for c in session.scalars(select(Category).where(Category.user_id == owner_id)).all()
    }

    pending_account: Account | None = None
    if preview.pending_account_name:
        existing_acct = session.scalar(
            select(Account).where(
                Account.user_id == owner_id,
                Account.name.ilike(preview.pending_account_name),
            )
        )
        if existing_acct is not None:
            pending_account = existing_acct
        else:
            valid_dates = [
                r.transaction_date
                for r in preview.rows
                if r.status != "ERROR" and r.row_number in selected_row_numbers
            ]
            open_date = min(valid_dates) if valid_dates else date.today().isoformat()
            pending_account = create_account(
                session,
                name=preview.pending_account_name,
                account_type=preview.pending_account_type or "SAVINGS",
                opening_balance_paise=0,
                opening_balance_date=open_date,
                user_id=owner_id,
            )

    imported = 0
    skipped = 0
    for row in preview.rows:
        if row.status == "ERROR" or row.row_number not in selected_row_numbers:
            skipped += 1
            continue

        target_account_id = row.account_id
        if target_account_id is None and pending_account is not None:
            target_account_id = pending_account.id

        cat_id = row.category_id
        if (
            cat_id is None
            and row.category_name
            and row.transaction_type in ("INCOME", "EXPENSE")
            and preview.auto_create_categories
        ):
            key = (row.transaction_type, row.category_name.strip().lower())
            existing_cat = categories_by_key.get(key)
            if existing_cat is None:
                existing_cat = create_category(
                    session,
                    name=row.category_name,
                    category_type=row.transaction_type,
                    user_id=owner_id,
                )
                categories_by_key[key] = existing_cat
            cat_id = existing_cat.id

        fp = row.fingerprint
        if row.status == "DUPLICATE" and fp is not None:
            fp = f"{fp}:override:{batch.id}:{row.row_number}"

        create_transaction(
            session,
            transaction_date=row.transaction_date,
            transaction_type=row.transaction_type,
            amount_paise=row.amount_paise,
            account_id=target_account_id,  # type: ignore[arg-type]
            destination_account_id=row.destination_account_id,
            category_id=cat_id,
            payment_mode=row.payment_mode,
            description=row.description,
            sub_category_text=row.sub_category_text,
            is_recurring=row.is_recurring,
            notes=row.notes,
            import_batch_id=batch.id,
            import_fingerprint=fp,
            user_id=owner_id,
        )
        imported += 1

    batch.rows_imported = imported
    batch.rows_skipped = skipped
    batch.status = "COMPLETED"
    batch.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    session.flush()
    return batch
