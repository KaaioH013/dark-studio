import uuid
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.project import Project
from src.services.cost_service import (
    BudgetExceededError,
    assert_can_reserve,
    commit_reservation,
    get_budget_usage,
    reserve_budget,
)


@pytest.mark.asyncio
async def test_reserve_and_commit(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Cost Project", max_cost_usd=10.0)
    session.add(project)
    await session.commit()

    event = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="test_op",
        estimated_cost=Decimal("1.5"),
    )
    await session.commit()
    assert event.reservation_status == "reserved"

    await commit_reservation(
        session,
        event,
        actual_cost_usd=Decimal("1.25"),
        input_tokens=100,
        output_tokens=50,
        success=True,
    )
    await session.commit()

    usage = await get_budget_usage(session, project)
    assert usage == Decimal("1.25")


@pytest.mark.asyncio
async def test_failed_attempt_counts_actual_cost(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Failed Cost", max_cost_usd=5.0)
    session.add(project)
    await session.commit()

    event = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="failed_op",
        estimated_cost=Decimal("0.5"),
    )
    await session.commit()

    await commit_reservation(
        session,
        event,
        actual_cost_usd=Decimal("0.35"),
        success=False,
        error_code="PROVIDER_ERROR",
    )
    await session.commit()

    usage = await get_budget_usage(session, project)
    assert usage == Decimal("0.35")
    assert event.success is False


@pytest.mark.asyncio
async def test_budget_exceeded_raises(session: AsyncSession):
    project = Project(id=str(uuid.uuid4()), name="Budget Cap", max_cost_usd=1.0)
    session.add(project)
    await session.commit()

    first = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="first",
        estimated_cost=Decimal("0.6"),
    )
    await commit_reservation(session, first, actual_cost_usd=Decimal("0.6"), success=True)
    await session.commit()

    with pytest.raises(BudgetExceededError) as exc:
        await assert_can_reserve(session, project, Decimal("0.5"))

    assert exc.value.max_cost_usd == Decimal("1.0")
    assert exc.value.current_usage == Decimal("0.6")

    with pytest.raises(BudgetExceededError):
        await reserve_budget(
            session,
            project,
            job_id=None,
            provider="fake",
            model="fake",
            operation="blocked",
            estimated_cost=Decimal("0.5"),
        )
