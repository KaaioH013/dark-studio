from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..models.project import Project
from ..models.project_pipeline_state import ProjectPipelineState
from ..models.research_claim import ResearchClaim
from ..models.research_claim_evidence import ResearchClaimEvidence
from ..models.research_pack import ResearchPack
from ..models.script import Script
from ..services.evidence_service import EvidenceError, validate_evidence


class ResearchServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _ensure_pipeline_state(session: AsyncSession, project_id: str) -> ProjectPipelineState:
    result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
    )
    state = result.scalar_one_or_none()
    if state is None:
        state = ProjectPipelineState(project_id=project_id)
        session.add(state)
        await session.flush()
    return state


def _pack_to_read(pack: ResearchPack, claims: list[ResearchClaim]) -> dict:
    claim_reads = []
    for claim in claims:
        evidences = [
            {
                "snapshot_id": ev.snapshot_id,
                "evidence_excerpt": ev.evidence_excerpt,
                "locator_json": ev.locator_json,
                "relevance_score": ev.relevance_score,
                "created_at": ev.created_at,
            }
            for ev in claim.evidences
        ]
        claim_reads.append(
            {
                "id": claim.id,
                "research_pack_id": claim.research_pack_id,
                "project_id": claim.project_id,
                "statement": claim.statement,
                "claim_type": claim.claim_type,
                "support_status": claim.support_status,
                "confidence": claim.confidence,
                "sort_order": claim.sort_order,
                "evidences": evidences,
                "created_at": claim.created_at,
            }
        )

    return {
        "id": pack.id,
        "project_id": pack.project_id,
        "version": pack.version,
        "status": pack.status,
        "is_stale": pack.is_stale,
        "stale_at": pack.stale_at,
        "stale_reason": pack.stale_reason,
        "confidence": pack.confidence,
        "unresolved_questions": pack.unresolved_questions,
        "prompt_name": pack.prompt_name,
        "prompt_version": pack.prompt_version,
        "provider": pack.provider,
        "model": pack.model,
        "input_hash": pack.input_hash,
        "job_id": pack.job_id,
        "provider_response_id": pack.provider_response_id,
        "claims": claim_reads,
        "created_at": pack.created_at,
        "updated_at": pack.updated_at,
    }


async def _load_pack_with_claims(
    session: AsyncSession,
    pack_id: str,
) -> tuple[ResearchPack | None, list[ResearchClaim]]:
    result = await session.execute(
        select(ResearchPack)
        .where(ResearchPack.id == pack_id)
        .options(selectinload(ResearchPack.claims).selectinload(ResearchClaim.evidences))
    )
    pack = result.scalar_one_or_none()
    if pack is None:
        return None, []
    claims = sorted(pack.claims, key=lambda c: c.sort_order)
    return pack, claims


async def list_packs(session: AsyncSession, project_id: str) -> list[dict]:
    result = await session.execute(
        select(ResearchPack)
        .where(ResearchPack.project_id == project_id)
        .order_by(ResearchPack.version.desc())
    )
    packs = list(result.scalars().all())
    items: list[dict] = []
    for pack in packs:
        _, claims = await _load_pack_with_claims(session, pack.id)
        items.append(_pack_to_read(pack, claims))
    return items


async def get_pack(session: AsyncSession, project_id: str, pack_id: str) -> dict | None:
    pack, claims = await _load_pack_with_claims(session, pack_id)
    if pack is None or pack.project_id != project_id:
        return None
    return _pack_to_read(pack, claims)


async def get_current_approved_pack(session: AsyncSession, project_id: str) -> dict | None:
    state_result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
    )
    state = state_result.scalar_one_or_none()
    if state is None or not state.current_approved_research_pack_id:
        return None
    return await get_pack(session, project_id, state.current_approved_research_pack_id)


async def mark_pack_stale(
    session: AsyncSession,
    project_id: str,
    pack_id: str,
    reason: str,
) -> None:
    pack = await session.get(ResearchPack, pack_id)
    if pack is None or pack.project_id != project_id:
        return
    pack.is_stale = True
    pack.stale_at = _now()
    pack.stale_reason = reason
    await session.flush()


async def mark_scripts_stale_for_pack(
    session: AsyncSession,
    project_id: str,
    pack_id: str,
    reason: str,
) -> None:
    result = await session.execute(
        select(Script).where(
            Script.project_id == project_id,
            Script.research_pack_id == pack_id,
            Script.status == "approved",
        )
    )
    for script in result.scalars().all():
        script.is_stale = True
        script.stale_at = _now()
        script.stale_reason = reason
    await session.flush()


async def update_pack_status(
    session: AsyncSession,
    project_id: str,
    pack_id: str,
    status: str,
) -> ResearchPack:
    pack, claims = await _load_pack_with_claims(session, pack_id)
    if pack is None or pack.project_id != project_id:
        raise ResearchServiceError("PACK_NOT_FOUND", "Research pack not found")

    if status == "approved":
        if pack.is_stale:
            raise ResearchServiceError(
                "PACK_STALE",
                "Cannot approve a stale research pack",
            )

        supported = [c for c in claims if c.support_status == "supported"]
        for claim in supported:
            if not claim.evidences:
                raise ResearchServiceError(
                    "EVIDENCE_NOT_ANCHORED",
                    f"Supported claim missing evidence: {claim.id}",
                )
            has_anchored = False
            for ev in claim.evidences:
                if not (ev.evidence_excerpt or "").strip():
                    raise ResearchServiceError(
                        "EMPTY_EVIDENCE_EXCERPT",
                        f"Evidence excerpt empty for claim: {claim.id}",
                    )
                chunk_id = None
                if ev.locator_json:
                    chunk_id = ev.locator_json.get("chunk_id")
                try:
                    await validate_evidence(
                        session,
                        project_id,
                        pack_id,
                        ev.snapshot_id,
                        ev.evidence_excerpt,
                        chunk_id=chunk_id,
                    )
                    has_anchored = True
                except EvidenceError as exc:
                    if exc.code == "EVIDENCE_NOT_ANCHORED":
                        continue
                    raise ResearchServiceError(exc.code, str(exc)) from exc
            if not has_anchored:
                raise ResearchServiceError(
                    "EVIDENCE_NOT_ANCHORED",
                    f"Supported claim lacks anchored evidence: {claim.id}",
                )

        project = await session.get(Project, project_id)
        if project and project.content_mode == "factual":
            if not supported:
                raise ResearchServiceError(
                    "NO_SUPPORTED_CLAIMS",
                    "Factual project requires at least one supported claim with evidence",
                )

        pack.status = "approved"
        state = await _ensure_pipeline_state(session, project_id)
        state.current_approved_research_pack_id = pack.id
    elif status == "rejected":
        pack.status = "rejected"
    else:
        raise ResearchServiceError("INVALID_STATUS", f"Invalid status: {status!r}")

    pack.updated_at = _now()
    await session.commit()
    await session.refresh(pack)
    return pack
