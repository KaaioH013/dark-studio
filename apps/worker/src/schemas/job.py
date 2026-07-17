from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class JobCreate(BaseModel):
    job_type: Literal[
        "test_job",
        "extract_research_sources",
        "build_research_pack",
        "generate_script",
        "regenerate_section",
    ] = "test_job"
    idempotency_key: str | None = None
    correlation_id: str | None = None
    input_json: dict[str, Any] | None = None


class JobRead(BaseModel):
    id: str
    project_id: str
    job_type: str
    status: str
    idempotency_key: str
    correlation_id: str | None
    input_json: dict | None
    output_json: dict | None
    attempt: int
    progress_percent: int
    current_operation: str | None
    cancel_requested: bool
    retryable: bool
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    model_config = ConfigDict(from_attributes=True)


class JobCancelRequest(BaseModel):
    reason: str | None = None
