"""Ledger transaction ORM model."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base

TRANSACTION_TYPES = ("INCOME", "EXPENSE", "TRANSFER", "INVESTMENT")
PAYMENT_MODES = (
    "CASH",
    "UPI",
    "CARD",
    "NET_BANKING",
    "BANK_TRANSFER",
    "CHEQUE",
    "AUTO_DEBIT",
    "OTHER",
)

PAYMENT_MODE_LABELS = {
    "CASH": "Cash",
    "UPI": "UPI",
    "CARD": "Card",
    "NET_BANKING": "Net Banking",
    "BANK_TRANSFER": "Bank Transfer",
    "CHEQUE": "Cheque",
    "AUTO_DEBIT": "Auto Debit",
    "OTHER": "Other",
}


class Transaction(Base):
    """Main financial ledger record stored in integer paise."""

    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint(
            "transaction_type IN ('INCOME', 'EXPENSE', 'TRANSFER', 'INVESTMENT')",
            name="chk_transactions_type",
        ),
        CheckConstraint("amount_paise > 0", name="chk_transactions_positive_amount"),
        CheckConstraint(
            "payment_mode IN ('CASH','UPI','CARD','NET_BANKING','BANK_TRANSFER','CHEQUE','AUTO_DEBIT','OTHER')",
            name="chk_transactions_payment_mode",
        ),
        CheckConstraint("is_recurring IN (0, 1)", name="chk_transactions_recurring"),
        CheckConstraint(
            "(transaction_type = 'TRANSFER' AND destination_account_id IS NOT NULL AND destination_account_id <> account_id) "
            "OR (transaction_type <> 'TRANSFER' AND destination_account_id IS NULL)",
            name="chk_transactions_transfer_accounts",
        ),
        Index(
            "uq_transactions_user_fingerprint",
            "user_id",
            "import_fingerprint",
            unique=True,
            sqlite_where=text("import_fingerprint IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    transaction_date: Mapped[str] = mapped_column(Text, nullable=False)
    transaction_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    category_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("categories.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=True,
    )
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=False,
    )
    destination_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=True,
    )
    payment_mode: Mapped[str] = mapped_column(Text, nullable=False, default="OTHER")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sub_category_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_recurring: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    import_batch_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("import_batches.id", onupdate="CASCADE", ondelete="SET NULL"),
        nullable=True,
    )
    import_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    user = relationship("User", back_populates="transactions")
    account = relationship(
        "Account",
        foreign_keys=[account_id],
        back_populates="transactions",
    )
    destination_account = relationship(
        "Account",
        foreign_keys=[destination_account_id],
        back_populates="incoming_transfers",
    )
    category = relationship("Category", back_populates="transactions")
    import_batch = relationship("ImportBatch", back_populates="transactions")
    investment_detail = relationship(
        "InvestmentTransaction",
        back_populates="transaction",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    @property
    def payment_mode_label(self) -> str:
        return PAYMENT_MODE_LABELS.get(self.payment_mode, self.payment_mode)

    def __repr__(self) -> str:
        return (
            f"<Transaction id={self.id} date={self.transaction_date} "
            f"type={self.transaction_type} paise={self.amount_paise}>"
        )
