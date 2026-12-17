"""CSV export service for filtered or complete ledger transactions."""

from __future__ import annotations

import csv
import io

from dataclasses import replace

from sqlalchemy.orm import Session

from app.services.ledger import TransactionFilter, build_transaction_query, resolve_user_id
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
    session: Session,
    filters: TransactionFilter | None = None,
    *,
    user_id: int | None = None,
) -> str:
    """Serialize matching ledger transactions to UTF-8 CSV text."""
    owner_id = resolve_user_id(
        session,
        user_id if user_id is not None else (filters.user_id if filters else None),
    )
    scoped_filter = replace(filters or TransactionFilter(), user_id=owner_id)
    stmt, _ = build_transaction_query(scoped_filter, user_id=owner_id)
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
