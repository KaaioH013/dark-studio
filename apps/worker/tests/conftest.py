import os
import tempfile
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import event, text

from src.models.base import Base
import src.database
import src.routers.jobs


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
        await conn.execute(text("DELETE FROM job_events"))
        await conn.execute(text("DELETE FROM jobs"))
        await conn.execute(text("DELETE FROM projects"))
    yield
    async with engine.begin() as conn:
        await conn.execute(text("DELETE FROM job_events"))
        await conn.execute(text("DELETE FROM jobs"))
        await conn.execute(text("DELETE FROM projects"))


@pytest_asyncio.fixture
async def session(engine):
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as s:
        yield s


@pytest_asyncio.fixture
async def client(engine):
    from src.main import app

    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def _make_session():
        async with factory() as session:
            yield session

    original_db = src.database.get_session
    original_jobs = src.routers.jobs.get_session

    src.database.get_session = _make_session
    src.routers.jobs.get_session = _make_session
    app.dependency_overrides[original_db] = _make_session

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac

    src.database.get_session = original_db
    src.routers.jobs.get_session = original_jobs
    app.dependency_overrides.clear()
