from __future__ import annotations

import json
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .. import database
from ..llm.prompts import load_prompt
from ..llm.registry import get_llm_provider
from ..llm.schemas import ConsolidatePackOutput, SourceClaimsOutput
from ..models.project import Project
from ..models.research_claim import ResearchClaim
from ..models.research_claim_evidence import ResearchClaimEvidence
from ..models.research_pack import ResearchPack
from ..models.research_source import ResearchSource
from ..models.research_source_chunk import ResearchSourceChunk
from ..models.research_source_snapshot import ResearchSourceSnapshot
from ..research.chunk import Chunk, ContextBudgetExceeded, select_chunks_within_budget
from ..services import job_service
from ..services.cost_service import BudgetExceededError
from ..services.evidence_service import EvidenceError, resolve_chunk_id, validate_evidence
from ..services.text_chunking import wrap_untrusted
from ..services.versioning import allocate_next_version
from .errors import JobCancelledError, LeaseLostError
from .job_helpers import (
    call_llm_budgeted,
    ensure_lease,
    fail_if_cancelled,
    fail_if_llm_outcome_unknown,
    get_or_create_pipeline_state,
    input_hash,
)
from .lease_heartbeat import lease_heartbeat

PROMPT_VERSION = "v1"
EXTRACT_PROMPT = "extract_claims_from_source"
CONSOLIDATE_PROMPT = "consolidate_research_pack"


class EvidenceNotAnchoredError(Exception):
    error_code = "EVIDENCE_NOT_ANCHORED"


async def handle_build_research_pack(session: AsyncSession, job) -> None:
    existing = await session.execute(
        select(ResearchPack).where(ResearchPack.job_id == job.id)
    )
    existing_pack = existing.scalar_one_or_none()
    if existing_pack is not None:
        await job_service.complete_job(
            session,
            job.id,
            1,
            output_json={"research_pack_id": existing_pack.id},
        )
        return

    project = await session.get(Project, job.project_id)
    if project is None:
        await job_service.fail_job(
            session,
            job.id,
            1,
            error_code="PROJECT_NOT_FOUND",
            error_message=f"Project not found: {job.project_id}",
        )
        return

    seq = 1
    llm = get_llm_provider()
    session_factory = database.get_session_factory()

    async with lease_heartbeat(session_factory, job.id) as heartbeat:
        try:
            await fail_if_llm_outcome_unknown(session, job, seq)
        except JobCancelledError:
            return

        await fail_if_cancelled(session, job, seq)
        await ensure_lease(session, job.id)

        sources = await _approved_sources_with_ready_snapshots(session, job.project_id)
        if not sources:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="NO_SOURCES",
                error_message="No approved sources with ready snapshots available",
            )
            return

        unique_sources = [
            (source, snapshot)
            for source, snapshot in sources
            if not snapshot.duplicate_of_snapshot_id
        ]
        if not unique_sources:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="NO_UNIQUE_SOURCES",
                error_message="All ready snapshots were duplicates",
            )
            return

        try:
            selected_by_snapshot = await _select_chunks_for_job(session, unique_sources)
        except ContextBudgetExceeded as exc:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code=ContextBudgetExceeded.error_code,
                error_message=str(exc),
            )
            return

        per_source_outputs: list[SourceClaimsOutput] = []
        source_snapshot_ids: list[str] = []
        sources_to_extract = [
            (source, snapshot)
            for source, snapshot in unique_sources
            if selected_by_snapshot.get(snapshot.id)
        ]
        if not sources_to_extract:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="NO_UNIQUE_SOURCES",
                error_message="No sources with unique chunk content after deduplication",
            )
            return

        total = len(sources_to_extract)
        for index, (source, snapshot) in enumerate(sources_to_extract):
            await fail_if_cancelled(session, job, seq)
            await ensure_lease(session, job.id)

            await job_service.record_event_and_progress(
                session,
                job.id,
                seq,
                operation="extract_claims",
                label=f"Extracting claims {index + 1}/{total}",
                progress_percent=int((index / max(total, 1)) * 60),
                data={"source_id": source.id, "snapshot_id": snapshot.id},
            )
            seq += 1

            chunks = selected_by_snapshot.get(snapshot.id, [])
            user_content = _build_extract_user_content(source, snapshot, chunks)
            system_instructions = load_prompt(EXTRACT_PROMPT, PROMPT_VERSION)

            try:
                result = await call_llm_budgeted(
                    session,
                    project=project,
                    job=job,
                    heartbeat=heartbeat,
                    operation=EXTRACT_PROMPT,
                    llm=llm,
                    prompt_name=EXTRACT_PROMPT,
                    prompt_version=PROMPT_VERSION,
                    system_instructions=system_instructions,
                    user_content=user_content,
                    response_model=SourceClaimsOutput,
                    related_type="research_source_snapshot",
                    related_id=snapshot.id,
                    operation_index=index,
                )
            except BudgetExceededError:
                await job_service.fail_job(
                    session,
                    job.id,
                    seq,
                    error_code=BudgetExceededError.error_code,
                    error_message="Project cost budget exceeded",
                )
                return
            except (JobCancelledError, LeaseLostError):
                return

            per_source_outputs.append(result.data)
            source_snapshot_ids.append(snapshot.id)

        await fail_if_cancelled(session, job, seq)
        await ensure_lease(session, job.id)

        consolidate_input = {
            "sources": [
                {
                    "source_id": sources_to_extract[i][0].id,
                    "snapshot_id": source_snapshot_ids[i],
                    "claims": per_source_outputs[i].model_dump(),
                }
                for i in range(len(per_source_outputs))
            ]
        }
        consolidate_user = wrap_untrusted(json.dumps(consolidate_input, ensure_ascii=False, indent=2))
        consolidate_system = load_prompt(CONSOLIDATE_PROMPT, PROMPT_VERSION)

        try:
            consolidate_result = await call_llm_budgeted(
                session,
                project=project,
                job=job,
                heartbeat=heartbeat,
                operation=CONSOLIDATE_PROMPT,
                llm=llm,
                prompt_name=CONSOLIDATE_PROMPT,
                prompt_version=PROMPT_VERSION,
                system_instructions=consolidate_system,
                user_content=consolidate_user,
                response_model=ConsolidatePackOutput,
            )
        except BudgetExceededError:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code=BudgetExceededError.error_code,
                error_message="Project cost budget exceeded",
            )
            return
        except (JobCancelledError, LeaseLostError):
            return

        try:
            pack = await _persist_research_pack(
                session,
                job=job,
                consolidate=consolidate_result.data,
                per_source_outputs=per_source_outputs,
                source_snapshot_ids=source_snapshot_ids,
                provider=consolidate_result.provider,
                model=consolidate_result.model,
                provider_response_id=consolidate_result.response_id,
                input_payload=consolidate_input,
            )
        except EvidenceNotAnchoredError as exc:
            await session.rollback()
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code=exc.error_code,
                error_message=str(exc),
            )
            return

        state = await get_or_create_pipeline_state(session, job.project_id)
        state.working_research_pack_id = pack.id
        await session.commit()

    await job_service.complete_job(
        session,
        job.id,
        seq,
        output_json={"research_pack_id": pack.id},
    )


async def _approved_sources_with_ready_snapshots(
    session: AsyncSession,
    project_id: str,
) -> list[tuple[ResearchSource, ResearchSourceSnapshot]]:
    sources_result = await session.execute(
        select(ResearchSource).where(
            ResearchSource.project_id == project_id,
            ResearchSource.status == "approved",
        )
    )
    sources = list(sources_result.scalars().all())
    pairs: list[tuple[ResearchSource, ResearchSourceSnapshot]] = []

    for source in sources:
        if source.duplicate_of_source_id:
            continue
        snapshot_result = await session.execute(
            select(ResearchSourceSnapshot)
            .where(
                ResearchSourceSnapshot.source_id == source.id,
                ResearchSourceSnapshot.extraction_status == "ready",
            )
            .order_by(ResearchSourceSnapshot.version.desc())
            .limit(1)
        )
        snapshot = snapshot_result.scalar_one_or_none()
        if snapshot is not None:
            pairs.append((source, snapshot))
    return pairs


async def _load_snapshot_chunks(session: AsyncSession, snapshot_id: str) -> list[ResearchSourceChunk]:
    result = await session.execute(
        select(ResearchSourceChunk)
        .where(ResearchSourceChunk.snapshot_id == snapshot_id)
        .order_by(ResearchSourceChunk.position.asc())
    )
    return list(result.scalars().all())


def _db_chunks_to_research_chunks(
    source_id: str,
    db_chunks: list[ResearchSourceChunk],
) -> list[Chunk]:
    return [
        Chunk(
            position=chunk.position,
            content_text=chunk.content_text,
            content_hash=chunk.content_hash,
            token_count=chunk.token_count,
            source_id=source_id,
        )
        for chunk in db_chunks
    ]


def _limit_chunks_to_source_budget(chunks: list[Chunk], max_tokens: int) -> list[Chunk]:
    selected: list[Chunk] = []
    used = 0
    for chunk in sorted(chunks, key=lambda c: c.position):
        if used + chunk.token_count > max_tokens:
            break
        selected.append(chunk)
        used += chunk.token_count
    return selected


async def _select_chunks_for_job(
    session: AsyncSession,
    sources: list[tuple[ResearchSource, ResearchSourceSnapshot]],
) -> dict[str, list[ResearchSourceChunk]]:
    """Select chunks within context budget; deduplicate by content_hash across sources."""
    chunks_by_source: dict[str, list[Chunk]] = {}
    snapshot_by_source: dict[str, ResearchSourceSnapshot] = {}
    db_chunks_by_snapshot: dict[str, list[ResearchSourceChunk]] = {}

    ordered = sorted(sources, key=lambda pair: pair[0].id)
    seen_hashes: set[str] = set()

    for source, snapshot in ordered:
        db_chunks = await _load_snapshot_chunks(session, snapshot.id)
        if not db_chunks and snapshot.content_text:
            db_chunks = [
                ResearchSourceChunk(
                    id=str(uuid.uuid4()),
                    snapshot_id=snapshot.id,
                    position=0,
                    content_text=snapshot.content_text,
                    content_hash=snapshot.content_hash or "",
                    token_count=max(1, len(snapshot.content_text) // 4),
                )
            ]

        deduped_db: list[ResearchSourceChunk] = []
        research_chunks: list[Chunk] = []
        for chunk in db_chunks:
            if chunk.content_hash in seen_hashes:
                continue
            seen_hashes.add(chunk.content_hash)
            deduped_db.append(chunk)
            research_chunks.append(
                Chunk(
                    position=chunk.position,
                    content_text=chunk.content_text,
                    content_hash=chunk.content_hash,
                    token_count=chunk.token_count,
                    source_id=source.id,
                )
            )

        if settings.max_tokens_per_source:
            research_chunks = _limit_chunks_to_source_budget(
                research_chunks,
                settings.max_tokens_per_source,
            )
            allowed_positions = {c.position for c in research_chunks}
            deduped_db = [c for c in deduped_db if c.position in allowed_positions]

        if research_chunks:
            chunks_by_source[source.id] = research_chunks
            snapshot_by_source[source.id] = snapshot
            db_chunks_by_snapshot[snapshot.id] = deduped_db

    selected = select_chunks_within_budget(
        chunks_by_source,
        settings.max_context_tokens_per_job,
        max_chunks_per_source=settings.max_chunks_per_source,
        strict=True,
    )

    selected_by_snapshot: dict[str, list[ResearchSourceChunk]] = {}
    for chunk in selected:
        if chunk.source_id is None:
            continue
        snapshot = snapshot_by_source[chunk.source_id]
        for db_chunk in db_chunks_by_snapshot.get(snapshot.id, []):
            if db_chunk.position == chunk.position:
                selected_by_snapshot.setdefault(snapshot.id, []).append(db_chunk)
                break

    return selected_by_snapshot


def _build_extract_user_content(
    source: ResearchSource,
    snapshot: ResearchSourceSnapshot,
    chunks: list[ResearchSourceChunk],
) -> str:
    metadata = {
        "source_id": source.id,
        "snapshot_id": snapshot.id,
        "url": source.normalized_url or source.original_url,
        "title": snapshot.title,
    }
    chunk_payload = [
        {"position": chunk.position, "text": chunk.content_text}
        for chunk in chunks
    ]

    body = json.dumps(
        {"metadata": metadata, "chunks": chunk_payload},
        ensure_ascii=False,
        indent=2,
    )
    return wrap_untrusted(body)


async def _persist_research_pack(
    session: AsyncSession,
    *,
    job,
    consolidate: ConsolidatePackOutput,
    per_source_outputs: list[SourceClaimsOutput],
    source_snapshot_ids: list[str],
    provider: str,
    model: str,
    provider_response_id: str | None,
    input_payload: dict,
) -> ResearchPack:
    snapshot_id_set = set(source_snapshot_ids)
    snapshots: dict[str, ResearchSourceSnapshot] = {}
    for snapshot_id in source_snapshot_ids:
        snapshot = await session.get(ResearchSourceSnapshot, snapshot_id)
        if snapshot is not None:
            snapshots[snapshot_id] = snapshot

    for attempt in range(5):
        version = await allocate_next_version(session, ResearchPack, job.project_id)
        pack = ResearchPack(
            id=str(uuid.uuid4()),
            project_id=job.project_id,
            version=version,
            status="draft",
            confidence=consolidate.confidence,
            unresolved_questions=consolidate.unresolved_questions,
            prompt_name=CONSOLIDATE_PROMPT,
            prompt_version=PROMPT_VERSION,
            provider=provider,
            model=model,
            input_hash=input_hash(input_payload),
            job_id=job.id,
            provider_response_id=provider_response_id,
        )
        session.add(pack)
        try:
            await session.flush()
            break
        except IntegrityError:
            await session.rollback()
            if attempt >= 4:
                raise

    for sort_order, claim in enumerate(consolidate.claims):
        claim_id = str(uuid.uuid4())
        session.add(
            ResearchClaim(
                id=claim_id,
                research_pack_id=pack.id,
                project_id=job.project_id,
                statement=claim.statement,
                claim_type=claim.claim_type,
                support_status=claim.support_status,
                confidence=claim.confidence,
                sort_order=sort_order,
            )
        )

        anchored_count = 0
        for source_index in claim.source_indices:
            if source_index >= len(source_snapshot_ids):
                continue
            snapshot_id = source_snapshot_ids[source_index]
            if snapshot_id not in snapshot_id_set:
                continue

            source_output = per_source_outputs[source_index]
            for source_claim in source_output.claims:
                for evidence in source_claim.evidences:
                    excerpt = (evidence.evidence_excerpt or "").strip()
                    if not excerpt:
                        continue

                    snapshot = snapshots.get(snapshot_id)
                    if snapshot is None:
                        continue

                    chunk_id = await resolve_chunk_id(
                        session,
                        snapshot_id,
                        evidence.chunk_position,
                    )
                    try:
                        await validate_evidence(
                            session,
                            job.project_id,
                            pack.id,
                            snapshot_id,
                            excerpt,
                            chunk_id=chunk_id,
                        )
                    except EvidenceError:
                        continue

                    locator: dict = {"source_index": source_index}
                    if evidence.chunk_position is not None:
                        locator["chunk_position"] = evidence.chunk_position
                    if chunk_id is not None:
                        locator["chunk_id"] = chunk_id

                    session.add(
                        ResearchClaimEvidence(
                            claim_id=claim_id,
                            snapshot_id=snapshot_id,
                            evidence_excerpt=excerpt,
                            locator_json=locator,
                        )
                    )
                    anchored_count += 1

        if claim.support_status == "supported" and anchored_count == 0:
            raise EvidenceNotAnchoredError(
                f"Supported claim lacks anchored evidence: {claim.statement[:120]}"
            )

    supported_without_evidence = await session.execute(
        select(ResearchClaim)
        .where(
            ResearchClaim.research_pack_id == pack.id,
            ResearchClaim.support_status == "supported",
        )
    )
    for supported_claim in supported_without_evidence.scalars():
        evidence_count = await session.execute(
            select(ResearchClaimEvidence.claim_id).where(
                ResearchClaimEvidence.claim_id == supported_claim.id
            )
        )
        if evidence_count.first() is None:
            raise EvidenceNotAnchoredError(
                f"Supported claim missing anchored evidence after persist: {supported_claim.id}"
            )

    return pack
