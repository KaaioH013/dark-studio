import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from src.worker.handlers_script import handle_generate_script
from tests.conftest import make_fetched_source, prepare_running_job


@pytest.mark.asyncio
async def test_marco2_end_to_end_flow(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Marco2 Flow", "topic": "Testing", "content_mode": "factual"},
    )
    assert proj.status_code == 201
    pid = proj.json()["id"]

    sources_resp = await client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"urls": ["http://example.com/a"]},
    )
    assert sources_resp.status_code == 201
    source_id = sources_resp.json()[0]["id"]

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    extract_resp = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={
            "job_type": "extract_research_sources",
            "input_json": {"source_ids": [source_id]},
        },
    )
    assert extract_resp.status_code == 202
    extract_job_id = extract_resp.json()["id"]

    extract_job = await job_service.get_job(session, extract_job_id)
    await prepare_running_job(session, extract_job)
    await handle_extract_research_sources(session, extract_job)

    approve_source = await client.post(
        f"/api/v1/projects/{pid}/sources/{source_id}/status",
        json={"status": "approved"},
    )
    assert approve_source.status_code == 200

    build_resp = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={"job_type": "build_research_pack"},
    )
    assert build_resp.status_code == 202
    build_job = await job_service.get_job(session, build_resp.json()["id"])
    await prepare_running_job(session, build_job)
    await handle_build_research_pack(session, build_job)

    packs = await client.get(f"/api/v1/projects/{pid}/research-packs")
    pack_id = packs.json()[0]["id"]

    approve_pack = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{pack_id}/status",
        json={"status": "approved"},
    )
    assert approve_pack.status_code == 200

    script_resp = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={"job_type": "generate_script"},
    )
    assert script_resp.status_code == 202
    script_job = await job_service.get_job(session, script_resp.json()["id"])
    await prepare_running_job(session, script_job)
    await handle_generate_script(session, script_job)

    scripts = await client.get(f"/api/v1/projects/{pid}/scripts")
    script_id = scripts.json()[0]["id"]

    approve_script = await client.post(
        f"/api/v1/projects/{pid}/scripts/{script_id}/status",
        json={"status": "approved"},
    )
    assert approve_script.status_code == 200

    current_pack = await client.get(f"/api/v1/projects/{pid}/research-packs/current-approved")
    assert current_pack.status_code == 200
    assert current_pack.json()["id"] == pack_id

    current_script = await client.get(f"/api/v1/projects/{pid}/scripts/current-approved")
    assert current_script.status_code == 200
    assert current_script.json()["id"] == script_id


@pytest.mark.asyncio
async def test_job_create_returns_202_then_200_on_repeat(client: AsyncClient):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Job Status Codes", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    body = {
        "job_type": "build_research_pack",
        "input_json": {"marker": "marco2"},
    }
    first = await client.post(f"/api/v1/projects/{pid}/jobs", json=body)
    assert first.status_code == 202
    job_id = first.json()["id"]
    idempotency_key = first.json()["idempotency_key"]

    second = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={**body, "idempotency_key": idempotency_key},
    )
    assert second.status_code == 200
    assert second.json()["id"] == job_id

    extract_first = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={
            "job_type": "extract_research_sources",
            "input_json": {"source_ids": ["abc"]},
        },
    )
    assert extract_first.status_code == 202

    extract_second = await client.post(
        f"/api/v1/projects/{pid}/jobs",
        json={
            "job_type": "extract_research_sources",
            "input_json": {"source_ids": ["abc"]},
        },
    )
    assert extract_second.status_code == 200
