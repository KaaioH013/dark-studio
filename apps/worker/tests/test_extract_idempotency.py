"""Marco 2 corrective: extract job idempotency and snapshot versioning."""

import uuid

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.job_event import JobEvent
from src.models.research_source import ResearchSource
from src.models.research_source_snapshot import ResearchSourceSnapshot
from src.services import job_service
from src.worker.handlers_extract import handle_extract_research_sources
from tests.conftest import FAKE_ARTICLE_TEXT, make_fetched_source, prepare_running_job

SOURCE1_URL = "http://example.com/source-one"
SOURCE2_URL = "http://example.com/source-two"


async def _create_two_sources(session: AsyncSession, project_id: str) -> tuple[str, str]:
    source1 = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url=SOURCE1_URL,
        normalized_url=SOURCE1_URL,
        url_hash=str(uuid.uuid4()),
        status="candidate",
    )
    source2 = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url=SOURCE2_URL,
        normalized_url=SOURCE2_URL,
        url_hash=str(uuid.uuid4()),
        status="candidate",
    )
    session.add(source1)
    session.add(source2)
    await session.commit()
    return source1.id, source2.id


@pytest.mark.asyncio
async def test_partial_extract_first_snapshot_has_job_id_second_fetch_fails(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    from src.models.project import Project

    project = Project(id=str(uuid.uuid4()), name="Partial Extract", content_mode="factual")
    session.add(project)
    await session.commit()

    source1_id, source2_id = await _create_two_sources(session, project.id)

    async def fake_fetch(url: str):
        if url == SOURCE2_URL:
            raise RuntimeError("simulated fetch failure")
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source1_id, source2_id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "completed"
    assert source1_id in (refreshed.output_json or {}).get("completed_source_ids", [])
    assert source2_id not in (refreshed.output_json or {}).get("completed_source_ids", [])
    assert source2_id in (refreshed.output_json or {}).get("failed_sources", {})

    snapshot = await session.scalar(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source1_id,
            ResearchSourceSnapshot.extraction_job_id == job.id,
        )
    )
    assert snapshot is not None
    assert snapshot.extraction_job_id == job.id


@pytest.mark.asyncio
async def test_retry_same_job_skips_completed_source_fetch(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    from src.models.project import Project
    from src.worker.errors import LeaseLostError
    from src.worker import handlers_extract

    project = Project(id=str(uuid.uuid4()), name="Retry Extract", content_mode="factual")
    session.add(project)
    await session.commit()

    source1_id, source2_id = await _create_two_sources(session, project.id)
    fetch_calls: dict[str, int] = {"count": 0}

    async def fake_fetch(_url: str):
        fetch_calls["count"] += 1
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    checkpoint_saves = {"count": 0}
    original_save = handlers_extract._save_checkpoint

    async def save_and_crash(session, job, **kwargs):
        await original_save(session, job, **kwargs)
        checkpoint_saves["count"] += 1
        await session.commit()
        if checkpoint_saves["count"] == 1:
            raise LeaseLostError("simulated crash after source1 checkpoint")

    monkeypatch.setattr("src.worker.handlers_extract._save_checkpoint", save_and_crash)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source1_id, source2_id]},
    )
    await prepare_running_job(session, job)
    with pytest.raises(LeaseLostError):
        await handle_extract_research_sources(session, job)

    monkeypatch.setattr("src.worker.handlers_extract._save_checkpoint", original_save)

    first_snapshot = await session.scalar(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source1_id,
            ResearchSourceSnapshot.extraction_job_id == job.id,
        )
    )
    assert first_snapshot is not None
    assert fetch_calls["count"] == 1

    fetch_calls["count"] = 0
    await session.execute(delete(JobEvent).where(JobEvent.job_id == job.id))
    await session.commit()
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    assert fetch_calls["count"] == 1

    retry_snapshot = await session.scalar(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source1_id,
            ResearchSourceSnapshot.extraction_job_id == job.id,
        )
    )
    assert retry_snapshot is not None
    assert retry_snapshot.id == first_snapshot.id

    version_count = await session.scalar(
        select(func.count())
        .select_from(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source1_id)
    )
    assert version_count == 1


@pytest.mark.asyncio
async def test_new_reextract_job_creates_new_version(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    from src.models.project import Project

    project = Project(id=str(uuid.uuid4()), name="Reextract Version", content_mode="factual")
    session.add(project)
    await session.commit()

    source1_id, _ = await _create_two_sources(session, project.id)

    texts = [
        FAKE_ARTICLE_TEXT + " Version one content for reextract test.",
        FAKE_ARTICLE_TEXT + " Version two content for reextract test.",
    ]
    fetch_index = {"i": 0}

    async def fake_fetch(_url: str):
        idx = min(fetch_index["i"], len(texts) - 1)
        fetch_index["i"] += 1
        return make_fetched_source(content_text=texts[idx])

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    snapshot_ids: list[str] = []
    for run in range(2):
        job, _ = await job_service.create_job(
            session,
            project.id,
            job_type="extract_research_sources",
            input_json={"source_ids": [source1_id], "run": run},
        )
        await prepare_running_job(session, job)
        await handle_extract_research_sources(session, job)
        refreshed = await job_service.get_job(session, job.id)
        assert refreshed.status == "completed"
        snapshot_ids.extend((refreshed.output_json or {}).get("snapshot_ids", []))

    snapshots = await session.execute(
        select(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source1_id)
        .order_by(ResearchSourceSnapshot.version.asc())
    )
    rows = list(snapshots.scalars().all())
    assert len(rows) == 2
    assert rows[0].version == 1
    assert rows[1].version == 2
    assert rows[0].id != rows[1].id
    assert texts[0] in (rows[0].content_text or "")
    assert texts[1] in (rows[1].content_text or "")


@pytest.mark.asyncio
async def test_retry_after_transient_fetch_failure_no_duplicate_snapshot(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    from src.models.project import Project

    project = Project(id=str(uuid.uuid4()), name="Fetch Fail Retry", content_mode="factual")
    session.add(project)
    await session.commit()

    source1_id, source2_id = await _create_two_sources(session, project.id)
    fetch_calls: dict[str, int] = {SOURCE1_URL: 0, SOURCE2_URL: 0}
    fail_once = {"v": True}

    async def fake_fetch(url: str):
        fetch_calls[url] = fetch_calls.get(url, 0) + 1
        if url == SOURCE2_URL and fail_once["v"]:
            fail_once["v"] = False
            raise RuntimeError("transient")
        return make_fetched_source(content_text=FAKE_ARTICLE_TEXT + f" {url}")

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source1_id, source2_id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    first = await session.scalar(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source1_id,
            ResearchSourceSnapshot.extraction_job_id == job.id,
        )
    )
    assert first is not None
    assert fetch_calls[SOURCE1_URL] == 1
    assert fetch_calls[SOURCE2_URL] == 1

    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    assert fetch_calls[SOURCE1_URL] == 1
    assert fetch_calls[SOURCE2_URL] == 2
    versions = await session.scalar(
        select(func.count())
        .select_from(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source1_id)
    )
    assert versions == 1
    second = await session.scalar(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source2_id,
            ResearchSourceSnapshot.extraction_job_id == job.id,
        )
    )
    assert second is not None
