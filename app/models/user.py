"""User ORM model for multi-user authentication and data isolation."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base


class User(Base):
    """Represents a Ledgerly user with isolated accounts, transactions, and settings."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("length(trim(user_id)) >= 3", name="chk_users_user_id_len"),
        CheckConstraint("is_admin IN (0, 1)", name="chk_users_is_admin"),
        CheckConstraint("is_active IN (0, 1)", name="chk_users_is_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    accounts = relationship("Account", back_populates="user", cascade="all, delete-orphan")
    categories = relationship("Category", back_populates="user", cascade="all, delete-orphan")
    investment_assets = relationship(
        "InvestmentAsset", back_populates="user", cascade="all, delete-orphan"
    )
    import_batches = relationship(
        "ImportBatch", back_populates="user", cascade="all, delete-orphan"
    )
    transactions = relationship(
        "Transaction", back_populates="user", cascade="all, delete-orphan"
    )
    settings = relationship("AppSetting", back_populates="user", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<User id={self.id} user_id={self.user_id!r} admin={self.is_admin}>"
