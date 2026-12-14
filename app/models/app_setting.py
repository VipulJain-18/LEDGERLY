"""Application settings key-value ORM model."""

from __future__ import annotations

from sqlalchemy import Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import Base


class AppSetting(Base):
    """Stores installation-level preferences and projection assumptions."""

    __tablename__ = "app_settings"

    setting_key: Mapped[str] = mapped_column(Text, primary_key=True)
    setting_value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )

    def __repr__(self) -> str:
        return f"<AppSetting {self.setting_key!r}={self.setting_value!r}>"
