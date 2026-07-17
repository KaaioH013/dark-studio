"""Marco 2 corrective: project budget enforcement at handler and service level."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.project import Project
from src.models.research_source import ResearchSource
from src.services import job_service
from src.services.cost_service import (
    BudgetExceededError,
    assert_can_reserve,
    commit_reservation,
    get_budget_usage,
    recover_abandoned_reservations,
    reserve_budget,
)
from src.worker.handlers_research import handle_build_research_pack
from tests.conftest import make_fetched_source, prepare_running_job


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _setup_approved_source(session: AsyncSession, project_id: str, monkeypatch) -> None:
    from src.worker.handlers_extract import handle_extract_research_sources

    source = ResearchSource(
        id=str(uuid.uuid4()),
        project_id=project_id,
        original_url="http://example.com/budget-test",
        normalized_url="http://example.com/budget-test",
        url_hash=str(uuid.uuid4()),
        status="candidate",
    )
    session.add(source)
    await session.commit()

    async def fake_fetch(_url: str):
        return make_fetched_source()

    monkeypatch.setattr("src.worker.handlers_extract.fetch_source", fake_fetch)

    job, _ = await job_service.create_job(
        session,
        project_id,
        job_type="extract_research_sources",
        input_json={"source_ids": [source.id]},
    )
    await prepare_running_job(session, job)
    await handle_extract_research_sources(session, job)

    source.status = "approved"
    await session.commit()


@pytest.mark.asyncio
async def test_zero_budget_blocks_llm_and_fails_job(
    session: AsyncSession,
    patch_session_factory,
    monkeypatch,
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Zero Budget",
        content_mode="factual",
        max_cost_usd=Decimal("0"),
    )
    session.add(project)
    await session.commit()

    await _setup_approved_source(session, project.id, monkeypatch)

    llm_calls = {"count": 0}
    original_generate = None

    from src.llm.fake import FakeLLMProvider

    original_generate = FakeLLMProvider.generate_structured

    async def tracked_generate(self, **kwargs):
        llm_calls["count"] += 1
        return await original_generate(self, **kwargs)

    monkeypatch.setattr(FakeLLMProvider, "generate_structured", tracked_generate)

    job, _ = await job_service.create_job(
        session,
        project.id,
        job_type="build_research_pack",
    )
    await prepare_running_job(session, job)
    await handle_build_research_pack(session, job)

    refreshed = await job_service.get_job(session, job.id)
    assert refreshed.status == "failed"
    assert refreshed.error_code == "BUDGET_EXCEEDED"
    assert llm_calls["count"] == 0


@pytest.mark.asyncio
async def test_insufficient_budget_blocks_reservation(session: AsyncSession):
    project = Project(
        id=str(uuid.uuid4()),
        name="Tight Budget",
        max_cost_usd=Decimal("0.50"),
    )
    session.add(project)
    await session.commit()

    first = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="first",
        estimated_cost=Decimal("0.40"),
    )
    await commit_reservation(session, first, actual_cost_usd=Decimal("0.40"), success=True)
    await session.commit()

    with pytest.raises(BudgetExceededError) as exc:
        await assert_can_reserve(session, project, Decimal("0.15"))

    assert exc.value.max_cost_usd == Decimal("0.50")
    assert exc.value.current_usage == Decimal("0.40")


@pytest.mark.asyncio
async def test_failed_billable_attempt_counts_toward_usage(session: AsyncSession):
    project = Project(
        id=str(uuid.uuid4()),
        name="Failed Billable",
        max_cost_usd=Decimal("5.00"),
    )
    session.add(project)
    await session.commit()

    event = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="failed_op",
        estimated_cost=Decimal("0.50"),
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
async def test_recover_abandoned_reservations_releases_expired(session: AsyncSession):
    project = Project(
        id=str(uuid.uuid4()),
        name="Recover Reservations",
        max_cost_usd=Decimal("10.00"),
    )
    session.add(project)
    await session.commit()

    event = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="stale_reserve",
        estimated_cost=Decimal("1.00"),
    )
    await session.commit()

    usage_active = await get_budget_usage(session, project)
    assert usage_active == Decimal("1.00")

    event.expires_at = _now() - timedelta(minutes=5)
    await session.commit()

    usage_expired = await get_budget_usage(session, project)
    assert usage_expired == Decimal("0")

    recovered = await recover_abandoned_reservations(session)
    await session.commit()

    assert recovered == 1
    await session.refresh(event)
    assert event.reservation_status == "released"


@pytest.mark.asyncio
async def test_sequential_reserves_cannot_exceed_max(session: AsyncSession):
    project = Project(
        id=str(uuid.uuid4()),
        name="Concurrent Cap",
        max_cost_usd=Decimal("1.00"),
    )
    session.add(project)
    await session.commit()

    first = await reserve_budget(
        session,
        project,
        job_id=None,
        provider="fake",
        model="fake",
        operation="reserve_a",
        estimated_cost=Decimal("0.70"),
    )
    await session.commit()
    assert first.reservation_status == "reserved"

    with pytest.raises(BudgetExceededError):
        await reserve_budget(
            session,
            project,
            job_id=None,
            provider="fake",
            model="fake",
            operation="reserve_b",
            estimated_cost=Decimal("0.50"),
        )

    usage = await get_budget_usage(session, project)
    assert usage == Decimal("0.70")
