"""Evidence excerpt anchoring against extracted source content."""

from __future__ import annotations

import unicodedata

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.research_pack import ResearchPack
from ..models.research_source import ResearchSource
from ..models.research_source_chunk import ResearchSourceChunk
from ..models.research_source_snapshot import ResearchSourceSnapshot


class EvidenceError(Exception):
    """Raised when evidence cannot be anchored to extracted content."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def normalize_evidence_text(text: str) -> str:
    """Normalize text for deterministic excerpt matching (NFKC + collapsed whitespace)."""
    normalized = unicodedata.normalize("NFKC", text or "")
    return " ".join(normalized.split())


def excerpt_in_text(excerpt: str, content: str) -> bool:
    """Return True when *excerpt* appears in *content* after normalization."""
    norm_excerpt = normalize_evidence_text(excerpt)
    if not norm_excerpt:
        return False
    norm_content = normalize_evidence_text(content)
    return norm_excerpt in norm_content


async def validate_evidence(
    session: AsyncSession,
    project_id: str,
    pack_id: str,
    snapshot_id: str,
    excerpt: str,
    chunk_id: str | None = None,
) -> None:
    """Validate that *excerpt* is anchored in *snapshot_id* content (and optional chunk).

    Raises :class:`EvidenceError` when validation fails.
    """
    if not (excerpt or "").strip():
        raise EvidenceError("EMPTY_EVIDENCE_EXCERPT", "Evidence excerpt is empty")

    pack = await session.get(ResearchPack, pack_id)
    if pack is None or pack.project_id != project_id:
        raise EvidenceError("PACK_NOT_FOUND", "Research pack not found for project")

    snapshot = await session.get(ResearchSourceSnapshot, snapshot_id)
    if snapshot is None:
        raise EvidenceError("SNAPSHOT_NOT_FOUND", "Snapshot not found")

    source = await session.get(ResearchSource, snapshot.source_id)
    if source is None or source.project_id != project_id:
        raise EvidenceError("SNAPSHOT_PROJECT_MISMATCH", "Snapshot does not belong to project")

    content_text = snapshot.content_text or ""
    if not excerpt_in_text(excerpt, content_text):
        raise EvidenceError("EVIDENCE_NOT_ANCHORED", "Evidence excerpt not found in snapshot content")

    if chunk_id is None:
        return

    chunk = await session.get(ResearchSourceChunk, chunk_id)
    if chunk is None:
        raise EvidenceError("CHUNK_NOT_FOUND", "Chunk not found")
    if chunk.snapshot_id != snapshot_id:
        raise EvidenceError("CHUNK_SNAPSHOT_MISMATCH", "Chunk does not belong to snapshot")
    if not excerpt_in_text(excerpt, chunk.content_text):
        raise EvidenceError("EVIDENCE_NOT_ANCHORED", "Evidence excerpt not found in chunk content")


async def resolve_chunk_id(
    session: AsyncSession,
    snapshot_id: str,
    chunk_position: int | None,
) -> str | None:
    """Resolve a chunk position to its database id for a snapshot."""
    if chunk_position is None:
        return None
    result = await session.execute(
        select(ResearchSourceChunk.id).where(
            ResearchSourceChunk.snapshot_id == snapshot_id,
            ResearchSourceChunk.position == chunk_position,
        )
    )
    return result.scalar_one_or_none()
