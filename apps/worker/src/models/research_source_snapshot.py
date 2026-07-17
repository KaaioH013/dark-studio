import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ResearchSourceSnapshot(Base):
    __tablename__ = "research_source_snapshots"
    __table_args__ = (
        UniqueConstraint("source_id", "version", name="uq_snapshots_source_version"),
        UniqueConstraint(
            "source_id",
            "extraction_job_id",
            name="uq_snapshots_source_extraction_job",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    source_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    extraction_job_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    final_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    publisher: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    content_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    extraction_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extractor_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duplicate_of_snapshot_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("research_source_snapshots.id", ondelete="SET NULL"), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)

    source = relationship("ResearchSource", back_populates="snapshots")
    chunks = relationship("ResearchSourceChunk", back_populates="snapshot", cascade="all, delete-orphan")
