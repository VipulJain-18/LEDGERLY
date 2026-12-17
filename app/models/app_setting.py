"""Application settings key-value ORM model."""

from __future__ import annotations

from sqlalchemy import ForeignKey, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base


class AppSetting(Base):
    """Stores per-user preferences and projection assumptions."""

    __tablename__ = "app_settings"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        primary_key=True,
    )
    setting_key: Mapped[str] = mapped_column(Text, primary_key=True)
    setting_value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    user = relationship("User", back_populates="settings")

    def __repr__(self) -> str:
        return f"<AppSetting user_id={self.user_id} {self.setting_key!r}={self.setting_value!r}>"
