import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.research_source import ResearchSource
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from tests.conftest import make_fetched_source, prepare_running_job


async def _build_and_approve_pack(
    client: AsyncClient,
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> tuple[str, str]:
    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/stale-test",
        normalized_url="http://example.com/stale-test",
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

    approve = await client.post(
        f"/api/v1/projects/{project_id}/research-packs/{pack_id}/status",
        json={"status": "approved"},
    )
    assert approve.status_code == 200
    return pack_id, source.id


@pytest.mark.asyncio
async def test_approve_pack_sets_current_approved_pointer(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Stale Pointer", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    pack_id, _ = await _build_and_approve_pack(client, session, pid, monkeypatch)

    current = await client.get(f"/api/v1/projects/{pid}/research-packs/current-approved")
    assert current.status_code == 200
    assert current.json()["id"] == pack_id
    assert current.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_reject_source_marks_pack_stale_keeps_approved_status(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Source Reject Stale", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    pack_id, source_id = await _build_and_approve_pack(client, session, pid, monkeypatch)

    reject = await client.post(
        f"/api/v1/projects/{pid}/sources/{source_id}/status",
        json={"status": "rejected"},
    )
    assert reject.status_code == 200

    pack_resp = await client.get(f"/api/v1/projects/{pid}/research-packs/{pack_id}")
    pack = pack_resp.json()
    assert pack["status"] == "approved"
    assert pack["is_stale"] is True
    assert pack["stale_reason"]


@pytest.mark.asyncio
async def test_current_approved_never_points_to_draft(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Draft Pointer", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    approved_pack_id, source_id = await _build_and_approve_pack(client, session, pid, monkeypatch)

    build_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="build_research_pack",
        input_json={"pass": 2},
    )
    await prepare_running_job(session, build_job)
    await handle_build_research_pack(session, build_job)

    packs_before = await client.get(f"/api/v1/projects/{pid}/research-packs")
    assert packs_before.status_code == 200
    draft_packs = [p for p in packs_before.json() if p["status"] == "draft"]
    assert len(draft_packs) == 1
    working_pack_id = draft_packs[0]["id"]
    assert working_pack_id != approved_pack_id

    current = await client.get(f"/api/v1/projects/{pid}/research-packs/current-approved")
    assert current.status_code == 200
    assert current.json()["id"] == approved_pack_id
    assert current.json()["status"] == "approved"
    assert current.json()["id"] != working_pack_id

    approve_draft = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{working_pack_id}/status",
        json={"status": "approved"},
    )
    assert approve_draft.status_code == 200
    assert approve_draft.json()["id"] == working_pack_id
    assert approve_draft.json()["status"] == "approved"

    current_after = await client.get(f"/api/v1/projects/{pid}/research-packs/current-approved")
    assert current_after.status_code == 200
    assert current_after.json()["id"] == working_pack_id
    assert current_after.json()["id"] != approved_pack_id

    first_pack = await client.get(f"/api/v1/projects/{pid}/research-packs/{approved_pack_id}")
    assert first_pack.json()["status"] == "approved"
