"""Marco 2 corrective: evidence excerpt anchoring and validation."""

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
from src.services.evidence_service import EvidenceError, excerpt_in_text, validate_evidence
from src.worker.handlers_extract import handle_extract_research_sources
from tests.conftest import FAKE_ARTICLE_TEXT, make_fetched_source, prepare_running_job

REAL_EXCERPT = "comprehensive fake article used for Marco 2 pipeline tests"
INVENTED_EXCERPT = "This invented excerpt does not exist anywhere in the source corpus."


async def _extract_one_source(
    session: AsyncSession,
    project_id: str,
    monkeypatch,
) -> tuple[str, str]:
    from src.services import job_service

    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/evidence-test",
        normalized_url="http://example.com/evidence-test",
        url_hash=str(uuid.uuid4()),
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

    snapshot = await session.scalar(
        select(ResearchSourceSnapshot).where(ResearchSourceSnapshot.source_id == source.id)
    )
    assert snapshot is not None
    return source.id, snapshot.id


@pytest.mark.asyncio
async def test_approve_pack_accepts_real_excerpt_from_article(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Real Excerpt", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    _, snapshot_id = await _extract_one_source(session, pid, monkeypatch)

    pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=pid,
        version=1,
        status="draft",
        confidence=0.8,
    )
    session.add(pack)
    await session.flush()

    claim = ResearchClaim(
        id=str(uuid.uuid4()),
        research_pack_id=pack.id,
        project_id=pid,
        statement="The article discusses pipeline testing material.",
        claim_type="fact",
        support_status="supported",
        confidence=0.9,
        sort_order=0,
    )
    session.add(claim)
    await session.flush()

    session.add(
        ResearchClaimEvidence(
            claim_id=claim.id,
            snapshot_id=snapshot_id,
            evidence_excerpt=REAL_EXCERPT,
            locator_json={"chunk_position": 0},
        )
    )
    await session.commit()

    resp = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{pack.id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"


@pytest.mark.asyncio
async def test_approve_pack_rejects_invented_excerpt(
    client: AsyncClient,
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    proj = await client.post(
        "/api/v1/projects",
        json={"name": "Invented Excerpt", "content_mode": "factual"},
    )
    pid = proj.json()["id"]

    _, snapshot_id = await _extract_one_source(session, pid, monkeypatch)

    pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=pid,
        version=1,
        status="draft",
        confidence=0.8,
    )
    session.add(pack)
    await session.flush()

    claim = ResearchClaim(
        id=str(uuid.uuid4()),
        research_pack_id=pack.id,
        project_id=pid,
        statement="A claim backed by fabricated evidence.",
        claim_type="fact",
        support_status="supported",
        confidence=0.9,
        sort_order=0,
    )
    session.add(claim)
    await session.flush()

    session.add(
        ResearchClaimEvidence(
            claim_id=claim.id,
            snapshot_id=snapshot_id,
            evidence_excerpt=INVENTED_EXCERPT,
            locator_json={"chunk_position": 0},
        )
    )
    await session.commit()

    resp = await client.post(
        f"/api/v1/projects/{pid}/research-packs/{pack.id}/status",
        json={"status": "approved"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "EVIDENCE_NOT_ANCHORED"


def test_excerpt_in_text_does_not_fallback_to_statement():
    statement = "The source describes a notable event relevant to the project topic."
    assert statement not in FAKE_ARTICLE_TEXT
    assert excerpt_in_text(statement, FAKE_ARTICLE_TEXT) is False
    assert excerpt_in_text(REAL_EXCERPT, FAKE_ARTICLE_TEXT) is True


@pytest.mark.asyncio
async def test_validate_evidence_rejects_snapshot_from_other_project(session: AsyncSession):
    from src.models.project import Project

    project_a = Project(id=str(uuid.uuid4()), name="Project A", content_mode="factual")
    project_b = Project(id=str(uuid.uuid4()), name="Project B", content_mode="factual")
    session.add(project_a)
    session.add(project_b)
    await session.commit()

    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_a.id,
        original_url="http://example.com/cross-project",
        normalized_url="http://example.com/cross-project",
        url_hash=str(uuid.uuid4()),
        status="approved",
    )
    session.add(source)
    await session.flush()

    snapshot = ResearchSourceSnapshot(
        id=str(uuid.uuid4()),
        source_id=source.id,
        version=1,
        final_url=source.normalized_url,
        http_status=200,
        content_text=FAKE_ARTICLE_TEXT,
        content_hash="abc",
        extraction_status="ready",
    )
    session.add(snapshot)

    pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=project_b.id,
        version=1,
        status="draft",
        confidence=0.5,
    )
    session.add(pack)
    await session.commit()

    with pytest.raises(EvidenceError) as exc:
        await validate_evidence(
            session,
            project_b.id,
            pack.id,
            snapshot.id,
            REAL_EXCERPT,
        )
    assert exc.value.code == "SNAPSHOT_PROJECT_MISMATCH"


@pytest.mark.asyncio
async def test_duplicate_snapshot_content_not_double_extracted(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    """Two sources with identical content: duplicate snapshot flagged, one unique extract."""
    from src.models.project import Project
    from src.services import job_service
    from src.worker.handlers_research import handle_build_research_pack

    project = Project(id=str(uuid.uuid4()), name="Dup Snapshot", content_mode="factual")
    session.add(project)
    await session.commit()

    llm_calls = {"count": 0}
    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def tracked_generate(self, **kwargs):
        if kwargs.get("prompt_name") == "extract_claims_from_source":
            llm_calls["count"] += 1
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", tracked_generate)

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    sources = []
    for idx in range(2):
        source = ResearchSource(
            id=str(uuid.uuid4()),
            project_id=project.id,
            original_url=f"http://example.com/dup-{idx}",
            normalized_url=f"http://example.com/dup-{idx}",
            url_hash=str(uuid.uuid4()),
            status="candidate",
        )
        session.add(source)
        sources.append(source)
    await session.commit()

    extract_job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="extract_research_sources",
        input_json={"source_ids": [s.id for s in sources]},
    )
    await prepare_running_job(session, extract_job)
    await handle_extract_research_sources(session, extract_job)

    snapshots = await session.execute(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id.in_([s.id for s in sources])
        )
    )
    snap_rows = list(snapshots.scalars().all())
    assert len(snap_rows) == 2
    dup_flags = [s.duplicate_of_snapshot_id for s in snap_rows]
    assert any(d is not None for d in dup_flags)

    for source in sources:
        source.status = "approved"
    await session.commit()

    build_job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, build_job)
    await handle_build_research_pack(session, build_job)

    assert llm_calls["count"] == 1
