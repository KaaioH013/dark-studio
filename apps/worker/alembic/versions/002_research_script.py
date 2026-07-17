"""Marco 2: research sources/snapshots, packs, scripts, costs, pipeline state

Revision ID: 002
Revises: 001
Create Date: 2026-07-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("original_url", sa.Text, nullable=False),
        sa.Column("normalized_url", sa.Text, nullable=False),
        sa.Column("url_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="candidate"),
        sa.Column("duplicate_of_source_id", sa.String(36), sa.ForeignKey("research_sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "url_hash", name="uq_research_sources_project_url_hash"),
    )

    op.create_table(
        "research_source_snapshots",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source_id", sa.String(36), sa.ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("extraction_job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("final_url", sa.Text, nullable=True),
        sa.Column("captured_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("http_status", sa.Integer, nullable=True),
        sa.Column("content_type", sa.String(128), nullable=True),
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("author", sa.Text, nullable=True),
        sa.Column("publisher", sa.Text, nullable=True),
        sa.Column("published_at", sa.DateTime, nullable=True),
        sa.Column("content_text", sa.Text, nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True, index=True),
        sa.Column("extraction_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("extraction_method", sa.String(64), nullable=True),
        sa.Column("extractor_version", sa.String(32), nullable=True),
        sa.Column("duplicate_of_snapshot_id", sa.String(36), sa.ForeignKey("research_source_snapshots.id", ondelete="SET NULL"), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("error_message", sa.Text, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source_id", "version", name="uq_snapshots_source_version"),
        sa.UniqueConstraint("source_id", "extraction_job_id", name="uq_snapshots_source_extraction_job"),
    )

    op.create_table(
        "research_source_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("research_source_snapshots.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("content_text", sa.Text, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("token_count", sa.Integer, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("snapshot_id", "position", name="uq_chunks_snapshot_position"),
    )

    op.create_table(
        "research_packs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("is_stale", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("stale_at", sa.DateTime, nullable=True),
        sa.Column("stale_reason", sa.Text, nullable=True),
        sa.Column("confidence", sa.Float, nullable=True),
        sa.Column("unresolved_questions", sa.JSON, nullable=True),
        sa.Column("prompt_name", sa.String(128), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=True),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("input_hash", sa.String(64), nullable=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider_response_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "version", name="uq_research_packs_project_version"),
        sa.UniqueConstraint("job_id", name="uq_research_packs_job_id"),
    )

    op.create_table(
        "research_claims",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("research_pack_id", sa.String(36), sa.ForeignKey("research_packs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("statement", sa.Text, nullable=False),
        sa.Column("claim_type", sa.String(32), nullable=False, server_default="fact"),
        sa.Column("support_status", sa.String(32), nullable=False, server_default="insufficient"),
        sa.Column("confidence", sa.Float, nullable=False, server_default="0"),
        sa.Column("sort_order", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_research_claims_confidence"),
    )

    op.create_table(
        "research_claim_evidences",
        sa.Column("claim_id", sa.String(36), sa.ForeignKey("research_claims.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("snapshot_id", sa.String(36), sa.ForeignKey("research_source_snapshots.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("evidence_excerpt", sa.Text, nullable=False),
        sa.Column("locator_json", sa.JSON, nullable=True),
        sa.Column("relevance_score", sa.Float, nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "scripts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="draft"),
        sa.Column("is_stale", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("stale_at", sa.DateTime, nullable=True),
        sa.Column("stale_reason", sa.Text, nullable=True),
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("research_pack_id", sa.String(36), sa.ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("estimated_duration_seconds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("words_per_minute_used", sa.Integer, nullable=False, server_default="150"),
        sa.Column("prompt_name", sa.String(128), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=True),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("input_hash", sa.String(64), nullable=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider_response_id", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("project_id", "version", name="uq_scripts_project_version"),
        sa.UniqueConstraint("job_id", name="uq_scripts_job_id"),
    )

    op.create_table(
        "script_sections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("script_id", sa.String(36), sa.ForeignKey("scripts.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("research_pack_id", sa.String(36), sa.ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("section_type", sa.String(64), nullable=False, server_default="body"),
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("narration", sa.Text, nullable=False, server_default=""),
        sa.Column("narrative_goal", sa.Text, nullable=True),
        sa.Column("word_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("estimated_duration_seconds", sa.Integer, nullable=False, server_default="0"),
        sa.Column("verification_status", sa.String(32), nullable=False, server_default="verified"),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("script_id", "position", name="uq_script_sections_script_position"),
    )

    op.create_table(
        "script_section_claims",
        sa.Column("section_id", sa.String(36), sa.ForeignKey("script_sections.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("claim_id", sa.String(36), sa.ForeignKey("research_claims.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "cost_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("operation", sa.String(64), nullable=False),
        sa.Column("input_tokens", sa.Integer, nullable=True),
        sa.Column("output_tokens", sa.Integer, nullable=True),
        sa.Column("cached_input_tokens", sa.Integer, nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("actual_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("pricing_snapshot_json", sa.JSON, nullable=True),
        sa.Column("provider_request_id", sa.String(128), nullable=True),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="1"),
        sa.Column("success", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("reservation_status", sa.String(32), nullable=False, server_default="reserved"),
        sa.Column("expires_at", sa.DateTime, nullable=True),
        sa.Column("related_type", sa.String(64), nullable=True),
        sa.Column("related_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_cost_events_project_created", "cost_events", ["project_id", "created_at"])

    op.create_table(
        "project_pipeline_state",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("current_approved_research_pack_id", sa.String(36), sa.ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("current_approved_script_id", sa.String(36), sa.ForeignKey("scripts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("working_research_pack_id", sa.String(36), sa.ForeignKey("research_packs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("working_script_id", sa.String(36), sa.ForeignKey("scripts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("project_pipeline_state")
    op.drop_index("ix_cost_events_project_created", table_name="cost_events")
    op.drop_table("cost_events")
    op.drop_table("script_section_claims")
    op.drop_table("script_sections")
    op.drop_table("scripts")
    op.drop_table("research_claim_evidences")
    op.drop_table("research_claims")
    op.drop_table("research_packs")
    op.drop_table("research_source_chunks")
    op.drop_table("research_source_snapshots")
    op.drop_table("research_sources")
