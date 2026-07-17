import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.research_claim import ResearchClaim
from src.models.research_claim_evidence import ResearchClaimEvidence
from src.models.research_pack import ResearchPack
from src.models.research_source import ResearchSource
from src.models.research_source_snapshot import ResearchSourceSnapshot
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from src.worker.handlers_research import handle_build_research_pack
from tests.conftest import make_fetched_source, prepare_running_job


async def _setup_approved_source(session: AsyncSession, project_id: str, monkeypatch) -> str:
    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/article",
        normalized_url="http://example.com/article",
        url_hash="abc123hash",
        status="candidate",
    )
    session.add(source)
    await session.commit()

    async def fake_fetch(_url: str):
        return make_fetched_source()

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
    return source.id


@pytest.mark.asyncio
async def test_approve_pack_succeeds_with_evidence(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Claims Pack", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    await _setup_approved_source(session, pid, monkeypatch)

    build_job, _ = await job_service.create_job(
        session,
        pid,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, build_job)
    await handle_build_research_pack(session, build_job)

    packs = await client.get(f"/api/v1/projects/{pid}/research-packs")
    pack_id = packs.json()[0]["id"]

    resp = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{pack_id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "approved"
    assert len(data["claims"]) >= 1
    for claim in data["claims"]:
        if claim["support_status"] == "supported":
            assert claim["evidences"]


@pytest.mark.asyncio
async def test_approve_pack_fails_without_evidence(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Missing Evidence", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    source_id = await _setup_approved_source(session, pid, monkeypatch)

    snapshot_result = await session.execute(
        select(ResearchSourceSnapshot).where(ResearchSourceSnapshot.source_id == source_id)
    )
    snapshot = snapshot_result.scalar_one()

    pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=pid,
        version=1,
        status="draft",
        confidence=0.5,
    )
    session.add(pack)
    await session.flush()

    claim = ResearchClaim(
        id=str(uuid.uuid4()),
        research_pack_id=pack.id,
        project_id=pid,
        statement="Unsupported claim without evidence excerpt.",
        claim_type="fact",
        support_status="supported",
        confidence=0.9,
        sort_order=0,
    )
    session.add(claim)
    await session.commit()

    resp = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{pack.id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "EVIDENCE_NOT_ANCHORED"

    # Sanity: snapshot exists but claim has no evidence rows
    assert snapshot.id
    evidence_count = await session.scalar(
        select(func.count())
        .select_from(ResearchClaimEvidence)
        .where(ResearchClaimEvidence.claim_id == claim.id)
    )
    assert evidence_count == 0
