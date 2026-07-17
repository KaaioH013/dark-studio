import json
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from src.services import job_service


async def _stream_until(client: AsyncClient, job_id: str, params: str = "", timeout: float = 20.0):
    url = f"/api/v1/jobs/{job_id}/events{params}"
    lines = []
    done = False
    async with client.stream("GET", url, timeout=timeout) as response:
        assert response.status_code == 200
        buffer = ""
        async for chunk in response.aiter_text():
            buffer += chunk
            while "\n\n" in buffer:
                message, buffer = buffer.split("\n\n", 1)
                lines.append(message)
                if "event: complete" in message:
                    done = True
                    break
            if done:
                break
    return lines


@pytest.mark.asyncio
async def test_sse_receives_existing_events(client: AsyncClient, session: AsyncSession):
    proj_id = "sse-1"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="SSE Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)

    await job_service.record_event_and_progress(session, job.id, 1, "init", "Inicio", 0)
    await job_service.record_event_and_progress(session, job.id, 2, "working", "Trabalhando", 50)
    await job_service.complete_job(session, job.id, 3)

    lines = await _stream_until(client, job.id)

    progress_events = []
    for msg in lines:
        for line in msg.split("\n"):
            if line.startswith("data:"):
                data = json.loads(line[5:].strip())
                if "sequence" in data:
                    progress_events.append(data)

    assert len(progress_events) == 3
    assert progress_events[0]["sequence"] == 1
    assert progress_events[1]["sequence"] == 2
    assert progress_events[2]["sequence"] == 3

    has_complete = any("event: complete" in msg for msg in lines)
    assert has_complete


@pytest.mark.asyncio
async def test_sse_after_sequence(client: AsyncClient, session: AsyncSession):
    proj_id = "sse-3"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="AfterSeq Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)

    await job_service.record_event_and_progress(session, job.id, 1, "init", "Inicio", 0)
    await job_service.record_event_and_progress(session, job.id, 2, "step", "Passo", 50)
    await job_service.complete_job(session, job.id, 3)

    lines = await _stream_until(client, job.id, "?after_sequence=1")

    progress_events = []
    for msg in lines:
        for line in msg.split("\n"):
            if line.startswith("data:"):
                data = json.loads(line[5:].strip())
                if "sequence" in data:
                    progress_events.append(data)

    assert len(progress_events) >= 2
    sequences = [e["sequence"] for e in progress_events]
    assert 1 not in sequences
    assert 2 in sequences
    assert 3 in sequences


@pytest.mark.asyncio
async def test_sse_terminal_event_no_id(client: AsyncClient, session: AsyncSession):
    proj_id = "sse-4"
    from src.models.project import Project
    session.add(Project(id=proj_id, name="Terminal Test"))
    await session.commit()

    job, _ = await job_service.create_job(session, proj_id)
    await job_service.complete_job(session, job.id, 1)

    lines = await _stream_until(client, job.id)

    terminal_msgs = [msg for msg in lines if "event: complete" in msg]
    assert len(terminal_msgs) >= 1
    has_id = any(line.strip().startswith("id:") for line in terminal_msgs[0].split("\n"))
    assert not has_id, "Terminal event should not have an id line"
