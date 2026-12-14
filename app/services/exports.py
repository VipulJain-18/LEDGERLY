"""CSV export service for filtered or complete ledger transactions."""

from __future__ import annotations

import csv
import io

from sqlalchemy.orm import Session

from app.services.ledger import TransactionFilter, build_transaction_query
from app.services.money import paise_to_rupees

EXPORT_COLUMNS = [
    "id",
    "transaction_date",
    "transaction_type",
    "amount_inr",
    "amount_paise",
    "account",
    "destination_account",
    "category",
    "sub_category_text",
    "payment_mode",
    "description",
    "is_recurring",
    "notes",
]


def export_transactions_csv(
    session: Session, filters: TransactionFilter | None = None
) -> str:
    """Serialize matching ledger transactions to UTF-8 CSV text."""
    stmt, _ = build_transaction_query(filters or TransactionFilter())
    rows = session.scalars(stmt).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_COLUMNS)

    for txn in rows:
        writer.writerow(
            [
                txn.id,
                txn.transaction_date,
                txn.transaction_type,
                paise_to_rupees(txn.amount_paise),
                txn.amount_paise,
                txn.account.name if txn.account else "",
                txn.destination_account.name if txn.destination_account else "",
                txn.category.full_name if txn.category else "",
                txn.sub_category_text or "",
                txn.payment_mode,
                txn.description or "",
                "1" if txn.is_recurring else "0",
                txn.notes or "",
            ]
        )

    return buf.getvalue()
