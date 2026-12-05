import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class QuarantineEntry(Base):
    """A test that CI should not let fail the build. Removing an entry keeps its history."""

    __tablename__ = "quarantine_entries"
    __table_args__ = (
        # At most one active entry per test.
        Index(
            "uq_quarantine_entries_active_test",
            "test_case_id",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        Index("ix_quarantine_entries_project", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    test_case_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("test_cases.id", ondelete="CASCADE")
    )
    source: Mapped[str] = mapped_column(String(20))  # manual | suggestion
    reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
