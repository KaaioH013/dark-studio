import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import event, text

from src.config import settings
from src.models.base import Base
from src.services.source_fetch import FetchedSource
import src.database

FAKE_ARTICLE_TEXT = (
    "This is a comprehensive fake article used for Marco 2 pipeline tests. "
    "It contains enough text to satisfy minimum content length requirements "
    "and provides multiple paragraphs for chunking validation purposes. "
    "Additional sentences ensure the extractor and snapshot logic have rich material."
)


def make_fetched_source(content_text: str | None = None, **overrides) -> FetchedSource:
    data = {
        "final_url": "http://example.com/article",
        "http_status": 200,
        "content_type": "text/html",
        "title": "Example Article",
        "author": "Test Author",
        "publisher": "Example",
        "published_at": None,
        "content_text": content_text or FAKE_ARTICLE_TEXT,
        "extraction_method": "trafilatura",
        "extractor_version": settings.extractor_version,
        "extraction_status": "ready",
    }
    data.update(overrides)
    return FetchedSource(**data)


async def prepare_running_job(session, job, *, worker_id: str | None = None):
    """Mark a job as running with a valid lease for handler execution."""
    wid = worker_id or settings.worker_id
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    job.status = "running"
    job.locked_by = wid
    job.locked_at = now
    job.lease_expires_at = now + timedelta(hours=1)
    await session.commit()
    await session.refresh(job)
    return job


_CLEANUP_TABLES = (
    "script_section_claims",
    "script_sections",
    "scripts",
    "research_claim_evidences",
    "research_claims",
    "research_packs",
    "research_source_chunks",
    "research_source_snapshots",
    "research_sources",
    "cost_events",
    "project_pipeline_state",
    "job_events",
    "jobs",
    "projects",
)


async def _delete_all(conn):
    for table in _CLEANUP_TABLES:
        await conn.execute(text(f"DELETE FROM {table}"))


@pytest.fixture(scope="session")
def db_path():
    tmpdir = tempfile.mkdtemp()
    path = os.path.join(tmpdir, "test.db")
    yield path


@pytest_asyncio.fixture(scope="session")
async def engine(db_path):
    url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine(url, echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def set_pragmas(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def cleanup_tables(engine):
    async with engine.begin() as conn:
        await _delete_all(conn)
    yield
    async with engine.begin() as conn:
        await _delete_all(conn)


@pytest_asyncio.fixture
async def session(engine):
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest.fixture
def session_factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def patch_session_factory(session_factory, monkeypatch):
    """Route handler lease heartbeats to the in-memory test database."""
    monkeypatch.setattr(src.database, "get_session_factory", lambda: session_factory)


@pytest_asyncio.fixture
async def client(engine):
    from src.main import app

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _make_session():
        async with factory() as session:
            yield session

    original_db = src.database.get_session
    app.dependency_overrides[original_db] = _make_session

    import src.routers.jobs as jobs_router

    jobs_router.get_session = _make_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    app.dependency_overrides.clear()
    jobs_router.get_session = original_db
