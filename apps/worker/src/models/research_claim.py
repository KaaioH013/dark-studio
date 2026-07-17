import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Float, Text, DateTime, ForeignKey, CheckConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ResearchClaim(Base):
    __tablename__ = "research_claims"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_research_claims_confidence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    research_pack_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(String(32), nullable=False, default="fact")
    support_status: Mapped[str] = mapped_column(String(32), nullable=False, default="insufficient")
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)

    pack = relationship("ResearchPack", back_populates="claims")
    evidences = relationship("ResearchClaimEvidence", back_populates="claim", cascade="all, delete-orphan")
