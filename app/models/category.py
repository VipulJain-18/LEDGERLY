"""Category ORM model with optional parent category."""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base

CATEGORY_TYPES = ("INCOME", "EXPENSE")


class Category(Base):
    """Income or expense category supporting parent-child nesting."""

    __tablename__ = "categories"
    __table_args__ = (
        CheckConstraint("category_type IN ('INCOME', 'EXPENSE')", name="chk_categories_type"),
        CheckConstraint("is_active IN (0, 1)", name="chk_categories_active"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category_type: Mapped[str] = mapped_column(Text, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("categories.id", onupdate="CASCADE", ondelete="RESTRICT"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    user = relationship("User", back_populates="categories")
    parent = relationship("Category", remote_side=[id], back_populates="children")
    children = relationship("Category", back_populates="parent")
    transactions = relationship("Transaction", back_populates="category")

    @property
    def full_name(self) -> str:
        """Return 'Parent / Child' when nested, or the category name."""
        if self.parent is not None:
            return f"{self.parent.name} / {self.name}"
        return self.name

    def __repr__(self) -> str:
        return f"<Category id={self.id} name={self.name!r} type={self.category_type}>"
