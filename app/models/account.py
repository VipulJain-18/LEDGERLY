"""Account ORM model."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base

LIQUID_ACCOUNT_TYPES = ("SAVINGS", "CURRENT", "WALLET", "CASH")
INVESTMENT_ACCOUNT_TYPES = ("MUTUAL_FUND", "EQUITY", "FIXED_DEPOSIT", "OTHER_INVESTMENT")
LIABILITY_ACCOUNT_TYPES = ("LIABILITY",)
ACCOUNT_TYPES = LIQUID_ACCOUNT_TYPES + INVESTMENT_ACCOUNT_TYPES + LIABILITY_ACCOUNT_TYPES

ACCOUNT_TYPE_LABELS = {
    "SAVINGS": "Savings Bank",
    "CURRENT": "Current Bank",
    "WALLET": "Digital Wallet",
    "CASH": "Cash",
    "MUTUAL_FUND": "Mutual Fund Account",
    "EQUITY": "Equity / Demat",
    "FIXED_DEPOSIT": "Fixed Deposit",
    "OTHER_INVESTMENT": "Other Investment",
    "LIABILITY": "Liability / Loan / Card",
}


class Account(Base):
    """Represents a bank, wallet, cash, investment, or liability account."""

    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('SAVINGS','CURRENT','WALLET','CASH','MUTUAL_FUND','EQUITY','FIXED_DEPOSIT','OTHER_INVESTMENT','LIABILITY')",
            name="chk_accounts_type",
        ),
        CheckConstraint(
            "account_number_last4 IS NULL OR length(account_number_last4) = 4",
            name="chk_accounts_last4",
        ),
        CheckConstraint("currency = 'INR'", name="chk_accounts_currency"),
        CheckConstraint("is_active IN (0, 1)", name="chk_accounts_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    account_type: Mapped[str] = mapped_column(Text, nullable=False)
    institution: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_number_last4: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="INR")
    opening_balance_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opening_balance_date: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    user = relationship("User", back_populates="accounts")
    transactions = relationship(
        "Transaction",
        foreign_keys="Transaction.account_id",
        back_populates="account",
    )
    incoming_transfers = relationship(
        "Transaction",
        foreign_keys="Transaction.destination_account_id",
        back_populates="destination_account",
    )
    investment_assets = relationship(
        "InvestmentAsset",
        back_populates="investment_account",
    )

    @property
    def type_label(self) -> str:
        return ACCOUNT_TYPE_LABELS.get(self.account_type, self.account_type)

    @property
    def is_liquid(self) -> bool:
        return self.account_type in LIQUID_ACCOUNT_TYPES

    @property
    def is_investment_account(self) -> bool:
        return self.account_type in INVESTMENT_ACCOUNT_TYPES

    @property
    def is_liability(self) -> bool:
        return self.account_type in LIABILITY_ACCOUNT_TYPES

    def __repr__(self) -> str:
        return f"<Account id={self.id} name={self.name!r} type={self.account_type}>"
