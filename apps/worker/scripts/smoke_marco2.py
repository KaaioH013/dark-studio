"""Smoke test Marco 2: full flow with FakeLLM + mocked HTTP fetch.

No paid OpenAI calls. Run from apps/worker:
  python scripts/smoke_marco2.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("LLM_PROVIDER", "fake")


async def main() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy import event

    from src.config import settings
    from src.models.base import Base
    import src.models  # noqa: F401
    from src.services import (
        job_service,
        project_service,
        source_service,
        research_service,
        script_service,
    )
    from src.services.source_fetch import FetchedSource
    from src.worker.handlers_extract import handle_extract_research_sources
    from src.worker.handlers_research import handle_build_research_pack
    from src.worker.handlers_script import handle_generate_script

    tmp = tempfile.mkdtemp()
    db_path = Path(tmp) / "smoke.db"
    url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    engine = create_async_engine(url)

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_connection, _):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)

    # Include the same anchor phrase used by default fixtures so FakeLLM
    # evidences remain valid if the provider falls back to the canned excerpt.
    article = (
        "This is a comprehensive fake article used for Marco 2 pipeline tests. "
        "A factual article about renewable energy growth in 2024. "
        "Solar capacity increased significantly according to independent reports. "
        "Wind installations also rose year over year across several markets. "
        "Policy incentives and falling costs contributed to the expansion."
    )

    async def fake_fetch(url: str) -> FetchedSource:
        return FetchedSource(
            final_url=url,
            http_status=200,
            content_type="text/html",
            title="Renewable Energy Report",
            author="Smoke Tester",
            publisher="Example Pub",
            published_at=None,
            content_text=article,
            extraction_method="trafilatura",
            extractor_version="2.0",
            extraction_status="ready",
        )

    async with factory() as session:
        project = await project_service.create_project(
            session,
            {
                "name": "Smoke M2",
                "topic": "Renewable energy growth",
                "content_mode": "factual",
            },
        )
        print(f"[1] project={project.id} mode={project.content_mode}")

        sources = await source_service.add_sources(
            session, project.id, ["https://example.com/renewables-2024"]
        )
        source = sources[0]
        print(f"[2] source={source.id} url={source.normalized_url}")

        job, created = await job_service.create_job(
            session,
            project.id,
            job_type="extract_research_sources",
            input_json={"source_ids": [source.id], "run": "smoke"},
        )
        assert created
        job.status = "running"
        job.locked_by = settings.worker_id
        job.lease_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        await session.commit()

        with patch("src.services.source_fetch.fetch_source", side_effect=fake_fetch), patch(
            "src.worker.handlers_extract.fetch_source", side_effect=fake_fetch
        ), patch("src.database.get_session_factory", return_value=factory):
            await handle_extract_research_sources(session, job)
        print("[3] extraction complete")

        await source_service.update_source_status(session, project.id, source.id, "approved")
        print("[4] source approved")

        job2, _ = await job_service.create_job(
            session,
            project.id,
            job_type="build_research_pack",
            input_json={"run": "smoke"},
        )
        job2.status = "running"
        job2.locked_by = settings.worker_id
        job2.lease_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        await session.commit()

        with patch("src.database.get_session_factory", return_value=factory):
            await handle_build_research_pack(session, job2)
        print("[5] research pack built")

        packs = await research_service.list_packs(session, project.id)
        pack = packs[0]
        pack_id = pack["id"] if isinstance(pack, dict) else pack.id
        pack_version = pack["version"] if isinstance(pack, dict) else pack.version
        await research_service.update_pack_status(session, project.id, pack_id, "approved")
        print(f"[6] pack approved id={pack_id} version={pack_version}")

        job3, _ = await job_service.create_job(
            session,
            project.id,
            job_type="generate_script",
            input_json={"run": "smoke"},
        )
        job3.status = "running"
        job3.locked_by = settings.worker_id
        job3.lease_expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1)
        await session.commit()

        with patch("src.database.get_session_factory", return_value=factory):
            await handle_generate_script(session, job3)
        print("[7] script generated")

        scripts = await script_service.list_scripts(session, project.id)
        script = scripts[0]
        script_id = script["id"] if isinstance(script, dict) else script.id
        script_version = script["version"] if isinstance(script, dict) else script.version
        script_words = script.get("word_count", 0) if isinstance(script, dict) else script.word_count
        await script_service.update_script_status(session, project.id, script_id, "approved")
        print(f"[8] script approved id={script_id} version={script_version} words={script_words}")

        approved_pack = await research_service.get_current_approved_pack(session, project.id)
        approved_script = await script_service.get_current_approved(session, project.id)
        assert approved_pack is not None
        pack_status = approved_pack["status"] if isinstance(approved_pack, dict) else approved_pack.status
        assert pack_status == "approved"
        assert approved_script is not None
        script_status = approved_script["status"] if isinstance(approved_script, dict) else approved_script.status
        words = approved_script.get("word_count", 0) if isinstance(approved_script, dict) else approved_script.word_count
        assert script_status == "approved"
        assert words > 0
        print("[OK] smoke flow complete — FakeLLM only, no paid calls")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
