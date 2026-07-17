import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config import settings
from src.models.project import Project
from src.models.research_pack import ResearchPack
from src.models.script import Script
from src.services import job_service
from src.worker.errors import LeaseLostError
from src.worker.handlers_research import handle_build_research_pack
from src.worker.handlers_script import handle_generate_script
from src.worker.job_helpers import ensure_lease
from tests.conftest import prepare_running_job


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.mark.asyncio
async def test_build_research_pack_resumes_when_pack_exists(
    session: AsyncSession,
    patch_session_factory,
):
    project = Project(id=str(uuid.uuid4()), name="Resume Pack", content_mode="factual")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )

    existing_pack = ResearchPack(
        id=str(uuid.uuid4()),
        project_id=project.id,
        version=1,
        status="draft",
        job_id=job.id,
    )
    session.add(existing_pack)
    await session.commit()

    await prepare_running_job(session, job)
    await handle_build_research_pack(session, job)

    refreshed_job = await job_service.get_job(session, job.id)
    assert refreshed_job.status == "completed"
    assert refreshed_job.output_json == {"research_pack_id": existing_pack.id}

    count = await session.scalar(
        select(func.count()).select_from(ResearchPack).where(ResearchPack.project_id == project.id)
    )
    assert count == 1


@pytest.mark.asyncio
async def test_generate_script_resumes_when_script_exists(
    session: AsyncSession,
    patch_session_factory,
):
    project = Project(id=str(uuid.uuid4()), name="Resume Script", content_mode="commentary")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="generate_script",
    )

    existing_script = Script(
        id=str(uuid.uuid4()),
        project_id=project.id,
        version=1,
        status="draft",
        job_id=job.id,
    )
    session.add(existing_script)
    await session.commit()

    await prepare_running_job(session, job)
    await handle_generate_script(session, job)

    refreshed_job = await job_service.get_job(session, job.id)
    assert refreshed_job.status == "completed"
    assert refreshed_job.output_json == {"script_id": existing_script.id}


@pytest.mark.asyncio
async def test_renew_lease_extends_expiry(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Lease Renew")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    worker = "lease-worker"
    job.status = "running"
    job.locked_by = worker
    job.lease_expires_at = _now() + timedelta(seconds=30)
    await session.commit()

    renewed = await job_service.renew_lease(session, job.id, worker, lease_seconds=600)
    assert renewed is True

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.lease_expires_at > _now() + timedelta(seconds=500)


@pytest.mark.asyncio
async def test_renew_lease_fails_when_not_owner(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Lease Owner")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    job.status = "running"
    job.locked_by = "owner-worker"
    job.lease_expires_at = _now() + timedelta(minutes=5)
    await session.commit()

    renewed = await job_service.renew_lease(session, job.id, "other-worker", lease_seconds=600)
    assert renewed is False


@pytest.mark.asyncio
async def test_assert_lease_owned(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Assert Lease")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    worker = settings.worker_id
    job.status = "running"
    job.locked_by = worker
    job.lease_expires_at = _now() + timedelta(minutes=10)
    await session.commit()

    assert await job_service.assert_lease_owned(session, job.id, worker) is True
    assert await job_service.assert_lease_owned(session, job.id, "other-worker") is False


@pytest.mark.asyncio
async def test_ensure_lease_raises_when_lost(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Lost Lease")
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(session, project.id)
    job.status = "running"
    job.locked_by = "someone-else"
    job.lease_expires_at = _now() + timedelta(minutes=5)
    await session.commit()

    with pytest.raises(LeaseLostError):
        await ensure_lease(session, job.id)
