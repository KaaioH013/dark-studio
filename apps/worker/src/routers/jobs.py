import asyncio
import json
from datetime import datetime, timezone
from typing import AsyncGenerator
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..database import get_session
from ..schemas.job import JobCreate, JobRead, JobCancelRequest
from ..services import job_service

router = APIRouter(tags=["jobs"])


def _canonical_json(value: dict | None) -> str:
    return json.dumps(value or {}, sort_keys=True, separators=(",", ":"))


@router.post("/api/v1/projects/{project_id}/jobs")
async def create_job(
    project_id: str,
    body: JobCreate,
    session: AsyncSession = Depends(get_session),
):
    try:
        job, is_new = await job_service.create_job(
            session,
            project_id=project_id,
            job_type=body.job_type,
            idempotency_key=body.idempotency_key,
            correlation_id=body.correlation_id,
            input_json=body.input_json,
        )
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=404, detail="Project not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    payload = JobRead.model_validate(job).model_dump(mode="json")

    if not is_new:
        if _canonical_json(job.input_json) != _canonical_json(body.input_json):
            raise HTTPException(
                status_code=409,
                detail="Idempotency key conflict: input_json differs from existing job",
            )
        return JSONResponse(status_code=200, content=payload)

    return JSONResponse(status_code=202, content=payload)


@router.get("/api/v1/jobs/{job_id}", response_model=JobRead)
async def get_job(
    job_id: str,
    session: AsyncSession = Depends(get_session),
):
    job = await job_service.get_job(session, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/api/v1/jobs/{job_id}/cancel", response_model=JobRead)
async def cancel_job(
    job_id: str,
    body: JobCancelRequest,
    session: AsyncSession = Depends(get_session),
):
    job = await job_service.cancel_job(session, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/api/v1/jobs/{job_id}/events")
async def job_events_stream(
    job_id: str,
    request: Request,
    after_sequence: int = Query(default=0, alias="after_sequence"),
    session: AsyncSession = Depends(get_session),
):
    job = await job_service.get_job(session, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    last_event_id = request.headers.get("Last-Event-ID")
    if last_event_id is not None:
        try:
            header_seq = int(last_event_id)
            after_sequence = max(after_sequence, header_seq)
        except (ValueError, TypeError):
            pass

    async def event_generator():
        await request.is_disconnected()
        async for chunk in _sse_generator(get_session, request, job_id, after_sequence):
            if await request.is_disconnected():
                break
            yield chunk

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _sse_generator(
    session_factory,
    request: Request,
    job_id: str,
    after_sequence: int,
):
    poll_interval = settings.sse_poll_interval
    last_sent_sequence = after_sequence

    # Send existing events first
    async for session in session_factory():
        existing = await job_service.get_job_events(session, job_id, after_sequence)
        for event in existing:
            yield _format_sse_event(event)
            last_sent_sequence = max(last_sent_sequence, event.sequence)
            await asyncio.sleep(0.01)

        job = await job_service.get_job(session, job_id)
        if job is None:
            return
        if job.status in ("completed", "failed", "cancelled"):
            yield _format_terminal_event(job)
            return
        break

    check_count = 0
    heartbeat_interval = 15

    while True:
        if check_count % max(1, heartbeat_interval // max(1, poll_interval)) == 0:
            yield f": heartbeat {datetime.now(timezone.utc).isoformat()}\n\n"

        async for session in session_factory():
            job = await job_service.get_job(session, job_id)
            if job is None:
                return

            new_events = await job_service.get_job_events(session, job_id, last_sent_sequence)
            for event in new_events:
                yield _format_sse_event(event)
                last_sent_sequence = max(last_sent_sequence, event.sequence)
                await asyncio.sleep(0.01)

            if job.status in ("completed", "failed", "cancelled"):
                pending_events = await job_service.get_job_events(session, job_id, last_sent_sequence)
                for event in pending_events:
                    yield _format_sse_event(event)
                    await asyncio.sleep(0.01)
                yield _format_terminal_event(job)
                return

            break

        await asyncio.sleep(poll_interval)
        check_count += 1


def _format_sse_event(event) -> str:
    data = {
        "id": event.id,
        "job_id": event.job_id,
        "sequence": event.sequence,
        "operation": event.operation,
        "label": event.label,
        "status": event.status,
        "progress_percent": event.progress_percent,
        "data": event.data,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"id: {event.sequence}\nevent: progress\ndata: {payload}\n\n"


def _format_terminal_event(job) -> str:
    data = {
        "job_id": job.id,
        "status": job.status,
        "progress_percent": job.progress_percent,
    }
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: complete\ndata: {payload}\n\n"
