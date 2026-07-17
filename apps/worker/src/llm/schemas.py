from typing import Literal

from pydantic import BaseModel, Field


class ClaimEvidenceOutput(BaseModel):
    evidence_excerpt: str
    chunk_position: int | None = None


class ClaimOutput(BaseModel):
    statement: str
    claim_type: Literal["fact", "interpretation", "quote", "statistic", "other"] = "fact"
    support_status: Literal["supported", "partial", "insufficient", "contradicted"] = "insufficient"
    confidence: float = Field(ge=0.0, le=1.0)
    evidences: list[ClaimEvidenceOutput] = Field(default_factory=list)


class SourceClaimsOutput(BaseModel):
    claims: list[ClaimOutput] = Field(default_factory=list)


class ConsolidatedClaimOutput(BaseModel):
    statement: str
    claim_type: Literal["fact", "interpretation", "quote", "statistic", "other"] = "fact"
    support_status: Literal["supported", "partial", "insufficient", "contradicted"] = "insufficient"
    confidence: float = Field(ge=0.0, le=1.0)
    source_indices: list[int] = Field(default_factory=list)


class ConsolidatePackOutput(BaseModel):
    claims: list[ConsolidatedClaimOutput] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)


class ScriptSectionOutput(BaseModel):
    section_type: str
    title: str
    narration: str
    narrative_goal: str
    claim_indices: list[int] = Field(default_factory=list)


class ScriptOutput(BaseModel):
    title: str
    sections: list[ScriptSectionOutput] = Field(default_factory=list)


class SectionOutput(BaseModel):
    section_type: str
    title: str
    narration: str
    narrative_goal: str
    claim_ids: list[str] = Field(default_factory=list)
