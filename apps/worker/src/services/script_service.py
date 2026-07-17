from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..config import settings
from ..models.project import Project
from ..models.project_pipeline_state import ProjectPipelineState
from ..models.research_claim import ResearchClaim
from ..models.research_pack import ResearchPack
from ..models.script import Script
from ..models.script_section import ScriptSection, ScriptSectionClaim
from ..services.metrics_service import apply_section_metrics, estimate_duration_seconds
from ..services.versioning import allocate_next_version

OPTIONAL_SECTION_TYPES = frozenset({"outro"})
FACTUAL_CLAIM_SECTION_TYPES = frozenset({"body", "hook"})


class ScriptServiceError(Exception):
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


async def _load_script_with_sections(
    session: AsyncSession,
    script_id: str,
) -> tuple[Script | None, list[ScriptSection], dict[str, list[str]]]:
    result = await session.execute(
        select(Script)
        .where(Script.id == script_id)
        .options(
            selectinload(Script.sections).selectinload(ScriptSection.claim_links),
        )
    )
    script = result.scalar_one_or_none()
    if script is None:
        return None, [], {}

    sections = sorted(script.sections, key=lambda s: s.position)
    claim_ids_by_section: dict[str, list[str]] = {}
    for section in sections:
        claim_ids_by_section[section.id] = [link.claim_id for link in section.claim_links]
    return script, sections, claim_ids_by_section


def _script_to_read(
    script: Script,
    sections: list[ScriptSection],
    claim_ids_by_section: dict[str, list[str]],
) -> dict:
    section_reads = []
    for section in sections:
        section_reads.append(
            {
                "id": section.id,
                "script_id": section.script_id,
                "project_id": section.project_id,
                "research_pack_id": section.research_pack_id,
                "position": section.position,
                "section_type": section.section_type,
                "title": section.title,
                "narration": section.narration,
                "narrative_goal": section.narrative_goal,
                "word_count": section.word_count,
                "estimated_duration_seconds": section.estimated_duration_seconds,
                "verification_status": section.verification_status,
                "claim_ids": claim_ids_by_section.get(section.id, []),
                "created_at": section.created_at,
                "updated_at": section.updated_at,
            }
        )

    return {
        "id": script.id,
        "project_id": script.project_id,
        "version": script.version,
        "status": script.status,
        "is_stale": script.is_stale,
        "stale_at": script.stale_at,
        "stale_reason": script.stale_reason,
        "title": script.title,
        "research_pack_id": script.research_pack_id,
        "word_count": script.word_count,
        "estimated_duration_seconds": script.estimated_duration_seconds,
        "words_per_minute_used": script.words_per_minute_used,
        "prompt_name": script.prompt_name,
        "prompt_version": script.prompt_version,
        "provider": script.provider,
        "model": script.model,
        "input_hash": script.input_hash,
        "job_id": script.job_id,
        "provider_response_id": script.provider_response_id,
        "sections": section_reads,
        "created_at": script.created_at,
        "updated_at": script.updated_at,
    }


def _recalculate_script_metrics(script: Script, sections: list[ScriptSection]) -> None:
    total_words = sum(section.word_count for section in sections)
    script.word_count = total_words
    script.estimated_duration_seconds = estimate_duration_seconds(
        total_words,
        script.words_per_minute_used,
    )


async def list_scripts(session: AsyncSession, project_id: str) -> list[dict]:
    result = await session.execute(
        select(Script)
        .where(Script.project_id == project_id)
        .order_by(Script.version.desc())
    )
    scripts = list(result.scalars().all())
    items: list[dict] = []
    for script in scripts:
        _, sections, claim_map = await _load_script_with_sections(session, script.id)
        items.append(_script_to_read(script, sections, claim_map))
    return items


async def get_script(session: AsyncSession, project_id: str, script_id: str) -> dict | None:
    script, sections, claim_map = await _load_script_with_sections(session, script_id)
    if script is None or script.project_id != project_id:
        return None
    return _script_to_read(script, sections, claim_map)


async def get_current_approved(session: AsyncSession, project_id: str) -> dict | None:
    state_result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
    )
    state = state_result.scalar_one_or_none()
    if state is None or not state.current_approved_script_id:
        return None
    return await get_script(session, project_id, state.current_approved_script_id)


async def mark_script_stale(
    session: AsyncSession,
    project_id: str,
    script_id: str,
    reason: str,
) -> None:
    script = await session.get(Script, script_id)
    if script is None or script.project_id != project_id:
        return
    script.is_stale = True
    script.stale_at = _now()
    script.stale_reason = reason
    await session.flush()


async def _validate_claim_ids(
    session: AsyncSession,
    project_id: str,
    research_pack_id: str | None,
    claim_ids: list[str],
) -> None:
    if not claim_ids:
        return
    if research_pack_id is None:
        raise ScriptServiceError("NO_RESEARCH_PACK", "Script has no research pack for claims")

    result = await session.execute(
        select(ResearchClaim).where(
            ResearchClaim.id.in_(claim_ids),
            ResearchClaim.research_pack_id == research_pack_id,
            ResearchClaim.project_id == project_id,
        )
    )
    found = {c.id for c in result.scalars().all()}
    missing = set(claim_ids) - found
    if missing:
        raise ScriptServiceError(
            "INVALID_CLAIM_IDS",
            f"Claims not found in script research pack: {sorted(missing)}",
        )


async def _fork_script_draft(
    session: AsyncSession,
    approved_script: Script,
    target_section_id: str,
) -> tuple[Script, str]:
    sections_result = await session.execute(
        select(ScriptSection)
        .where(ScriptSection.script_id == approved_script.id)
        .order_by(ScriptSection.position.asc())
    )
    old_sections = list(sections_result.scalars().all())

    new_script: Script | None = None
    for attempt in range(5):
        version = await allocate_next_version(session, Script, approved_script.project_id)
        new_script = Script(
            id=str(uuid.uuid4()),
            project_id=approved_script.project_id,
            version=version,
            status="draft",
            title=approved_script.title,
            research_pack_id=approved_script.research_pack_id,
            words_per_minute_used=approved_script.words_per_minute_used,
            prompt_name=approved_script.prompt_name,
            prompt_version=approved_script.prompt_version,
            provider=approved_script.provider,
            model=approved_script.model,
        )
        session.add(new_script)
        try:
            await session.flush()
            break
        except IntegrityError:
            await session.rollback()
            if attempt >= 4:
                raise

    assert new_script is not None
    new_target_section_id = ""
    new_sections: list[ScriptSection] = []
    for old in old_sections:
        new_id = str(uuid.uuid4())
        if old.id == target_section_id:
            new_target_section_id = new_id
        section = ScriptSection(
            id=new_id,
            script_id=new_script.id,
            project_id=old.project_id,
            research_pack_id=old.research_pack_id,
            position=old.position,
            section_type=old.section_type,
            title=old.title,
            narration=old.narration,
            narrative_goal=old.narrative_goal,
            word_count=old.word_count,
            estimated_duration_seconds=old.estimated_duration_seconds,
            verification_status=old.verification_status,
        )
        session.add(section)
        new_sections.append(section)

        links = await session.execute(
            select(ScriptSectionClaim).where(ScriptSectionClaim.section_id == old.id)
        )
        for link in links.scalars().all():
            session.add(
                ScriptSectionClaim(
                    section_id=new_id,
                    claim_id=link.claim_id,
                )
            )

    _recalculate_script_metrics(new_script, new_sections)
    await session.flush()
    return new_script, new_target_section_id


async def update_section(
    session: AsyncSession,
    project_id: str,
    script_id: str,
    section_id: str,
    *,
    title: str | None = None,
    narration: str | None = None,
    narrative_goal: str | None = None,
    section_type: str | None = None,
    claim_ids: list[str] | None = None,
) -> dict:
    script, sections, _ = await _load_script_with_sections(session, script_id)
    if script is None or script.project_id != project_id:
        raise ScriptServiceError("SCRIPT_NOT_FOUND", "Script not found")

    target = next((s for s in sections if s.id == section_id), None)
    if target is None:
        raise ScriptServiceError("SECTION_NOT_FOUND", "Section not found")

    if script.status == "approved":
        script, new_section_id = await _fork_script_draft(session, script, section_id)
        sections_result = await session.execute(
            select(ScriptSection)
            .where(ScriptSection.script_id == script.id)
            .order_by(ScriptSection.position.asc())
        )
        sections = list(sections_result.scalars().all())
        target = next((s for s in sections if s.id == new_section_id), None)
        if target is None:
            raise ScriptServiceError("SECTION_NOT_FOUND", "Section not found after fork")
        section_id = new_section_id

        state = await _ensure_pipeline_state(session, project_id)
        state.working_script_id = script.id

    if title is not None:
        target.title = title
    if narration is not None:
        target.narration = narration
    if narrative_goal is not None:
        target.narrative_goal = narrative_goal
    if section_type is not None:
        target.section_type = section_type

    if claim_ids is not None:
        await _validate_claim_ids(session, project_id, script.research_pack_id, claim_ids)
        await session.execute(
            ScriptSectionClaim.__table__.delete().where(ScriptSectionClaim.section_id == target.id)
        )
        for cid in claim_ids:
            session.add(ScriptSectionClaim(section_id=target.id, claim_id=cid))

    target.verification_status = "unverified"
    apply_section_metrics(target, script.words_per_minute_used)
    _recalculate_script_metrics(script, sections)
    script.updated_at = _now()
    target.updated_at = _now()

    await session.commit()

    _, sections, claim_map = await _load_script_with_sections(session, script.id)
    refreshed = await session.get(Script, script.id)
    assert refreshed is not None
    return _script_to_read(refreshed, sections, claim_map)


async def _load_claims_map(
    session: AsyncSession,
    research_pack_id: str | None,
) -> dict[str, ResearchClaim]:
    if research_pack_id is None:
        return {}
    result = await session.execute(
        select(ResearchClaim).where(ResearchClaim.research_pack_id == research_pack_id)
    )
    return {c.id: c for c in result.scalars().all()}


async def update_script_status(
    session: AsyncSession,
    project_id: str,
    script_id: str,
    status: str,
) -> Script:
    script, sections, claim_map = await _load_script_with_sections(session, script_id)
    if script is None or script.project_id != project_id:
        raise ScriptServiceError("SCRIPT_NOT_FOUND", "Script not found")

    if status == "approved":
        if script.is_stale:
            raise ScriptServiceError(
                "SCRIPT_STALE",
                "Cannot approve a stale script",
            )

        if script.research_pack_id:
            pack = await session.get(ResearchPack, script.research_pack_id)
            if pack is not None and pack.is_stale:
                raise ScriptServiceError(
                    "PACK_STALE",
                    "Cannot approve script while research pack is stale",
                )

        project = await session.get(Project, project_id)
        claims_by_id = await _load_claims_map(session, script.research_pack_id)

        if project and project.content_mode == "factual":
            for section in sections:
                if section.section_type in OPTIONAL_SECTION_TYPES:
                    continue
                if section.verification_status == "unverified":
                    raise ScriptServiceError(
                        "UNVERIFIED_SECTION",
                        f"Section {section.id} is unverified",
                    )
                if section.section_type in FACTUAL_CLAIM_SECTION_TYPES or section.claim_links:
                    section_claim_ids = claim_map.get(section.id, [])
                    if section.section_type in FACTUAL_CLAIM_SECTION_TYPES and not section_claim_ids:
                        raise ScriptServiceError(
                            "MISSING_CLAIMS",
                            f"Section {section.id} requires claim references",
                        )
                    for cid in section_claim_ids:
                        claim = claims_by_id.get(cid)
                        if claim is None:
                            raise ScriptServiceError(
                                "INVALID_CLAIM",
                                f"Claim {cid} not found",
                            )
                        if claim.support_status != "supported":
                            raise ScriptServiceError(
                                "UNSUPPORTED_CLAIM",
                                f"Section uses non-supported claim: {cid}",
                            )

        script.status = "approved"
        state = await _ensure_pipeline_state(session, project_id)
        state.current_approved_script_id = script.id
    elif status == "rejected":
        script.status = "rejected"
    else:
        raise ScriptServiceError("INVALID_STATUS", f"Invalid status: {status!r}")

    script.updated_at = _now()
    await session.commit()
    await session.refresh(script)
    return script
