import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.research_source import ResearchSource
from src.models.script import Script
from src.models.script_section import ScriptSection
from src.services import job_service
from src.services.metrics_service import count_words
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from src.worker.handlers_script import handle_generate_script
from tests.conftest import make_fetched_source, prepare_running_job


async def _build_approved_script(
    client: AsyncClient,
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> tuple[str, str]:
    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/script-test",
        normalized_url="http://example.com/script-test",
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
    await client.post(
        f"/api/v1/projects/{project_id}/scripts/{script_id}/status",
        json={"status": "approved"},
    )
    return script_id, project_id


@pytest.mark.asyncio
async def test_edit_approved_script_forks_and_marks_section_unverified(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Script Fork", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    approved_script_id, _ = await _build_approved_script(client, session, pid, monkeypatch)
    approved = await client.get(f"/api/v1/projects/{pid}/scripts/{approved_script_id}")
    section_id = approved.json()["sections"][0]["id"]

    updated = await client.patch(
        f"/api/v1/projects/{pid}/scripts/{approved_script_id}/sections/{section_id}",
        json={"narration": "Edited narration with a different word count entirely."},
    )
    assert updated.status_code == 200
    data = updated.json()
    assert data["id"] != approved_script_id
    assert data["status"] == "draft"
    assert data["sections"][0]["verification_status"] == "unverified"


@pytest.mark.asyncio
async def test_cannot_approve_factual_with_unverified_section(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Unverified Block", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    approved_script_id, _ = await _build_approved_script(client, session, pid, monkeypatch)
    approved = await client.get(f"/api/v1/projects/{pid}/scripts/{approved_script_id}")
    section_id = approved.json()["sections"][0]["id"]

    fork = await client.patch(
        f"/api/v1/projects/{pid}/scripts/{approved_script_id}/sections/{section_id}",
        json={"narration": "Forked draft narration awaiting verification."},
    )
    draft_id = fork.json()["id"]

    resp = await client.post(
        f"/api/v1/projects/{pid}/scripts/{draft_id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "UNVERIFIED_SECTION"


@pytest.mark.asyncio
async def test_metrics_recalculated_from_narration_not_llm(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Metrics", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    approved_script_id, _ = await _build_approved_script(client, session, pid, monkeypatch)
    approved = await client.get(f"/api/v1/projects/{pid}/scripts/{approved_script_id}")
    section_id = approved.json()["sections"][0]["id"]

    custom_narration = "one two three four five six seven eight nine ten"
    expected_words = count_words(custom_narration)

    updated = await client.patch(
        f"/api/v1/projects/{pid}/scripts/{approved_script_id}/sections/{section_id}",
        json={"narration": custom_narration},
    )
    assert updated.status_code == 200
    section = updated.json()["sections"][0]
    assert section["word_count"] == expected_words
    assert section["word_count"] == 10

    script_row = await session.get(Script, updated.json()["id"])
    sections = await session.execute(
        select(ScriptSection).where(ScriptSection.script_id == updated.json()["id"])
    )
    total = sum(s.word_count for s in sections.scalars().all())
    assert script_row.word_count == total
