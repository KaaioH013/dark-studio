"""Marco 2 corrective: context budget enforcement in research pack handler."""

import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.project import Project
from src.models.research_source import ResearchSource
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from tests.conftest import FAKE_ARTICLE_TEXT, make_fetched_source, prepare_running_job


async def _approved_source_with_huge_content(
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> None:
    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/huge-content",
        normalized_url="http://example.com/huge-content",
        url_hash=str(uuid.uuid4()),
        status="candidate",
    )
    session.add(source)
    await session.commit()

    huge_text = (FAKE_ARTICLE_TEXT + "\n\n") * 500

    async def fake_fetch(_url: str):
        return make_fetched_source(content_text=huge_text)

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        project_id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source.id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    source.status = "approved"
    await session.commit()


@pytest.mark.asyncio
async def test_strict_budget_exceeded_fails_job(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Strict Budget",
        content_mode="factual",
        max_cost_usd=100.0,
    )
    session.add(project)
    await session.commit()

    await _approved_source_with_huge_content(session, project.id, monkeypatch)

    monkeypatch.setattr(settings, "max_context_tokens_per_job", 50)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, job)
    await handle_build_research_pack(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "failed"
    assert refreshed.error_code == "CONTEXT_BUDGET_EXCEEDED"


@pytest.mark.asyncio
async def test_non_strict_budget_caps_chunks_sent_to_llm(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Capped Chunks",
        content_mode="factual",
        max_cost_usd=100.0,
    )
    session.add(project)
    await session.commit()

    await _approved_source_with_huge_content(session, project.id, monkeypatch)

    monkeypatch.setattr(settings, "max_context_tokens_per_job", 100_000)
    monkeypatch.setattr(settings, "max_chunks_per_source", 2)

    captured_user_contents: list[str] = []
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def capture_generate(self, **kwargs):
        if kwargs.get("prompt_name") == "extract_claims_from_source":
            captured_user_contents.append(kwargs.get("user_content", ""))
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", capture_generate)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, job)
    await handle_build_research_pack(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "completed"
    assert captured_user_contents
    combined = captured_user_contents[0]
    assert combined.count('"position"') <= 2
