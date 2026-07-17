"""Marco 2 corrective: stale approval gates and working-draft isolation."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.project_pipeline_state import ProjectPipelineState
from src.models.research_claim import ResearchClaim
from src.models.research_pack import ResearchPack
from src.models.script import Script
from src.services import job_service
from src.worker.handlers_script import handle_generate_script, _resolve_research_pack
from tests.conftest import make_fetched_source, prepare_running_job

DISTINCTIVE_CLAIM = "XYZZY_WORKING_DRAFT_ONLY_CLAIM_NOT_FOR_SCRIPT_GENERATION"


async def _build_approved_pack(
    client: AsyncClient,
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> str:
    from src.models.research_source import ResearchSource
    from src.worker.handlers_extract import handle_extract_research_sources
    from src.worker.handlers_research import handle_build_research_pack

    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/stale-gate",
        normalized_url="http://example.com/stale-gate",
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
    return pack_id


@pytest.mark.asyncio
async def test_approve_stale_pack_returns_422(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Stale Pack Gate", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    pack_id = await _build_approved_pack(client, session, pid, monkeypatch)

    build_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="build_research_pack",
        input_json={"pass": 2},
    )
    await prepare_running_job(session, build_job)
    from src.worker.handlers_research import handle_build_research_pack

    await handle_build_research_pack(session, build_job)

    packs = await client.get(f"/api/v1/projects/{pid}/research-packs")
    draft = next(p for p in packs.json() if p["status"] == "draft")

    pack_row = await session.get(ResearchPack, draft["id"])
    assert pack_row is not None
    pack_row.is_stale = True
    pack_row.stale_reason = "test stale"
    await session.commit()

    resp = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{draft['id']}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "PACK_STALE"


@pytest.mark.asyncio
async def test_approve_stale_script_returns_error(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    from src.models.research_source import ResearchSource
    from src.worker.handlers_extract import handle_extract_research_sources
    from src.worker.handlers_research import handle_build_research_pack

    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Stale Script Gate", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    await _build_approved_pack(client, session, pid, monkeypatch)

    script_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="generate_script",
    )
    await prepare_running_job(session, script_job)
    await handle_generate_script(session, script_job)

    scripts = await client.get(f"/api/v1/projects/{pid}/scripts")
    script_id = scripts.json()[0]["id"]

    script_row = await session.get(Script, script_id)
    assert script_row is not None
    script_row.is_stale = True
    script_row.stale_reason = "test stale script"
    await session.commit()

    resp = await client.post(
        f"/api/v1/projects/{pid}/scripts/{script_id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "SCRIPT_STALE"


@pytest.mark.asyncio
async def test_commentary_generate_does_not_use_working_draft_pack(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Working Draft Isolation", "content_mode": "commentary"},
    )
    pid = proj.json()["id"]

    working_pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=pid,
        version=1,
        status="draft",
        confidence=0.5,
    )
    session.add(working_pack)
    await session.flush()

    session.add(
        ResearchClaim(
            id=str(uuid.uuid4()),
            research_pack_id=working_pack.id,
            project_id=pid,
            statement=DISTINCTIVE_CLAIM,
            claim_type="fact",
            support_status="supported",
            confidence=0.9,
            sort_order=0,
        )
    )

    state_result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == pid)
    )
    state = state_result.scalar_one()
    state.working_research_pack_id = working_pack.id
    await session.commit()

    from src.models.project import Project

    project = await session.get(Project, pid)
    pack, pack_error = await _resolve_research_pack(session, project, {})
    assert pack is None
    assert pack_error is None

    captured_payloads: list[str] = []
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def capture_generate(self, **kwargs):
        if kwargs.get("prompt_name") == "generate_script":
            captured_payloads.append(kwargs.get("user_content", ""))
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", capture_generate)

    job, _ = await job_service.create_job(
        session,
        pid,
        job_type="generate_script",
    )
    await prepare_running_job(session, job)
    await handle_generate_script(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "completed"

    assert captured_payloads
    assert DISTINCTIVE_CLAIM not in captured_payloads[0]

    scripts = await client.get(f"/api/v1/projects/{pid}/scripts")
    script_body = scripts.json()[0]
    narration_blob = " ".join(s["narration"] for s in script_body["sections"])
    assert DISTINCTIVE_CLAIM not in narration_blob
