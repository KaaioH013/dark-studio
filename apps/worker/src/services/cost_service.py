"""Project cost budget reservation and reconciliation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.cost_event import CostEvent
from ..models.job import Job
from ..models.project import Project

_ZERO = Decimal("0")
_SIX_PLACES = Decimal("0.000001")
_ACTIVE_RESERVATION_STATUSES = ("reserved", "request_started")
_TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_decimal(value: Decimal | float | int | str | None) -> Decimal:
    if value is None:
        return _ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


class BudgetExceededError(Exception):
    """Raised when a reservation would exceed the project budget."""

    error_code = "BUDGET_EXCEEDED"

    def __init__(
        self,
        message: str = "Project cost budget exceeded",
        *,
        current_usage: Decimal | None = None,
        max_cost_usd: Decimal | None = None,
        requested: Decimal | None = None,
    ) -> None:
        self.current_usage = current_usage
        self.max_cost_usd = max_cost_usd
        self.requested = requested
        super().__init__(message)


def estimate_cost_usd(
    *,
    input_tokens: int,
    output_tokens: int,
    input_price_per_1m: Decimal | float | None = None,
    output_price_per_1m: Decimal | float | None = None,
) -> Decimal:
    """Estimate USD cost from token counts and per-1M pricing."""
    in_price = _to_decimal(
        input_price_per_1m
        if input_price_per_1m is not None
        else settings.default_input_token_price_per_1m
    )
    out_price = _to_decimal(
        output_price_per_1m
        if output_price_per_1m is not None
        else settings.default_output_token_price_per_1m
    )
    cost = (Decimal(input_tokens) / Decimal(1_000_000) * in_price) + (
        Decimal(output_tokens) / Decimal(1_000_000) * out_price
    )
    return cost.quantize(_SIX_PLACES)


async def get_budget_usage(session: AsyncSession, project: Project) -> Decimal:
    """Return committed actual costs plus active reserved and outcome-unknown estimates."""
    now = _now()

    committed = await session.scalar(
        select(func.coalesce(func.sum(CostEvent.actual_cost_usd), 0)).where(
            CostEvent.project_id == project.id,
            CostEvent.reservation_status == "committed",
        )
    )

    reserved = await session.scalar(
        select(func.coalesce(func.sum(CostEvent.estimated_cost_usd), 0)).where(
            CostEvent.project_id == project.id,
            CostEvent.reservation_status.in_(_ACTIVE_RESERVATION_STATUSES),
            or_(CostEvent.expires_at.is_(None), CostEvent.expires_at > now),
        )
    )

    outcome_unknown = await session.scalar(
        select(func.coalesce(func.sum(CostEvent.estimated_cost_usd), 0)).where(
            CostEvent.project_id == project.id,
            CostEvent.reservation_status == "outcome_unknown",
        )
    )

    return _to_decimal(committed) + _to_decimal(reserved) + _to_decimal(outcome_unknown)


async def assert_can_reserve(
    session: AsyncSession,
    project: Project,
    estimated_cost: Decimal,
) -> None:
    """Raise :class:`BudgetExceededError` if the reservation would exceed budget."""
    if project.max_cost_usd is None:
        return

    current = await get_budget_usage(session, project)
    max_cost = _to_decimal(project.max_cost_usd)
    estimated = _to_decimal(estimated_cost)
    if current + estimated > max_cost:
        raise BudgetExceededError(
            "Reservation would exceed project max_cost_usd",
            current_usage=current,
            max_cost_usd=max_cost,
            requested=estimated,
        )


async def reserve_budget(
    session: AsyncSession,
    project: Project,
    *,
    job_id: str | None,
    provider: str,
    model: str | None,
    operation: str,
    estimated_cost: Decimal,
    attempt: int = 1,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    pricing_snapshot_json: dict | None = None,
    related_type: str | None = None,
    related_id: str | None = None,
) -> CostEvent:
    """Reserve budget before an external paid call."""
    estimated = _to_decimal(estimated_cost)
    await assert_can_reserve(session, project, estimated)

    if pricing_snapshot_json is None:
        pricing_snapshot_json = {
            "input_price_per_1m": str(settings.default_input_token_price_per_1m),
            "output_price_per_1m": str(settings.default_output_token_price_per_1m),
        }

    event = CostEvent(
        id=str(uuid.uuid4()),
        project_id=project.id,
        job_id=job_id,
        provider=provider,
        model=model,
        operation=operation,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
        estimated_cost_usd=estimated,
        actual_cost_usd=None,
        pricing_snapshot_json=pricing_snapshot_json,
        attempt=attempt,
        success=False,
        reservation_status="reserved",
        expires_at=_now() + timedelta(seconds=settings.reservation_ttl_seconds),
        related_type=related_type,
        related_id=related_id,
    )
    session.add(event)
    await session.flush()
    return event


async def mark_request_started(session: AsyncSession, event: CostEvent) -> CostEvent:
    """Mark a reservation as in-flight after the provider request has started."""
    if event.reservation_status != "reserved":
        raise ValueError(f"Cannot mark request started for event in status {event.reservation_status!r}")

    event.reservation_status = "request_started"
    await session.flush()
    return event


async def commit_reservation(
    session: AsyncSession,
    event: CostEvent,
    *,
    actual_cost_usd: Decimal,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cached_input_tokens: int | None = None,
    provider_request_id: str | None = None,
    success: bool = True,
    error_code: str | None = None,
) -> CostEvent:
    """Finalize a reservation with actual usage (success or billable failure)."""
    if event.reservation_status not in _ACTIVE_RESERVATION_STATUSES:
        raise ValueError(f"Cannot commit event in status {event.reservation_status!r}")

    event.reservation_status = "committed"
    event.actual_cost_usd = _to_decimal(actual_cost_usd).quantize(_SIX_PLACES)
    event.success = success
    event.error_code = error_code
    event.expires_at = None
    if input_tokens is not None:
        event.input_tokens = input_tokens
    if output_tokens is not None:
        event.output_tokens = output_tokens
    if cached_input_tokens is not None:
        event.cached_input_tokens = cached_input_tokens
    if provider_request_id is not None:
        event.provider_request_id = provider_request_id

    await session.flush()
    return event


async def release_reservation(session: AsyncSession, event: CostEvent) -> CostEvent:
    """Release an unused reservation (no provider charge)."""
    if event.reservation_status != "reserved":
        raise ValueError(f"Cannot release event in status {event.reservation_status!r}")

    event.reservation_status = "released"
    event.actual_cost_usd = _ZERO
    event.expires_at = None
    await session.flush()
    return event


async def mark_outcome_unknown(
    session: AsyncSession,
    event: CostEvent,
    *,
    error_code: str = "LLM_OUTCOME_UNKNOWN",
) -> CostEvent:
    """Mark a reservation whose billing outcome cannot be determined yet."""
    if event.reservation_status not in _ACTIVE_RESERVATION_STATUSES:
        raise ValueError(f"Cannot mark outcome unknown for event in status {event.reservation_status!r}")

    event.reservation_status = "outcome_unknown"
    event.error_code = error_code
    event.expires_at = None
    await session.flush()
    return event


async def recover_abandoned_reservations(session: AsyncSession) -> int:
    """Release or mark stale reservations from crashed or finished workers."""
    now = _now()
    recovered = 0

    expired_result = await session.execute(
        select(CostEvent).where(
            CostEvent.reservation_status.in_(_ACTIVE_RESERVATION_STATUSES),
            CostEvent.expires_at.is_not(None),
            CostEvent.expires_at < now,
        )
    )
    for event in expired_result.scalars():
        if event.reservation_status == "reserved":
            await release_reservation(session, event)
        else:
            await mark_outcome_unknown(session, event)
        recovered += 1

    stuck_result = await session.execute(
        select(CostEvent)
        .join(Job, CostEvent.job_id == Job.id)
        .where(
            CostEvent.reservation_status == "reserved",
            Job.status.in_(_TERMINAL_JOB_STATUSES),
        )
    )
    for event in stuck_result.scalars():
        await release_reservation(session, event)
        recovered += 1

    if recovered:
        await session.flush()
    return recovered
