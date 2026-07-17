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
from ..llm.schemas import ScriptOutput, SectionOutput
from ..models.project import Project
from ..models.project_pipeline_state import ProjectPipelineState
from ..models.research_claim import ResearchClaim
from ..models.research_pack import ResearchPack
from ..models.script import Script
from ..models.script_section import ScriptSection, ScriptSectionClaim
from ..services import job_service
from ..services.cost_service import BudgetExceededError
from ..services.text_chunking import count_words, estimate_duration_seconds, wrap_untrusted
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
GENERATE_PROMPT = "generate_script"
REGENERATE_PROMPT = "regenerate_section"


async def handle_generate_script(session: AsyncSession, job) -> None:
    existing = await session.execute(select(Script).where(Script.job_id == job.id))
    existing_script = existing.scalar_one_or_none()
    if existing_script is not None:
        await job_service.complete_job(
            session,
            job.id,
            1,
            output_json={"script_id": existing_script.id},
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

        pack, pack_error = await _resolve_research_pack(session, project, job.input_json)
        if pack_error:
            await job_service.fail_job(session, job.id, seq, error_code="PACK_REQUIRED", error_message=pack_error)
            return

        claims: list[ResearchClaim] = []
        if pack is not None:
            claims_result = await session.execute(
                select(ResearchClaim)
                .where(ResearchClaim.research_pack_id == pack.id)
                .order_by(ResearchClaim.sort_order.asc())
            )
            claims = list(claims_result.scalars().all())

        user_payload = _build_generate_payload(project, pack, claims)
        user_content = wrap_untrusted(json.dumps(user_payload, ensure_ascii=False, indent=2))
        system_instructions = load_prompt(GENERATE_PROMPT, PROMPT_VERSION)

        await job_service.record_event_and_progress(
            session,
            job.id,
            seq,
            operation="generate_script",
            label="Generating script",
            progress_percent=40,
        )
        seq += 1

        try:
            result = await call_llm_budgeted(
                session,
                project=project,
                job=job,
                heartbeat=heartbeat,
                operation=GENERATE_PROMPT,
                llm=llm,
                prompt_name=GENERATE_PROMPT,
                prompt_version=PROMPT_VERSION,
                system_instructions=system_instructions,
                user_content=user_content,
                response_model=ScriptOutput,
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

        script = await _persist_script(
            session,
            job=job,
            project=project,
            pack=pack,
            script_output=result.data,
            claims=claims,
            provider=result.provider,
            model=result.model,
            provider_response_id=result.response_id,
            input_payload=user_payload,
        )

        state = await get_or_create_pipeline_state(session, job.project_id)
        state.working_script_id = script.id
        await session.commit()

    await job_service.complete_job(
        session,
        job.id,
        seq,
        output_json={"script_id": script.id},
    )


async def handle_regenerate_section(session: AsyncSession, job) -> None:
    input_json = job.input_json or {}
    script_id = input_json.get("script_id")
    section_id = input_json.get("section_id")
    if not script_id or not section_id:
        await job_service.fail_job(
            session,
            job.id,
            1,
            error_code="INVALID_INPUT",
            error_message="script_id and section_id are required",
        )
        return

    if job.output_json and job.output_json.get("section_id") == section_id:
        await job_service.complete_job(session, job.id, 1, output_json=job.output_json)
        return

    seq = 1
    llm = get_llm_provider()
    session_factory = database.get_session_factory()

    project = await session.get(Project, job.project_id)
    if project is None:
        await job_service.fail_job(
            session,
            job.id,
            seq,
            error_code="PROJECT_NOT_FOUND",
            error_message=f"Project not found: {job.project_id}",
        )
        return

    async with lease_heartbeat(session_factory, job.id) as heartbeat:
        try:
            await fail_if_llm_outcome_unknown(session, job, seq)
        except JobCancelledError:
            return

        await fail_if_cancelled(session, job, seq)
        await ensure_lease(session, job.id)

        script = await session.get(Script, script_id)
        if script is None or script.project_id != job.project_id:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="SCRIPT_NOT_FOUND",
                error_message=f"Script not found: {script_id}",
            )
            return

        original_section = await session.get(ScriptSection, section_id)
        if original_section is None or original_section.script_id != script.id:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="SECTION_NOT_FOUND",
                error_message=f"Section not found: {section_id}",
            )
            return

        if script.status == "approved":
            script, section_id = await _fork_script_draft(session, script, original_section.position)

        sections_result = await session.execute(
            select(ScriptSection)
            .where(ScriptSection.script_id == script.id)
            .order_by(ScriptSection.position.asc())
        )
        sections = list(sections_result.scalars().all())
        target = next((s for s in sections if s.id == section_id), None)
        if target is None:
            await job_service.fail_job(
                session,
                job.id,
                seq,
                error_code="SECTION_NOT_FOUND",
                error_message=f"Section not found after fork: {section_id}",
            )
            return

        pack = None
        if script.research_pack_id:
            pack = await session.get(ResearchPack, script.research_pack_id)

        claims: list[ResearchClaim] = []
        if pack is not None:
            claims_result = await session.execute(
                select(ResearchClaim)
                .where(ResearchClaim.research_pack_id == pack.id)
                .order_by(ResearchClaim.sort_order.asc())
            )
            claims = list(claims_result.scalars().all())

        context = _build_regenerate_payload(project, script, sections, target, claims)
        user_content = wrap_untrusted(json.dumps(context, ensure_ascii=False, indent=2))
        system_instructions = load_prompt(REGENERATE_PROMPT, PROMPT_VERSION)

        await job_service.record_event_and_progress(
            session,
            job.id,
            seq,
            operation="regenerate_section",
            label=f"Regenerating section {target.position + 1}",
            progress_percent=50,
        )
        seq += 1

        try:
            result = await call_llm_budgeted(
                session,
                project=project,
                job=job,
                heartbeat=heartbeat,
                operation=REGENERATE_PROMPT,
                llm=llm,
                prompt_name=REGENERATE_PROMPT,
                prompt_version=PROMPT_VERSION,
                system_instructions=system_instructions,
                user_content=user_content,
                response_model=SectionOutput,
                related_type="script_section",
                related_id=target.id,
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

        target.section_type = result.data.section_type
        target.title = result.data.title
        target.narration = result.data.narration
        target.narrative_goal = result.data.narrative_goal
        target.word_count = count_words(result.data.narration)
        target.estimated_duration_seconds = estimate_duration_seconds(
            target.word_count,
            script.words_per_minute_used,
        )

        await session.execute(
            ScriptSectionClaim.__table__.delete().where(ScriptSectionClaim.section_id == target.id)
        )

        supported_claim_ids = {
            claim.id for claim in claims if claim.support_status == "supported"
        }
        for claim_id in result.data.claim_ids:
            if claim_id in supported_claim_ids:
                session.add(ScriptSectionClaim(section_id=target.id, claim_id=claim_id))

        all_claim_ids_valid = (
            bool(result.data.claim_ids)
            and set(result.data.claim_ids).issubset(supported_claim_ids)
        )
        target.verification_status = "verified" if all_claim_ids_valid else "unverified"

        _recalculate_script_metrics(script, sections)
        state = await get_or_create_pipeline_state(session, job.project_id)
        state.working_script_id = script.id
        await session.commit()

    await job_service.complete_job(
        session,
        job.id,
        seq,
        output_json={"script_id": script.id, "section_id": target.id},
    )


async def _resolve_research_pack(
    session: AsyncSession,
    project: Project,
    input_json: dict | None = None,
) -> tuple[ResearchPack | None, str | None]:
    payload = input_json or {}
    state_result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project.id)
    )
    state = state_result.scalar_one_or_none()

    if project.content_mode == "factual":
        if state is None or not state.current_approved_research_pack_id:
            return None, "Factual content requires an approved research pack"
        pack = await session.get(ResearchPack, state.current_approved_research_pack_id)
        if pack is None:
            return None, "Approved research pack not found"
        if pack.status != "approved":
            return None, "Research pack is not approved"
        if pack.is_stale:
            return None, "Approved research pack is stale"
        return pack, None

    if project.content_mode == "commentary":
        explicit_pack_id = payload.get("research_pack_id")
        if explicit_pack_id:
            pack = await session.get(ResearchPack, explicit_pack_id)
            if pack is None or pack.project_id != project.id:
                return None, f"Research pack not found: {explicit_pack_id}"
            if pack.is_stale:
                return None, "Specified research pack is stale"
            return pack, None

        if state and state.current_approved_research_pack_id:
            pack = await session.get(ResearchPack, state.current_approved_research_pack_id)
            if pack is not None and not pack.is_stale:
                return pack, None
        return None, None

    return None, None


def _build_generate_payload(
    project: Project,
    pack: ResearchPack | None,
    claims: list[ResearchClaim],
) -> dict:
    return {
        "project": {
            "topic": project.topic,
            "content_mode": project.content_mode,
            "language": project.language,
            "target_duration_seconds": project.target_duration_seconds,
            "narrative_tone": project.narrative_tone,
            "target_audience": project.target_audience,
            "additional_instructions": project.additional_instructions,
        },
        "research_pack_id": pack.id if pack else None,
        "claims": [
            {
                "index": index,
                "statement": claim.statement,
                "claim_type": claim.claim_type,
                "support_status": claim.support_status,
                "confidence": claim.confidence,
            }
            for index, claim in enumerate(claims)
        ],
    }


def _build_regenerate_payload(
    project: Project | None,
    script: Script,
    sections: list[ScriptSection],
    target: ScriptSection,
    claims: list[ResearchClaim],
) -> dict:
    return {
        "project": {
            "topic": project.topic if project else "",
            "language": project.language if project else "pt-BR",
            "narrative_tone": project.narrative_tone if project else None,
        },
        "script": {"id": script.id, "title": script.title},
        "section_to_regenerate": {
            "id": target.id,
            "position": target.position,
            "section_type": target.section_type,
            "title": target.title,
            "narration": target.narration,
        },
        "surrounding_sections": [
            {
                "position": section.position,
                "section_type": section.section_type,
                "title": section.title,
                "narration": section.narration,
            }
            for section in sections
            if section.id != target.id
        ],
        "claims": [
            {"id": claim.id, "statement": claim.statement, "confidence": claim.confidence}
            for claim in claims
        ],
    }


async def _persist_script(
    session: AsyncSession,
    *,
    job,
    project: Project,
    pack: ResearchPack | None,
    script_output: ScriptOutput,
    claims: list[ResearchClaim],
    provider: str,
    model: str,
    provider_response_id: str | None,
    input_payload: dict,
) -> Script:
    for attempt in range(5):
        version = await allocate_next_version(session, Script, job.project_id)
        script = Script(
            id=str(uuid.uuid4()),
            project_id=job.project_id,
            version=version,
            status="draft",
            title=script_output.title,
            research_pack_id=pack.id if pack else None,
            words_per_minute_used=settings.words_per_minute,
            prompt_name=GENERATE_PROMPT,
            prompt_version=PROMPT_VERSION,
            provider=provider,
            model=model,
            input_hash=input_hash(input_payload),
            job_id=job.id,
            provider_response_id=provider_response_id,
        )
        session.add(script)
        try:
            await session.flush()
            break
        except IntegrityError:
            await session.rollback()
            if attempt >= 4:
                raise

    sections: list[ScriptSection] = []
    for position, section_data in enumerate(script_output.sections):
        word_count = count_words(section_data.narration)
        section = ScriptSection(
            id=str(uuid.uuid4()),
            script_id=script.id,
            project_id=job.project_id,
            research_pack_id=pack.id if pack else None,
            position=position,
            section_type=section_data.section_type,
            title=section_data.title,
            narration=section_data.narration,
            narrative_goal=section_data.narrative_goal,
            word_count=word_count,
            estimated_duration_seconds=estimate_duration_seconds(
                word_count,
                script.words_per_minute_used,
            ),
            verification_status="verified",
        )
        session.add(section)
        sections.append(section)

        for claim_index in section_data.claim_indices:
            if 0 <= claim_index < len(claims):
                session.add(
                    ScriptSectionClaim(section_id=section.id, claim_id=claims[claim_index].id)
                )

    _recalculate_script_metrics(script, sections)
    return script


async def _fork_script_draft(
    session: AsyncSession,
    approved_script: Script,
    target_position: int,
) -> tuple[Script, str]:
    sections_result = await session.execute(
        select(ScriptSection)
        .where(ScriptSection.script_id == approved_script.id)
        .order_by(ScriptSection.position.asc())
    )
    old_sections = list(sections_result.scalars().all())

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

    new_target_section_id = ""
    new_sections: list[ScriptSection] = []
    for old in old_sections:
        new_id = str(uuid.uuid4())
        if old.position == target_position:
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


def _recalculate_script_metrics(script: Script, sections: list[ScriptSection]) -> None:
    total_words = sum(section.word_count for section in sections)
    script.word_count = total_words
    script.estimated_duration_seconds = estimate_duration_seconds(
        total_words,
        script.words_per_minute_used,
    )
