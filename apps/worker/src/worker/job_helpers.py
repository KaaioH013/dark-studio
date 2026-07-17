from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..llm.base import LLMResult
from ..models.cost_event import CostEvent
from ..models.project import Project
from ..models.project_pipeline_state import ProjectPipelineState
from ..services import cost_service, job_service
from .errors import JobCancelledError, LeaseLostError
from .lease_heartbeat import LeaseHeartbeat

T = TypeVar("T", bound=BaseModel)


async def ensure_cancel_clear(session: AsyncSession, job_id: str) -> None:
    if await job_service.is_cancel_requested(session, job_id):
        raise JobCancelledError(f"Job {job_id} was cancelled")


async def ensure_lease(session: AsyncSession, job_id: str) -> None:
    try:
        await job_service.assert_owns_lease(session, job_id, settings.worker_id)
    except PermissionError as exc:
        raise LeaseLostError(str(exc)) from exc


async def fail_if_cancelled(session: AsyncSession, job, sequence: int) -> None:
    if await job_service.is_cancel_requested(session, job.id):
        await job_service.fail_job(
            session,
            job.id,
            sequence,
            error_code="CANCELLED",
            error_message="Job cancelled by user",
        )
        raise JobCancelledError(f"Job {job.id} was cancelled")


async def get_or_create_pipeline_state(
    session: AsyncSession,
    project_id: str,
) -> ProjectPipelineState:
    result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
    )
    state = result.scalar_one_or_none()
    if state is None:
        state = ProjectPipelineState(project_id=project_id)
        session.add(state)
        await session.flush()
    return state


def input_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decimal_cost(value: float | Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


async def _fail_for_outcome_unknown(
    session: AsyncSession,
    job,
    *,
    sequence: int,
) -> None:
    await job_service.fail_job(
        session,
        job.id,
        sequence,
        error_code="LLM_OUTCOME_UNKNOWN",
        error_message="Previous LLM call outcome is unknown; refusing duplicate paid request",
    )
    raise JobCancelledError(f"Job {job.id} blocked due to LLM_OUTCOME_UNKNOWN")


async def fail_if_llm_outcome_unknown(session: AsyncSession, job, sequence: int) -> None:
    """Fail the job when any prior LLM call for this job has outcome_unknown."""
    result = await session.execute(
        select(CostEvent.id).where(
            CostEvent.job_id == job.id,
            CostEvent.reservation_status == "outcome_unknown",
        ).limit(1)
    )
    if result.scalar_one_or_none() is not None:
        await _fail_for_outcome_unknown(session, job, sequence=sequence)


async def call_llm_budgeted(
    session: AsyncSession,
    *,
    project: Project,
    job,
    heartbeat: LeaseHeartbeat | None,
    operation: str,
    llm,
    prompt_name: str,
    prompt_version: str,
    system_instructions: str,
    user_content: str,
    response_model: type[T],
    related_type: str | None = None,
    related_id: str | None = None,
    estimated_input_tokens: int = 2000,
    estimated_output_tokens: int = 1000,
) -> LLMResult[T]:
    """Reserve budget, call the LLM once, and reconcile the reservation."""
    await cost_service.recover_abandoned_reservations(session)

    existing_unknown = await session.execute(
        select(CostEvent.id).where(
            CostEvent.job_id == job.id,
            CostEvent.operation == operation,
            CostEvent.attempt == job.attempt,
            CostEvent.reservation_status == "outcome_unknown",
        )
    )
    if existing_unknown.scalar_one_or_none() is not None:
        await _fail_for_outcome_unknown(session, job, sequence=999)

    await ensure_lease(session, job.id)
    await ensure_cancel_clear(session, job.id)
    if heartbeat is not None:
        await heartbeat.check_owned()

    estimated_cost = cost_service.estimate_cost_usd(
        input_tokens=estimated_input_tokens,
        output_tokens=estimated_output_tokens,
    )
    provider_name = settings.llm_provider
    model_name = settings.llm_model if settings.llm_provider != "fake" else "fake"
    if hasattr(llm, "_model"):
        model_name = llm._model

    reservation = await cost_service.reserve_budget(
        session,
        project,
        job_id=job.id,
        provider=provider_name,
        model=model_name,
        operation=operation,
        estimated_cost=estimated_cost,
        attempt=job.attempt,
        input_tokens=estimated_input_tokens,
        output_tokens=estimated_output_tokens,
        pricing_snapshot_json={
            "input_price_per_million": str(settings.llm_input_price_per_million),
            "output_price_per_million": str(settings.llm_output_price_per_million),
            "cached_input_price_per_million": str(settings.llm_cached_input_price_per_million),
        },
        related_type=related_type,
        related_id=related_id,
    )
    await session.commit()
    await session.refresh(reservation)

    await ensure_lease(session, job.id)
    if heartbeat is not None:
        await heartbeat.check_owned()
    await cost_service.mark_request_started(session, reservation)
    await session.commit()
    await session.refresh(reservation)

    await ensure_lease(session, job.id)
    if heartbeat is not None:
        await heartbeat.check_owned()

    try:
        result = await llm.generate_structured(
            prompt_name=prompt_name,
            prompt_version=prompt_version,
            system_instructions=system_instructions,
            user_content=user_content,
            response_model=response_model,
            request_metadata={"job_id": job.id, "attempt": job.attempt},
        )
    except ValidationError:
        await cost_service.release_reservation(session, reservation)
        await session.commit()
        raise
    except Exception as exc:
        if reservation.reservation_status == "request_started":
            await cost_service.mark_outcome_unknown(
                session,
                reservation,
                error_code=type(exc).__name__.upper(),
            )
            await session.commit()
        raise

    lease_lost = False
    try:
        await ensure_lease(session, job.id)
        if heartbeat is not None:
            await heartbeat.check_owned()
    except LeaseLostError:
        lease_lost = True

    actual_cost = _decimal_cost(result.actual_cost_usd) or Decimal("0")
    if lease_lost:
        if actual_cost > Decimal("0"):
            await cost_service.commit_reservation(
                session,
                reservation,
                actual_cost_usd=actual_cost,
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cached_input_tokens=result.usage.cached_input_tokens,
                provider_request_id=result.response_id,
                success=True,
            )
        else:
            await cost_service.mark_outcome_unknown(session, reservation)
        await session.commit()
        raise LeaseLostError(f"Lease lost after LLM call for job {job.id}")

    await cost_service.commit_reservation(
        session,
        reservation,
        actual_cost_usd=actual_cost,
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
        cached_input_tokens=result.usage.cached_input_tokens,
        provider_request_id=result.response_id,
        success=True,
    )
    await session.commit()
    return result


async def persist_guarded(
    session: AsyncSession,
    job_id: str,
    heartbeat: LeaseHeartbeat | None,
    mutate_fn: Callable[[], Awaitable[None]],
) -> None:
    await ensure_lease(session, job_id)
    if heartbeat is not None:
        await heartbeat.check_owned()
    await mutate_fn()
