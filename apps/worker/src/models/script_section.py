import uuid
from datetime import datetime, timezone
from sqlalchemy import String, Integer, Text, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ScriptSection(Base):
    __tablename__ = "script_sections"
    __table_args__ = (
        UniqueConstraint("script_id", "position", name="uq_script_sections_script_position"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    script_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("scripts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    research_pack_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    section_type: Mapped[str] = mapped_column(String(64), nullable=False, default="body")
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    narration: Mapped[str] = mapped_column(Text, nullable=False, default="")
    narrative_goal: Mapped[str | None] = mapped_column(Text, nullable=True)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="verified")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now)

    script = relationship("Script", back_populates="sections")
    claim_links = relationship("ScriptSectionClaim", back_populates="section", cascade="all, delete-orphan")


class ScriptSectionClaim(Base):
    __tablename__ = "script_section_claims"

    section_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("script_sections.id", ondelete="CASCADE"), primary_key=True
    )
    claim_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("research_claims.id", ondelete="RESTRICT"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now)

    section = relationship("ScriptSection", back_populates="claim_links")
