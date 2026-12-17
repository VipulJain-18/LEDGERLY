"""Import batch audit ORM model."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import Base

IMPORT_FORMATS = ("CSV", "XLSX")
IMPORT_STATUSES = ("STARTED", "COMPLETED", "FAILED")


class ImportBatch(Base):
    """Audit record for each CSV or Excel import execution."""

    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint("source_format IN ('CSV', 'XLSX')", name="chk_import_format"),
        CheckConstraint("rows_seen >= 0", name="chk_rows_seen"),
        CheckConstraint("rows_imported >= 0", name="chk_rows_imported"),
        CheckConstraint("rows_skipped >= 0", name="chk_rows_skipped"),
        CheckConstraint("rows_flagged_duplicate >= 0", name="chk_rows_flagged_dup"),
        CheckConstraint("status IN ('STARTED', 'COMPLETED', 'FAILED')", name="chk_import_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
    )
    source_filename: Mapped[str] = mapped_column(Text, nullable=False)
    source_format: Mapped[str] = mapped_column(Text, nullable=False)
    rows_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_imported: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_flagged_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="STARTED")
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=func.current_timestamp()
    )
    completed_at: Mapped[str | None] = mapped_column(Text, nullable=True)

    user = relationship("User", back_populates="import_batches")
    transactions = relationship("Transaction", back_populates="import_batch")

    def __repr__(self) -> str:
        return (
            f"<ImportBatch id={self.id} file={self.source_filename!r} "
            f"imported={self.rows_imported} status={self.status}>"
        )
