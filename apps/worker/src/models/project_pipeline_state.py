from datetime import datetime, timezone
from sqlalchemy import String, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from .base import Base


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ProjectPipelineState(Base):
    __tablename__ = "project_pipeline_state"

    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    current_approved_research_pack_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True
    )
    current_approved_script_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scripts.id", ondelete="SET NULL"), nullable=True
    )
    working_research_pack_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True
    )
    working_script_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scripts.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_now, onupdate=_now)
