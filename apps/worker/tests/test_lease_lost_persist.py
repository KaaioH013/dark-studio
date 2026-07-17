"""Marco 2 corrective: lease loss detection and guarded persistence."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.project import Project
from src.models.research_pack import ResearchPack
from src.services import job_service
from src.worker.errors import LeaseLostError
from src.worker.job_helpers import ensure_lease, persist_guarded
from src.worker.lease_heartbeat import LeaseHeartbeat


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class _FakeSessionFactory:
    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *args):
        return False


@pytest.mark.asyncio
async def test_heartbeat_marks_lost_when_renew_returns_false(session: AsyncSession, monkeypatch):
    project = Project(id=str(uuid.uuid4()), name="Heartbeat Lost")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    worker = "heartbeat-worker"
    job.status = "running"
    job.locked_by = worker
    job.lease_expires_at = _now() + timedelta(minutes=5)
    await session.commit()

    monkeypatch.setattr(
        "src.worker.lease_heartbeat.job_service.renew_lease",
        AsyncMock(return_value=False),
    )
    monkeypatch.setattr(settings, "worker_lease_heartbeat_interval", 0.01)

    factory = _FakeSessionFactory(session)
    heartbeat = LeaseHeartbeat(factory, job.id, worker, lease_seconds=600)
    await heartbeat.start()
    try:
        for _ in range(50):
            if heartbeat.is_lost:
                break
            await asyncio.sleep(0.02)
        assert heartbeat.is_lost is True
    finally:
        await heartbeat.stop()


@pytest.mark.asyncio
async def test_persist_guarded_raises_after_lease_lost(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Persist Guard")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    job.status = "running"
    job.locked_by = "other-worker"
    job.lease_expires_at = _now() + timedelta(minutes=5)
    await session.commit()

    count_before = len(
        list((await session.execute(select(ResearchPack))).scalars().all())
    )

    class LostHeartbeat:
        is_lost = True

        async def check_owned(self):
            raise LeaseLostError("lease lost")

    with pytest.raises(LeaseLostError):
        await persist_guarded(
            session,
            job.id,
            LostHeartbeat(),
            mutate_fn=_noop_mutate,
        )

    count_after = len(list((await session.execute(select(ResearchPack))).scalars().all()))
    assert count_after == count_before


async def _noop_mutate():
    pass


@pytest.mark.asyncio
async def test_ensure_lease_raises_when_not_owner(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Ensure Lease Lost")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    job.status = "running"
    job.locked_by = "someone-else"
    job.lease_expires_at = _now() + timedelta(minutes=5)
    await session.commit()

    with pytest.raises(LeaseLostError):
        await ensure_lease(session, job.id)
