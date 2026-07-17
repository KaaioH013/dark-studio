import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.research_source_snapshot import ResearchSourceSnapshot
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from tests.conftest import FAKE_ARTICLE_TEXT, make_fetched_source, prepare_running_job

REEXTRACT_TEXT_V1 = FAKE_ARTICLE_TEXT + " Version one snapshot content stays immutable."
REEXTRACT_TEXT_V2 = (
    "Version two snapshot content is completely different and still long enough "
    "to pass minimum content validation for Marco 2 snapshot re-extraction tests."
)


@pytest.mark.asyncio
async def test_create_source_normalizes_url_without_dns(client: AsyncClient):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Snapshot Project", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    resp = await client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"urls": ["http://example.com/article"]},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert len(data) == 1
    assert data[0]["normalized_url"] == "http://example.com/article"
    assert data[0]["status"] == "candidate"


@pytest.mark.asyncio
async def test_reextract_creates_v2_v1_unchanged(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Reextract", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    sources = await client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"urls": ["http://example.com/article"]},
    )
    source_id = sources.json()[0]["id"]

    fetch_calls = {"count": 0}

    async def fake_fetch(_url: str):
        fetch_calls["count"] += 1
        if fetch_calls["count"] == 1:
            return make_fetched_source(content_text=REEXTRACT_TEXT_V1)
        return make_fetched_source(content_text=REEXTRACT_TEXT_V2)

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    for run in range(2):
        job, _ = await job_service.create_job(
            session,
            pid,
            job_type="extract_research_sources",
            input_json={"source_ids": [source_id], "run": run},
        )
        await prepare_running_job(session, job)
        await handle_extract_research_sources(session, job)

    snapshots = await client.get(f"/api/v1/projects/{pid}/sources/{source_id}/snapshots")
    assert snapshots.status_code == 200
    items = snapshots.json()
    assert len(items) == 2
    versions = {item["version"]: item for item in items}
    assert versions[1]["version"] == 1
    assert versions[2]["version"] == 2

    v1 = await session.get(ResearchSourceSnapshot, versions[1]["id"])
    v2 = await session.get(ResearchSourceSnapshot, versions[2]["id"])
    assert v1 is not None and v2 is not None
    assert REEXTRACT_TEXT_V1 in (v1.content_text or "")
    assert REEXTRACT_TEXT_V2 in (v2.content_text or "")
    assert v1.content_text != v2.content_text


@pytest.mark.asyncio
async def test_list_sources_excludes_full_content_text(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "List Sources", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    sources = await client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"urls": ["http://example.com/article"]},
    )
    source_id = sources.json()[0]["id"]

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        pid,
        job_type="extract_research_sources",
        input_json={"source_ids": [source_id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    listed = await client.get(f"/api/v1/projects/{pid}/sources")
    assert listed.status_code == 200
    payload = listed.json()
    assert len(payload) == 1
    item = payload[0]
    assert "content_text" not in item
    latest = item["latest_snapshot"]
    assert latest is not None
    assert "content_text" not in latest
    assert "content_preview" in latest
    assert len(latest["content_preview"]) <= settings.content_preview_chars


@pytest.mark.asyncio
async def test_content_endpoint_returns_full_text(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Content Endpoint", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    sources = await client.post(
        f"/api/v1/projects/{pid}/sources",
        json={"urls": ["http://example.com/article"]},
    )
    source_id = sources.json()[0]["id"]

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        pid,
        job_type="extract_research_sources",
        input_json={"source_ids": [source_id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    snap_result = await session.execute(
        select(ResearchSourceSnapshot).where(ResearchSourceSnapshot.source_id == source_id)
    )
    snapshot = snap_result.scalar_one()

    resp = await client.get(
        f"/api/v1/projects/{pid}/sources/{source_id}/snapshots/{snapshot.id}/content"
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["content_text"] == snapshot.content_text
    assert len(body["content_text"]) >= settings.min_source_content_chars
