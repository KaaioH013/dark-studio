from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ScriptSectionRead(BaseModel):
    id: str
    script_id: str
    project_id: str
    research_pack_id: str | None
    position: int
    section_type: str
    title: str | None
    narration: str
    narrative_goal: str | None
    word_count: int
    estimated_duration_seconds: int
    verification_status: str
    claim_ids: list[str]
    created_at: datetime
    updated_at: datetime


class ScriptRead(BaseModel):
    id: str
    project_id: str
    version: int
    status: str
    is_stale: bool
    stale_at: datetime | None
    stale_reason: str | None
    title: str | None
    research_pack_id: str | None
    word_count: int
    estimated_duration_seconds: int
    words_per_minute_used: int
    prompt_name: str | None
    prompt_version: str | None
    provider: str | None
    model: str | None
    input_hash: str | None
    job_id: str | None
    provider_response_id: str | None
    sections: list[ScriptSectionRead]
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ScriptSectionUpdate(BaseModel):
    title: str | None = None
    narration: str | None = None
    narrative_goal: str | None = None
    section_type: str | None = None
    claim_ids: list[str] | None = None


class ScriptStatusUpdate(BaseModel):
    status: Literal["approved", "rejected"]
