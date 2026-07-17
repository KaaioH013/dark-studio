"""PR #1 review fixes: fetch streaming, concurrent budget, tokens, checkpoint, DNS/ports."""

from __future__ import annotations

import asyncio
import gzip
import socket
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from openai import APIStatusError
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.llm.base import LLMUsage
from src.llm.errors import BillableValidationError
from src.llm.fake import FakeLLMProvider
from src.llm.openai_responses import OpenAILLMProvider
from src.llm.schemas import ScriptOutput
from src.models.cost_event import CostEvent
from src.models.project import Project
from src.research.fetch import SafeUrlFetcher
from src.research.url_safety import normalize_url, validate_url_for_fetch
from src.services import job_service
from src.services.cost_service import BudgetExceededError, estimate_tokens, reserve_budget
from src.worker.job_helpers import call_llm_budgeted
from tests.conftest import prepare_running_job


class _OkModel(BaseModel):
    ok: bool = True


@pytest.mark.asyncio
async def test_safe_url_fetcher_uses_stream_and_trust_env_false():
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {"content-type": "text/html"}

    async def _iter_bytes():
        yield b"<html><body>ok</body></html>"

    mock_response.aiter_bytes = _iter_bytes
    mock_response.aclose = AsyncMock()

    mock_stream_cm = MagicMock()
    mock_stream_cm.__aenter__ = AsyncMock(return_value=mock_response)
    mock_stream_cm.__aexit__ = AsyncMock(return_value=None)

    mock_client = AsyncMock()
    mock_client.stream = MagicMock(return_value=mock_stream_cm)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    with patch("src.research.fetch.httpx.AsyncClient", return_value=mock_client) as client_cls:
        with patch(
            "src.research.fetch.validate_url_for_fetch",
            return_value=("http://example.com", ["93.184.216.34"]),
        ):
            fetcher = SafeUrlFetcher(timeout_s=1.0, max_bytes=1024, max_redirects=0)
            result = await fetcher.fetch("http://example.com")

    assert result.error_code is None
    client_cls.assert_called_once()
    assert client_cls.call_args.kwargs["trust_env"] is False
    mock_client.stream.assert_called()


@pytest.mark.asyncio
async def test_large_gzip_response_interrupted_during_streaming():
    uncompressed = b"A" * 50_000
    compressed = gzip.compress(uncompressed)
    assert len(compressed) < 20_000

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/html",
                "content-encoding": "gzip",
                "content-length": str(len(compressed)),
            },
            content=compressed,
        )

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return original_client(*args, **kwargs)

    with patch("src.research.fetch.httpx.AsyncClient", side_effect=client_factory):
        with patch(
            "src.research.fetch.validate_url_for_fetch",
            return_value=("http://example.com/big", ["93.184.216.34"]),
        ):
            fetcher = SafeUrlFetcher(timeout_s=5.0, max_bytes=8_000, max_redirects=0)
            result = await fetcher.fetch("http://example.com/big")

    assert result.error_code == "RESPONSE_TOO_LARGE"
    assert result.body_bytes is None


@pytest.mark.asyncio
async def test_content_length_rejected_before_body_read():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html", "content-length": "999999"},
            content=b"should-not-matter",
        )

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        kwargs["transport"] = transport
        return original_client(*args, **kwargs)

    with patch("src.research.fetch.httpx.AsyncClient", side_effect=client_factory):
        with patch(
            "src.research.fetch.validate_url_for_fetch",
            return_value=("http://example.com/cl", ["93.184.216.34"]),
        ):
            fetcher = SafeUrlFetcher(timeout_s=5.0, max_bytes=100, max_redirects=0)
            result = await fetcher.fetch("http://example.com/cl")

    assert result.error_code == "RESPONSE_TOO_LARGE"


@pytest.mark.asyncio
async def test_concurrent_reserves_only_one_succeeds(engine):
    factory = async_sessionmaker(engine, expire_on_commit=False)
    project_id = str(uuid.uuid4())

    async with factory() as session:
        session.add(
            Project(
                id=project_id,
                name="Concurrent Budget",
                content_mode="factual",
                max_cost_usd=Decimal("1.00"),
            )
        )
        await session.commit()

    async def try_reserve(label: str):
        async with factory() as session:
            project = await session.get(Project, project_id)
            assert project is not None
            return await reserve_budget(
                session,
                project,
                job_id=None,
                provider="fake",
                model="fake",
                operation=f"op-{label}",
                estimated_cost=Decimal("0.60"),
            )

    results = await asyncio.gather(try_reserve("a"), try_reserve("b"), return_exceptions=True)
    successes = [r for r in results if isinstance(r, CostEvent)]
    failures = [r for r in results if isinstance(r, BudgetExceededError)]
    assert len(successes) == 1, results
    assert len(failures) == 1, results


@pytest.mark.asyncio
async def test_large_prompt_blocked_before_provider(session: AsyncSession, patch_session_factory):
    project = Project(
        id=str(uuid.uuid4()),
        name="Token Budget",
        content_mode="fictional",
        max_cost_usd=Decimal("0.0001"),
    )
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(
        session, project.id, job_type="generate_script", input_json={"run": "large-prompt"}
    )
    await prepare_running_job(session, job)

    llm = FakeLLMProvider()
    calls = {"n": 0}
    original = llm.generate_structured

    async def tracked(*a, **k):
        calls["n"] += 1
        return await original(*a, **k)

    llm.generate_structured = tracked  # type: ignore[method-assign]
    huge = "x" * 50_000
    with pytest.raises(BudgetExceededError):
        await call_llm_budgeted(
            session,
            project=project,
            job=job,
            heartbeat=None,
            operation="generate_script",
            llm=llm,
            prompt_name="generate_script",
            prompt_version="v1",
            system_instructions=huge,
            user_content=huge,
            response_model=_OkModel,
        )
    assert calls["n"] == 0
    assert estimate_tokens(huge) > 10_000


@pytest.mark.asyncio
async def test_llm_checkpoint_reuse_after_crash_before_artifact(
    session: AsyncSession, patch_session_factory
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Checkpoint",
        content_mode="fictional",
        max_cost_usd=Decimal("10"),
    )
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(
        session, project.id, job_type="generate_script", input_json={"run": "checkpoint"}
    )
    await prepare_running_job(session, job)

    llm = FakeLLMProvider()
    calls = {"n": 0}
    original = llm.generate_structured

    async def tracked(*a, **k):
        calls["n"] += 1
        return await original(*a, **k)

    llm.generate_structured = tracked  # type: ignore[method-assign]

    first = await call_llm_budgeted(
        session,
        project=project,
        job=job,
        heartbeat=None,
        operation="generate_script",
        llm=llm,
        prompt_name="generate_script",
        prompt_version="v1",
        system_instructions="sys",
        user_content="user",
        response_model=ScriptOutput,
        related_type="script",
        related_id=None,
    )
    assert calls["n"] == 1

    second = await call_llm_budgeted(
        session,
        project=project,
        job=job,
        heartbeat=None,
        operation="generate_script",
        llm=llm,
        prompt_name="generate_script",
        prompt_version="v1",
        system_instructions="sys",
        user_content="user",
        response_model=ScriptOutput,
        related_type="script",
        related_id=None,
    )
    assert calls["n"] == 1
    assert second.data.title == first.data.title


@pytest.mark.asyncio
async def test_billable_validation_error_commits_and_does_not_retry(
    session: AsyncSession, patch_session_factory
):
    project = Project(
        id=str(uuid.uuid4()),
        name="Validation",
        content_mode="fictional",
        max_cost_usd=Decimal("10"),
    )
    session.add(project)
    await session.commit()

    job, _ = await job_service.create_job(
        session, project.id, job_type="generate_script", input_json={"run": "validation"}
    )
    await prepare_running_job(session, job)

    class RaisingLLM:
        async def generate_structured(self, **kwargs):
            raise BillableValidationError(
                "invalid structured output",
                usage=LLMUsage(input_tokens=10, output_tokens=5, cached_input_tokens=0),
                response_id="resp_billable_invalid",
                actual_cost_usd=0.01,
            )

    with pytest.raises(BillableValidationError):
        await call_llm_budgeted(
            session,
            project=project,
            job=job,
            heartbeat=None,
            operation="generate_script",
            llm=RaisingLLM(),
            prompt_name="generate_script",
            prompt_version="v1",
            system_instructions="sys",
            user_content="user",
            response_model=_OkModel,
        )

    events = list((await session.execute(select(CostEvent).where(CostEvent.job_id == job.id))).scalars())
    assert len(events) == 1
    assert events[0].reservation_status == "committed"
    assert events[0].success is False
    assert events[0].error_code == "LLM_VALIDATION_ERROR"
    assert events[0].provider_request_id == "resp_billable_invalid"


@pytest.mark.asyncio
async def test_openai_provider_counts_http_calls_with_sdk_retries_disabled():
    class FakeResponses:
        def __init__(self):
            self.calls = 0

        async def create(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                req = httpx.Request("POST", "https://api.openai.com/v1/responses")
                resp = httpx.Response(503, request=req)
                raise APIStatusError("temp", response=resp, body=None)

            class Usage:
                input_tokens = 1
                output_tokens = 1
                input_tokens_details = None

            class Resp:
                id = "resp_ok"
                usage = Usage()
                status = "completed"
                incomplete_details = None
                output = []
                output_text = '{"ok": true}'

            return Resp()

    class FakeClient:
        def __init__(self):
            self.responses = FakeResponses()

    provider = OpenAILLMProvider(
        api_key="sk-test",
        model="gpt-test",
        max_retries=1,
        retry_base_delay=0.01,
        client=FakeClient(),  # type: ignore[arg-type]
    )
    result = await provider.generate_structured(
        prompt_name="generate_script",
        prompt_version="v1",
        system_instructions="s",
        user_content="u",
        response_model=_OkModel,
        max_output_tokens=100,
    )
    assert result.data.ok is True
    assert provider.http_call_count == 2


def test_dns_ipv4_only_succeeds_when_aaaa_fails(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family == socket.AF_INET:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        if family == socket.AF_INET6:
            raise socket.gaierror(socket.EAI_NONAME, "no AAAA")
        return []

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    _normalized, ips = validate_url_for_fetch("http://ipv4-only.example/path")
    assert "93.184.216.34" in ips


def test_dns_ipv6_only_succeeds_when_a_fails(monkeypatch):
    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        if family == socket.AF_INET:
            raise socket.gaierror(socket.EAI_NONAME, "no A")
        if family == socket.AF_INET6:
            return [
                (
                    socket.AF_INET6,
                    socket.SOCK_STREAM,
                    6,
                    "",
                    ("2606:2800:220:1:248:1893:25c8:1946", 0, 0, 0),
                )
            ]
        return []

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    _normalized, ips = validate_url_for_fetch("http://ipv6-only.example/path")
    assert any(":" in ip for ip in ips)


def test_normalize_keeps_http_443_and_https_80(monkeypatch):
    monkeypatch.setattr(
        "src.research.url_safety._resolve_and_validate_ips",
        lambda host: ["93.184.216.34"],
    )
    assert normalize_url("http://example.com:80/a") == "http://example.com/a"
    assert normalize_url("https://example.com:443/a") == "https://example.com/a"
    assert normalize_url("http://example.com:443/a") == "http://example.com:443/a"
    assert normalize_url("https://example.com:80/a") == "https://example.com:80/a"
    n443, _ = validate_url_for_fetch("http://example.com:443/a")
    assert ":443" in n443
    n80, _ = validate_url_for_fetch("https://example.com:80/a")
    assert ":80" in n80
