"""Marco 2 corrective: section regeneration verification gates."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.llm.schemas import SectionOutput
from src.models.research_source import ResearchSource
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from src.worker.handlers_script import handle_generate_script, handle_regenerate_section
from tests.conftest import make_fetched_source, prepare_running_job


async def _build_factual_script(
    client: AsyncClient,
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> tuple[str, str]:
    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/regen-verify",
        normalized_url="http://example.com/regen-verify",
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

    build_job, _ = await job_service.create_job(
        session,
        project_id,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, build_job)
    await handle_build_research_pack(session, build_job)

    packs = await client.get(f"/api/v1/projects/{project_id}/research-packs")
    pack_id = packs.json()[0]["id"]
    await client.post(
        f"/api/v1/projects/{project_id}/research-packs/{pack_id}/status",
        json={"status": "approved"},
    )

    script_job, _ = await job_service.create_job(
        session,
        project_id,
        job_type="generate_script",
    )
    await prepare_running_job(session, script_job)
    await handle_generate_script(session, script_job)

    scripts = await client.get(f"/api/v1/projects/{project_id}/scripts")
    script_id = scripts.json()[0]["id"]
    section_id = scripts.json()[0]["sections"][0]["id"]
    return script_id, section_id


@pytest.mark.asyncio
async def test_regenerate_with_invalid_claim_ids_marks_unverified(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Regen Invalid Claims", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    script_id, section_id = await _build_factual_script(client, session, pid, monkeypatch)

    from src.llm.base import LLMResult, LLMUsage
    from src.llm.base import LLMResult, LLMUsage
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def invalid_claims_generate(self, **kwargs):
        if kwargs.get("prompt_name") == "regenerate_section":
            return LLMResult(
                data=SectionOutput(
                    section_type="body",
                    title="Regenerated",
                    narration="Regenerated narration with invalid claim references.",
                    narrative_goal="Test invalid claims",
                    claim_ids=["00000000-0000-0000-0000-000000000001"],
                ),
                usage=LLMUsage(input_tokens=10, output_tokens=10, cached_input_tokens=0),
                estimated_cost_usd=0.0,
                actual_cost_usd=0.0,
                provider="fake",
                model="fake",
                response_id="fake-regen",
                request_metadata={},
            )
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", invalid_claims_generate)

    regen_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="regenerate_section",
        input_json={"script_id": script_id, "section_id": section_id},
    )
    await prepare_running_job(session, regen_job)
    await handle_regenerate_section(session, regen_job)

    script = await client.get(f"/api/v1/projects/{pid}/scripts/{script_id}")
    assert script.status_code == 200
    target = next(s for s in script.json()["sections"] if s["id"] == section_id)
    assert target["verification_status"] == "unverified"


@pytest.mark.asyncio
async def test_factual_approve_blocked_when_section_unverified(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Regen Approve Block", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    script_id, section_id = await _build_factual_script(client, session, pid, monkeypatch)

    from src.llm.base import LLMResult, LLMUsage
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def invalid_claims_generate(self, **kwargs):
        if kwargs.get("prompt_name") == "regenerate_section":
            from src.llm.base import LLMResult, LLMUsage

            return LLMResult(
                data=SectionOutput(
                    section_type="body",
                    title="Regenerated",
                    narration="Unverified regen narration.",
                    narrative_goal="Test",
                    claim_ids=["00000000-0000-0000-0000-000000000099"],
                ),
                usage=LLMUsage(input_tokens=10, output_tokens=10, cached_input_tokens=0),
                estimated_cost_usd=0.0,
                actual_cost_usd=0.0,
                provider="fake",
                model="fake",
                response_id="fake-regen",
                request_metadata={},
            )
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", invalid_claims_generate)

    regen_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="regenerate_section",
        input_json={"script_id": script_id, "section_id": section_id},
    )
    await prepare_running_job(session, regen_job)
    await handle_regenerate_section(session, regen_job)

    resp = await client.post(
        f"/api/v1/projects/{pid}/scripts/{script_id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "UNVERIFIED_SECTION"
