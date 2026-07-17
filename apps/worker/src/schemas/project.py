from decimal import Decimal
from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal, Optional


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    topic: str = ""
    content_mode: Literal["factual", "fictional", "commentary"] = "commentary"
    language: str = "pt-BR"
    target_duration_seconds: int | None = None
    aspect_ratio: str = "16:9"
    narrative_tone: str | None = None
    visual_style: str | None = None
    target_audience: str | None = None
    additional_instructions: str | None = None
    max_cost_usd: Decimal | None = Field(default=None, ge=0, decimal_places=4)


class ProjectUpdate(BaseModel):
    name: str | None = None
    topic: str | None = None
    content_mode: Literal["factual", "fictional", "commentary"] | None = None
    language: str | None = None
    target_duration_seconds: int | None = None
    aspect_ratio: str | None = None
    narrative_tone: str | None = None
    visual_style: str | None = None
    target_audience: str | None = None
    additional_instructions: str | None = None
    max_cost_usd: Decimal | None = Field(default=None, ge=0, decimal_places=4)
    status: str | None = None
    current_stage: str | None = None


class ProjectRead(BaseModel):
    id: str
    name: str
    topic: str
    content_mode: str
    language: str
    target_duration_seconds: int | None
    aspect_ratio: str
    narrative_tone: str | None
    visual_style: str | None
    target_audience: str | None
    additional_instructions: str | None
    max_cost_usd: Decimal | None
    status: str
    current_stage: str | None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)
