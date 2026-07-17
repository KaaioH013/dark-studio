from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SourceCreate(BaseModel):
    urls: list[str] = Field(min_length=1)


class SnapshotSummary(BaseModel):
    status: str
    title: str | None
    content_hash: str | None
    content_preview: str | None


class SourceListItem(BaseModel):
    id: str
    project_id: str
    original_url: str
    normalized_url: str
    status: str
    duplicate_of_source_id: str | None
    latest_snapshot: SnapshotSummary | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SnapshotRead(BaseModel):
    id: str
    source_id: str
    version: int
    final_url: str | None
    captured_at: datetime
    http_status: int | None
    content_type: str | None
    title: str | None
    author: str | None
    publisher: str | None
    published_at: datetime | None
    content_hash: str | None
    extraction_status: str
    extraction_method: str | None
    extractor_version: str | None
    duplicate_of_snapshot_id: str | None
    error_code: str | None
    error_message: str | None
    content_preview: str | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class SnapshotContentRead(BaseModel):
    id: str
    source_id: str
    content_text: str | None


class SourceDetail(BaseModel):
    id: str
    project_id: str
    original_url: str
    normalized_url: str
    status: str
    duplicate_of_source_id: str | None
    latest_snapshot: SnapshotRead | None
    snapshots: list[SnapshotRead]
    created_at: datetime
    updated_at: datetime


class ChunkRead(BaseModel):
    id: str
    snapshot_id: str
    position: int
    content_text: str
    content_hash: str
    token_count: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ChunkPage(BaseModel):
    items: list[ChunkRead]
    total: int
    offset: int
    limit: int


class SourceStatusUpdate(BaseModel):
    status: Literal["approved", "rejected"]


class ClaimEvidenceRead(BaseModel):
    snapshot_id: str
    evidence_excerpt: str
    locator_json: dict[str, Any] | None
    relevance_score: float | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ClaimRead(BaseModel):
    id: str
    research_pack_id: str
    project_id: str
    statement: str
    claim_type: str
    support_status: str
    confidence: float
    sort_order: int
    evidences: list[ClaimEvidenceRead]
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ResearchPackRead(BaseModel):
    id: str
    project_id: str
    version: int
    status: str
    is_stale: bool
    stale_at: datetime | None
    stale_reason: str | None
    confidence: float | None
    unresolved_questions: dict | list | None
    prompt_name: str | None
    prompt_version: str | None
    provider: str | None
    model: str | None
    input_hash: str | None
    job_id: str | None
    provider_response_id: str | None
    claims: list[ClaimRead]
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ResearchPackStatusUpdate(BaseModel):
    status: Literal["approved", "rejected"]


class PipelineStateRead(BaseModel):
    project_id: str
    current_approved_research_pack_id: str | None
    current_approved_script_id: str | None
    working_research_pack_id: str | None
    working_script_id: str | None
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)
