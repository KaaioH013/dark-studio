import asyncio
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from httpx import AsyncClient

from src.services import job_service
from src.models.job import Job


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.mark.asyncio
async def test_claim_next_job_pending(session: AsyncSession):
    proj_id = "proj-1"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, is_new = await job_service.create_job(session, proj_id)
    assert is_new

    claimed = await job_service.claim_next_job(session, "test-worker", max_attempts=3)
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == "running"
    assert claimed.locked_by == "test-worker"
    assert claimed.attempt == 1
    assert claimed.started_at is not None


@pytest.mark.asyncio
async def test_claim_next_job_ignores_completed(session: AsyncSession):
    proj_id = "proj-2"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)
    await job_service.complete_job(session, job.id, 1)

    claimed = await job_service.claim_next_job(session, "test-worker")
    assert claimed is None


@pytest.mark.asyncio
async def test_claim_next_job_ignores_cancel_requested(session: AsyncSession):
    proj_id = "proj-3"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)
    job.cancel_requested = True
    await session.commit()

    claimed = await job_service.claim_next_job(session, "test-worker")
    assert claimed is None


@pytest.mark.asyncio
async def test_claim_lease_recovery_increments_attempt(session: AsyncSession):
    proj_id = "proj-4"
    from src.models.project import Project
    from datetime import datetime, timedelta
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)

    job.status = "running"
    job.locked_by = "old-worker"
    job.locked_at = _now()
    job.attempt = 2
    job.lease_expires_at = _now() - timedelta(seconds=10)
    job.started_at = _now() - timedelta(minutes=5)
    await session.commit()

    claimed = await job_service.claim_next_job(session, "new-worker", lease_seconds=300)
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.locked_by == "new-worker"
    assert claimed.attempt == 3
    assert claimed.started_at is not None


@pytest.mark.asyncio
async def test_claim_rejects_max_attempts(session: AsyncSession):
    proj_id = "proj-5"
    from src.models.project import Project
    from datetime import datetime, timedelta
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)
    job.status = "running"
    job.locked_by = "old-worker"
    job.attempt = 3
    job.lease_expires_at = _now() - timedelta(seconds=10)
    await session.commit()

    claimed = await job_service.claim_next_job(session, "new-worker", max_attempts=3)
    assert claimed is None


@pytest.mark.asyncio
async def test_mark_max_attempts_failed(session: AsyncSession):
    proj_id = "proj-6"
    from src.models.project import Project
    from datetime import datetime, timedelta
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)
    job.status = "running"
    job.locked_by = "old-worker"
    job.attempt = 3
    job.lease_expires_at = _now() - timedelta(seconds=10)
    await session.commit()

    count = await job_service.mark_max_attempts_failed(session, max_attempts=3)
    assert count >= 1

    result = await session.get(Job, job.id)
    assert result.status == "failed"
    assert result.error_code == "MAX_ATTEMPTS_EXCEEDED"
    assert result.completed_at is not None


@pytest.mark.asyncio
async def test_complete_job_atomic(session: AsyncSession):
    proj_id = "proj-7"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)

    await job_service.record_event_and_progress(session, job.id, 1, "init", "Inicio", 0)
    await job_service.record_event_and_progress(session, job.id, 2, "working", "Trabalhando", 50)
    event, updated_job = await job_service.complete_job(session, job.id, 3)

    events = await job_service.get_job_events(session, job.id)
    assert len(events) == 3
    assert events[2].sequence == 3

    result = await session.get(Job, job.id)
    assert result.status == "completed"
    assert result.progress_percent == 100


@pytest.mark.asyncio
async def test_fail_job_atomic(session: AsyncSession):
    proj_id = "proj-8"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)

    event, updated_job = await job_service.fail_job(
        session, job.id, 1, "TEST_ERROR", "Test failure"
    )

    events = await job_service.get_job_events(session, job.id)
    assert len(events) == 1

    result = await session.get(Job, job.id)
    assert result.status == "failed"
    assert result.error_code == "TEST_ERROR"
    assert result.completed_at is not None
