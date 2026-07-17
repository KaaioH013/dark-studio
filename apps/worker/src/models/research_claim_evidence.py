from datetime import datetime, timezone
from sqlalchemy import String, Float, Text, DateTime, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ResearchClaimEvidence(Base):
    __tablename__ = "research_claim_evidences"

    claim_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_claims.id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_source_snapshots.id", ondelete="RESTRICT"), primary_key=True
    )
    evidence_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    locator_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)

    claim = relationship("ResearchClaim", back_populates="evidences")
