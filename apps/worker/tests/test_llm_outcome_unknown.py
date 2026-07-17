"""Marco 2 corrective: block duplicate LLM calls after outcome_unknown."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.cost_event import CostEvent
from src.models.project import Project
from src.models.research_source import ResearchSource
from src.services import job_service
from src.worker.handlers_research import handle_build_research_pack
from tests.conftest import make_fetched_source, prepare_running_job


async def _approved_source(session: AsyncSession, project_id: str, monkeypatch) -> None:
    from src.worker.handlers_extract import handle_extract_research_sources

    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/outcome-unknown",
        normalized_url="http://example.com/outcome-unknown",
        url_hash=str(uuid.uuid4()),
        status="candidate",
    )
    session.add(source)
    await session.commit()

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    extract_job, _ = await job_service.create_job(
        session,
        project_id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source.id]},
    )
    await prepare_running_job(session, extract_job)
    await handle_extract_research_sources(session, extract_job)

    source.status = "approved"
    await session.commit()


@pytest.mark.asyncio
async def test_outcome_unknown_blocks_llm_and_fails_job(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Outcome Unknown",
        content_mode="factual",
        max_cost_usd=100.0,
    )
    session.add(project)
    await session.commit()

    await _approved_source(session, project.id, monkeypatch)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )

    session.add(
        CostEvent(
            id=str(uuid.uuid4()),
            project_id=project.id,
            job_id=job.id,
            provider="fake",
            model="fake",
            operation="extract_claims_from_source",
            estimated_cost_usd=Decimal("0.01"),
            reservation_status="outcome_unknown",
            error_code="LLM_OUTCOME_UNKNOWN",
            attempt=job.attempt,
        )
    )
    await session.commit()

    llm_calls = {"count": 0}
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def tracked_generate(self, **kwargs):
        llm_calls["count"] += 1
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", tracked_generate)

    await prepare_running_job(session, job)
    await handle_build_research_pack(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "failed"
    assert refreshed.error_code == "LLM_OUTCOME_UNKNOWN"
    assert llm_calls["count"] == 0
