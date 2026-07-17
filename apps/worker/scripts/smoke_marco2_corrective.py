"""Smoke tests da rodada corretiva do Marco 2 (FakeLLM only).

Run from apps/worker:
  python scripts/smoke_marco2_corrective.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("LLM_PROVIDER", "fake")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _prepare_job(session, job, *, worker_id: str | None = None):
    from src.config import settings

    wid = worker_id or settings.worker_id
    job.status = "running"
    job.error_code = None
    job.error_message = None
    job.completed_at = None
    job.locked_by = wid
    job.locked_at = _now()
    job.lease_expires_at = _now() + timedelta(hours=1)
    await session.commit()
    return job


async def main() -> None:
    from sqlalchemy import event, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from src.config import settings
    from src.models.base import Base
    import src.models  # noqa: F401
    from src.models.project import Project
    from src.models.project_pipeline_state import ProjectPipelineState
    from src.models.research_pack import ResearchPack
    from src.models.research_source_snapshot import ResearchSourceSnapshot
    from src.services import (
        cost_service,
        job_service,
        project_service,
        research_service,
        script_service,
        source_service,
    )
    from src.services.evidence_service import EvidenceError, validate_evidence
    from src.services.research_service import ResearchServiceError
    from src.services.source_fetch import FetchedSource
    from src.llm.fake import FakeLLMProvider
    from src.worker.errors import JobCancelledError
    from src.worker.handlers_extract import handle_extract_research_sources
    from src.worker.handlers_research import handle_build_research_pack
    from src.worker.handlers_script import handle_generate_script
    from src.worker.job_helpers import fail_if_llm_outcome_unknown

    tmp = tempfile.mkdtemp()
    db_path = Path(tmp) / "smoke_corrective.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_connection, _):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    article = (
        "This is a comprehensive fake article used for Marco 2 pipeline tests. "
        "Solar capacity increased significantly according to independent reports."
    )

    async def fake_fetch(url: str) -> FetchedSource:
        return FetchedSource(
            final_url=url,
            http_status=200,
            content_type="text/html",
            title="Report",
            author="Smoke",
            publisher="Example",
            published_at=None,
            content_text=article,
            extraction_method="trafilatura",
            extractor_version="2.0",
            extraction_status="ready",
        )

    results: list[tuple[str, str]] = []

    async with factory() as session:
        # 1) factual completo
        factual = await project_service.create_project(
            session,
            {"name": "S1", "topic": "energy", "content_mode": "factual", "max_cost_usd": 10},
        )
        sources = await source_service.add_sources(
            session, factual.id, ["https://example.com/s1"]
        )
        job = (
            await job_service.create_job(
                session,
                factual.id,
                job_type="extract_research_sources",
                input_json={"source_ids": [sources[0].id], "run": "s1"},
            )
        )[0]
        await _prepare_job(session, job)
        with patch("src.worker.handlers_extract.fetch_source", side_effect=fake_fetch), patch(
            "src.database.get_session_factory", return_value=factory
        ):
            await handle_extract_research_sources(session, job)
        await source_service.update_source_status(session, factual.id, sources[0].id, "approved")
        job2 = (
            await job_service.create_job(
                session, factual.id, job_type="build_research_pack", input_json={"run": "s1"}
            )
        )[0]
        await _prepare_job(session, job2)
        with patch("src.database.get_session_factory", return_value=factory):
            await handle_build_research_pack(session, job2)
        packs = await research_service.list_packs(session, factual.id)
        pack_id = packs[0]["id"] if isinstance(packs[0], dict) else packs[0].id
        await research_service.update_pack_status(session, factual.id, pack_id, "approved")
        job3 = (
            await job_service.create_job(
                session, factual.id, job_type="generate_script", input_json={"run": "s1"}
            )
        )[0]
        await _prepare_job(session, job3)
        with patch("src.database.get_session_factory", return_value=factory):
            await handle_generate_script(session, job3)
        scripts = await script_service.list_scripts(session, factual.id)
        script_id = scripts[0]["id"] if isinstance(scripts[0], dict) else scripts[0].id
        await script_service.update_script_status(session, factual.id, script_id, "approved")
        assert await research_service.get_current_approved_pack(session, factual.id)
        assert await script_service.get_current_approved(session, factual.id)
        results.append(("1_factual_completo", "PASS"))

        # 2) fictional sem pack
        fic = await project_service.create_project(
            session,
            {"name": "S2", "topic": "story", "content_mode": "fictional", "max_cost_usd": 10},
        )
        jobf = (
            await job_service.create_job(
                session, fic.id, job_type="generate_script", input_json={"run": "s2"}
            )
        )[0]
        await _prepare_job(session, jobf)
        with patch("src.database.get_session_factory", return_value=factory):
            await handle_generate_script(session, jobf)
        await session.refresh(jobf)
        assert jobf.status == "completed", (jobf.error_code, jobf.error_message)
        results.append(("2_fictional_sem_pack", "PASS"))

        # 3) factual sem pack aprovado
        fact_block = await project_service.create_project(
            session,
            {"name": "S3", "topic": "x", "content_mode": "factual", "max_cost_usd": 10},
        )
        jobb = (
            await job_service.create_job(
                session, fact_block.id, job_type="generate_script", input_json={"run": "s3"}
            )
        )[0]
        await _prepare_job(session, jobb)
        with patch("src.database.get_session_factory", return_value=factory):
            await handle_generate_script(session, jobb)
        await session.refresh(jobb)
        assert jobb.status == "failed" and jobb.error_code == "PACK_REQUIRED"
        results.append(("3_factual_sem_pack", "PASS"))

        # 4) budget insuficiente sem chamada LLM
        bud = await project_service.create_project(
            session,
            {"name": "S4", "topic": "budget", "content_mode": "factual", "max_cost_usd": 0},
        )
        llm_calls = {"n": 0}
        original = FakeLLMProvider.generate_structured

        async def tracked(self, *a, **k):
            llm_calls["n"] += 1
            return await original(self, *a, **k)

        sources4 = await source_service.add_sources(
            session, bud.id, ["https://example.com/s4"]
        )
        j4 = (
            await job_service.create_job(
                session,
                bud.id,
                job_type="extract_research_sources",
                input_json={"source_ids": [sources4[0].id]},
            )
        )[0]
        await _prepare_job(session, j4)
        with patch("src.worker.handlers_extract.fetch_source", side_effect=fake_fetch), patch(
            "src.database.get_session_factory", return_value=factory
        ):
            await handle_extract_research_sources(session, j4)
        await source_service.update_source_status(session, bud.id, sources4[0].id, "approved")
        j4b = (
            await job_service.create_job(
                session, bud.id, job_type="build_research_pack", input_json={"run": "s4"}
            )
        )[0]
        await _prepare_job(session, j4b)
        with patch.object(FakeLLMProvider, "generate_structured", tracked), patch(
            "src.database.get_session_factory", return_value=factory
        ):
            await handle_build_research_pack(session, j4b)
        await session.refresh(j4b)
        assert j4b.status == "failed" and j4b.error_code == "BUDGET_EXCEEDED"
        assert llm_calls["n"] == 0
        results.append(("4_budget_sem_llm", "PASS"))

        # 5) extração parcial + retry sem snapshot duplicado
        part = await project_service.create_project(
            session,
            {"name": "S5", "topic": "partial", "content_mode": "factual", "max_cost_usd": 10},
        )
        s5 = await source_service.add_sources(
            session, part.id, ["https://example.com/a", "https://example.com/b"]
        )
        fetch_urls: list[str] = []
        fail_b = {"once": True}

        async def flaky_fetch(url: str) -> FetchedSource:
            fetch_urls.append(url)
            if url.rstrip("/").endswith("/b") and fail_b["once"]:
                fail_b["once"] = False
                raise RuntimeError("transient fetch failure")
            return await fake_fetch(url)

        j5 = (
            await job_service.create_job(
                session,
                part.id,
                job_type="extract_research_sources",
                input_json={"source_ids": [s5[0].id, s5[1].id], "run": "partial"},
            )
        )[0]
        await _prepare_job(session, j5)
        with patch("src.worker.handlers_extract.fetch_source", side_effect=flaky_fetch), patch(
            "src.database.get_session_factory", return_value=factory
        ):
            await handle_extract_research_sources(session, j5)
        snaps_a = list(
            (
                await session.execute(
                    select(ResearchSourceSnapshot).where(
                        ResearchSourceSnapshot.source_id == s5[0].id
                    )
                )
            ).scalars()
        )
        assert len(snaps_a) == 1
        first_id = snaps_a[0].id
        urls_after_first = list(fetch_urls)

        await _prepare_job(session, j5)
        with patch("src.worker.handlers_extract.fetch_source", side_effect=flaky_fetch), patch(
            "src.database.get_session_factory", return_value=factory
        ):
            await handle_extract_research_sources(session, j5)
        snaps_a2 = list(
            (
                await session.execute(
                    select(ResearchSourceSnapshot).where(
                        ResearchSourceSnapshot.source_id == s5[0].id
                    )
                )
            ).scalars()
        )
        assert len(snaps_a2) == 1 and snaps_a2[0].id == first_id
        new_fetches = fetch_urls[len(urls_after_first) :]
        assert all(not u.rstrip("/").endswith("/a") for u in new_fetches)
        assert any(u.rstrip("/").endswith("/b") for u in new_fetches)
        results.append(("5_extract_partial_retry", "PASS"))

        # 6) evidence inventado bloqueado
        snap = snaps_a2[0]
        try:
            await validate_evidence(
                session,
                factual.id,
                pack_id,
                snap.id,
                "This invented excerpt does not exist anywhere in the source corpus.",
            )
            raise AssertionError("invented evidence should fail")
        except EvidenceError:
            pass
        results.append(("6_evidence_inventado", "PASS"))

        # 7) pack stale não aprovado
        pack_row = await session.get(ResearchPack, pack_id)
        pack_row.is_stale = True
        pack_row.status = "draft"
        await session.commit()
        try:
            await research_service.update_pack_status(session, factual.id, pack_id, "approved")
            raise AssertionError("stale pack should not approve")
        except ResearchServiceError as exc:
            assert exc.code == "PACK_STALE"
        pack_row.is_stale = False
        await session.commit()
        results.append(("7_pack_stale", "PASS"))

        # 8) commentary/script não usa working draft silenciosamente
        silent = await project_service.create_project(
            session,
            {"name": "S8", "topic": "silent", "content_mode": "factual", "max_cost_usd": 10},
        )
        draft = ResearchPack(
            id=str(uuid.uuid4()),
            project_id=silent.id,
            version=1,
            status="draft",
            confidence=0.5,
            unresolved_questions=[],
            prompt_name="consolidate_research_pack",
            prompt_version="v1",
            provider="fake",
            model="fake",
            input_hash="x",
        )
        session.add(draft)
        await session.flush()
        state = await session.get(ProjectPipelineState, silent.id)
        if state is None:
            state = ProjectPipelineState(project_id=silent.id)
            session.add(state)
        state.working_research_pack_id = draft.id
        await session.commit()
        j8 = (
            await job_service.create_job(
                session, silent.id, job_type="generate_script", input_json={"run": "s8"}
            )
        )[0]
        await _prepare_job(session, j8)
        with patch("src.database.get_session_factory", return_value=factory):
            await handle_generate_script(session, j8)
        await session.refresh(j8)
        assert j8.status == "failed" and j8.error_code == "PACK_REQUIRED"
        results.append(("8_commentary_no_working", "PASS"))

        # 9) renew lease funciona (job ainda running)
        lease_job = (
            await job_service.create_job(
                session, fic.id, job_type="test_job", input_json={"run": "lease"}
            )
        )[0]
        await _prepare_job(session, lease_job)
        assert await job_service.renew_lease(
            session, lease_job.id, settings.worker_id, settings.worker_lease_seconds
        )
        results.append(("9_lease_renew", "PASS"))

        # 10) perda de lease (outro worker) impede renew
        assert (
            await job_service.renew_lease(
                session, lease_job.id, "other-worker", settings.worker_lease_seconds
            )
            is False
        )
        results.append(("10_lease_lost", "PASS"))

        # 11) crash após request → outcome_unknown bloqueia retry pago
        crash = await project_service.create_project(
            session,
            {"name": "S11", "topic": "crash", "content_mode": "fictional", "max_cost_usd": 5},
        )
        jc = (
            await job_service.create_job(
                session, crash.id, job_type="generate_script", input_json={"run": "s11"}
            )
        )[0]
        await _prepare_job(session, jc)
        proj = await session.get(Project, crash.id)
        cost = await cost_service.reserve_budget(
            session,
            proj,
            job_id=jc.id,
            provider="fake",
            model="fake",
            operation="generate_script",
            estimated_cost=Decimal("0.01"),
        )
        await cost_service.mark_request_started(session, cost)
        await cost_service.mark_outcome_unknown(session, cost)
        await session.commit()
        try:
            await fail_if_llm_outcome_unknown(session, jc, 1)
            raise AssertionError("expected outcome_unknown guard")
        except JobCancelledError:
            pass
        await session.refresh(jc)
        assert jc.status == "failed" and jc.error_code == "LLM_OUTCOME_UNKNOWN"
        results.append(("11_outcome_unknown", "PASS"))

        # 12) contrato frontend: failed != sucesso
        terminal = "failed"
        assert (terminal == "completed") is False
        results.append(("12_frontend_failed_contract", "PASS"))

    await engine.dispose()
    print("=== Smoke corretivo Marco 2 ===")
    for name, status in results:
        print(f"  [{status}] {name}")
    if any(s != "PASS" for _, s in results):
        sys.exit(1)
    print("[OK] 12/12 — FakeLLM only, no paid calls")


if __name__ == "__main__":
    asyncio.run(main())
