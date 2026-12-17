"""Investment asset, investment transaction, and valuation snapshot ORM models."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base

ASSET_CLASSES = (
    "MUTUAL_FUND",
    "EQUITY",
    "FIXED_DEPOSIT",
    "BOND",
    "GOLD",
    "OTHER",
)

ASSET_CLASS_LABELS = {
    "MUTUAL_FUND": "Mutual Funds",
    "EQUITY": "Equities",
    "FIXED_DEPOSIT": "Fixed Deposits",
    "BOND": "Bonds",
    "GOLD": "Gold",
    "OTHER": "Other",
}

INVESTMENT_ACTIVITY_TYPES = (
    "BUY",
    "SELL",
    "DIVIDEND",
    "INTEREST",
    "MATURITY",
    "SPLIT",
    "BONUS",
    "OTHER",
)


class InvestmentAsset(Base):
    """Represents a mutual fund, stock, fixed deposit, bond, or gold holding."""

    __tablename__ = "investment_assets"
    __table_args__ = (
        CheckConstraint(
            "asset_class IN ('MUTUAL_FUND', 'EQUITY', 'FIXED_DEPOSIT', 'BOND', 'GOLD', 'OTHER')",
            name="chk_assets_class",
        ),
        CheckConstraint("average_cost_paise >= 0", name="chk_assets_avg_cost"),
        CheckConstraint("current_value_paise >= 0", name="chk_assets_current_val"),
        CheckConstraint("is_active IN (0, 1)", name="chk_assets_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    asset_class: Mapped[str] = mapped_column(Text, nullable=False)
    symbol_or_identifier: Mapped[str | None] = mapped_column(Text, nullable=True)
    investment_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=True,
    )
    units: Mapped[str] = mapped_column(Text, nullable=False, default="0")
    average_cost_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_value_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valuation_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    maturity_date: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    user = relationship("User", back_populates="investment_assets")
    investment_account = relationship("Account", back_populates="investment_assets")
    investment_transactions = relationship(
        "InvestmentTransaction",
        back_populates="investment_asset",
    )
    valuation_snapshots = relationship(
        "ValuationSnapshot",
        back_populates="investment_asset",
        cascade="all, delete-orphan",
        order_by="ValuationSnapshot.valuation_date.desc()",
    )

    @property
    def asset_class_label(self) -> str:
        return ASSET_CLASS_LABELS.get(self.asset_class, self.asset_class)

    def __repr__(self) -> str:
        return f"<InvestmentAsset id={self.id} name={self.name!r} class={self.asset_class}>"


class InvestmentTransaction(Base):
    """Asset-level units and pricing details linked 1:1 to a ledger Transaction."""

    __tablename__ = "investment_transactions"
    __table_args__ = (
        CheckConstraint(
            "activity_type IN ('BUY', 'SELL', 'DIVIDEND', 'INTEREST', 'MATURITY', 'SPLIT', 'BONUS', 'OTHER')",
            name="chk_inv_txn_activity",
        ),
        CheckConstraint("unit_price_paise >= 0", name="chk_inv_txn_unit_price"),
        CheckConstraint("charges_paise >= 0", name="chk_inv_txn_charges"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("transactions.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    investment_asset_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("investment_assets.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=False,
    )
    activity_type: Mapped[str] = mapped_column(Text, nullable=False)
    units: Mapped[str] = mapped_column(Text, nullable=False, default="0")
    unit_price_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    charges_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    transaction = relationship("Transaction", back_populates="investment_detail")
    investment_asset = relationship(
        "InvestmentAsset", back_populates="investment_transactions"
    )

    def __repr__(self) -> str:
        return (
            f"<InvestmentTransaction id={self.id} asset_id={self.investment_asset_id} "
            f"activity={self.activity_type}>"
        )


class ValuationSnapshot(Base):
    """Historical valuation snapshot for an investment asset."""

    __tablename__ = "valuation_snapshots"
    __table_args__ = (
        CheckConstraint("value_paise >= 0", name="chk_valuation_value"),
        UniqueConstraint("investment_asset_id", "valuation_date", name="uq_valuation_asset_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investment_asset_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("investment_assets.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    valuation_date: Mapped[str] = mapped_column(Text, nullable=False)
    units: Mapped[str] = mapped_column(Text, nullable=False, default="0")
    value_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    investment_asset = relationship(
        "InvestmentAsset", back_populates="valuation_snapshots"
    )

    def __repr__(self) -> str:
        return (
            f"<ValuationSnapshot asset_id={self.investment_asset_id} "
            f"date={self.valuation_date} value_paise={self.value_paise}>"
        )
