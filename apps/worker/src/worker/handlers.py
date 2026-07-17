import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from ..services import job_service
from .job_helpers import ensure_lease, fail_if_cancelled


async def handle_test_job(session: AsyncSession, job) -> None:
    """Simulates a test job with 3 steps over ~5 seconds."""
    seq = 1

    await fail_if_cancelled(session, job, seq)
    await ensure_lease(session, job.id)

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="init",
        label="Inicializando...",
        progress_percent=0,
    )
    seq += 1
    await asyncio.sleep(1)

    await fail_if_cancelled(session, job, seq)
    await ensure_lease(session, job.id)

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="step_1",
        label="Processando etapa 1",
        progress_percent=30,
    )
    seq += 1
    await asyncio.sleep(2)

    await fail_if_cancelled(session, job, seq)
    await ensure_lease(session, job.id)

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="step_2",
        label="Processando etapa 2",
        progress_percent=70,
    )
    seq += 1
    await asyncio.sleep(2)

    await job_service.complete_job(session, job.id, seq)
