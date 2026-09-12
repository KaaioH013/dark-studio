import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from ..models.job import Job
from ..models.job_event import JobEvent


def _generate_idempotency_key(project_id: str, job_type: str, input_json: dict | None) -> str:
    payload = {
        "project_id": project_id,
        "job_type": job_type,
        "input_json": input_json or {},
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def create_job(
    session: AsyncSession,
    project_id: str,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
    input_json: dict | None = None,
    job_type: str = "test_job",
) -> tuple[Job, bool]:

    if idempotency_key is None:
        idempotency_key = _generate_idempotency_key(project_id, job_type, input_json)

    existing = await session.execute(
        select(Job).where(Job.idempotency_key == idempotency_key)
    )
    existing_job = existing.scalar_one_or_none()
    if existing_job is not None:
        return existing_job, False

    job = Job(
        id=str(uuid.uuid4()),
        project_id=project_id,
        job_type=job_type,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id,
        input_json=input_json,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    return job, True


async def get_job(session: AsyncSession, job_id: str) -> Job | None:
    result = await session.execute(select(Job).where(Job.id == job_id))
    return result.scalar_one_or_none()


async def cancel_job(session: AsyncSession, job_id: str) -> Job | None:
    job = await get_job(session, job_id)
    if job is None:
        return None
    job.cancel_requested = True
    await session.commit()
    await session.refresh(job)
    return job


async def claim_next_job(
    session: AsyncSession,
    worker_id: str,
    lease_seconds: int = 300,
    max_attempts: int = 3,
) -> Job | None:
    now = _now()

    result = await session.execute(
        select(Job)
        .where(
            Job.cancel_requested == False,
            Job.status.in_(["pending", "running"]),
        )
        .order_by(Job.created_at.asc())
    )
    candidates = result.scalars().all()

    for job in candidates:
        if job.status == "pending":
            if job.next_attempt_at is not None and job.next_attempt_at > now:
                continue
        elif job.status == "running":
            if job.lease_expires_at is None or job.lease_expires_at > now:
                continue
            if job.attempt >= max_attempts:
                continue

        lease_expires = now + timedelta(seconds=lease_seconds)

        if job.status == "pending":
            if job.attempt == 1 and job.started_at is None:
                job.started_at = now
        else:
            job.attempt = job.attempt + 1

        job.status = "running"
        job.locked_by = worker_id
        job.locked_at = now
        job.lease_expires_at = lease_expires

        await session.commit()
        await session.refresh(job)
        return job

    return None


async def mark_max_attempts_failed(session: AsyncSession, max_attempts: int = 3) -> int:
    now = _now()
    result = await session.execute(
        select(Job).where(
            Job.status == "running",
            Job.lease_expires_at.isnot(None),
            Job.lease_expires_at <= now,
            Job.attempt >= max_attempts,
        )
    )
    jobs = result.scalars().all()
    count = len(jobs)
    for job in jobs:
        job.status = "failed"
        job.error_code = "MAX_ATTEMPTS_EXCEEDED"
        job.error_message = f"Job exceeded maximum retry attempts ({job.attempt})"
        job.completed_at = now
    if count > 0:
        await session.commit()
    return count


async def record_event_and_progress(
    session: AsyncSession,
    job_id: str,
    sequence: int,
    operation: str,
    label: str,
    progress_percent: int | None = None,
    event_status: str = "running",
    data: dict | None = None,
) -> JobEvent:
    job_event = JobEvent(
        job_id=job_id,
        sequence=sequence,
        operation=operation,
        label=label,
        status=event_status,
        progress_percent=progress_percent,
        data=data,
    )
    session.add(job_event)

    job = await get_job(session, job_id)
    if job is not None:
        if progress_percent is not None:
            job.progress_percent = progress_percent
        if operation:
            job.current_operation = operation

    await session.commit()
    return job_event


async def complete_job(
    session: AsyncSession,
    job_id: str,
    sequence: int,
    data: dict | None = None,
) -> tuple[JobEvent, Job]:
    now = _now()

    job_event = JobEvent(
        job_id=job_id,
        sequence=sequence,
        operation="done",
        label="Concluido",
        status="completed",
        progress_percent=100,
        data=data,
    )
    session.add(job_event)

    job = await get_job(session, job_id)
    job.status = "completed"
    job.progress_percent = 100
    job.current_operation = None
    job.completed_at = now
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None

    await session.commit()
    job = await get_job(session, job_id)
    return job_event, job


async def fail_job(
    session: AsyncSession,
    job_id: str,
    sequence: int,
    error_code: str,
    error_message: str,
) -> tuple[JobEvent, Job]:
    now = _now()

    job_event = JobEvent(
        job_id=job_id,
        sequence=sequence,
        operation="failed",
        label=f"Falhou: {error_message}",
        status="failed",
        progress_percent=None,
        data={"error_code": error_code, "error_message": error_message},
    )
    session.add(job_event)

    job = await get_job(session, job_id)
    job.status = "failed"
    job.error_code = error_code
    job.error_message = error_message
    job.completed_at = now
    job.locked_by = None
    job.locked_at = None
    job.lease_expires_at = None

    await session.commit()
    job = await get_job(session, job_id)
    return job_event, job


async def get_job_events(
    session: AsyncSession,
    job_id: str,
    after_sequence: int = 0,
) -> list[JobEvent]:
    result = await session.execute(
        select(JobEvent)
        .where(JobEvent.job_id == job_id, JobEvent.sequence > after_sequence)
        .order_by(JobEvent.sequence.asc())
    )
    return list(result.scalars().all())
