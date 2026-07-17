from __future__ import annotations

import asyncio
import logging
from decimal import Decimal
from typing import Any, TypeVar

import httpx
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

from ..config import settings
from .base import LLMResult, LLMUsage

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_SIX_PLACES = Decimal("0.000001")


def _estimate_cost_usd(usage: LLMUsage) -> float:
    billable_input = max(usage.input_tokens - usage.cached_input_tokens, 0)
    cost = (
        Decimal(billable_input) * Decimal(str(settings.llm_input_price_per_million)) / Decimal(1_000_000)
        + Decimal(usage.cached_input_tokens)
        * Decimal(str(settings.llm_cached_input_price_per_million))
        / Decimal(1_000_000)
        + Decimal(usage.output_tokens)
        * Decimal(str(settings.llm_output_price_per_million))
        / Decimal(1_000_000)
    )
    return float(cost.quantize(_SIX_PLACES))


def _prepare_openai_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    schema.setdefault("additionalProperties", False)
    return schema


def _extract_usage(response: Any) -> LLMUsage:
    usage_obj = getattr(response, "usage", None)
    if usage_obj is None:
        return LLMUsage(input_tokens=0, output_tokens=0, cached_input_tokens=0)

    input_tokens = int(getattr(usage_obj, "input_tokens", 0) or 0)
    output_tokens = int(getattr(usage_obj, "output_tokens", 0) or 0)
    cached = 0
    input_details = getattr(usage_obj, "input_tokens_details", None)
    if input_details is not None:
        cached = int(getattr(input_details, "cached_tokens", 0) or 0)
    return LLMUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached,
    )


def _extract_response_id(response: Any) -> str | None:
    response_id = getattr(response, "id", None)
    return str(response_id) if response_id else None


def _is_refusal(response: Any) -> bool:
    status = getattr(response, "status", None)
    if status in ("incomplete", "failed", "cancelled"):
        return True

    incomplete_details = getattr(response, "incomplete_details", None)
    if incomplete_details is not None:
        reason = getattr(incomplete_details, "reason", None)
        if reason in ("content_filter", "max_output_tokens", "refusal"):
            return True

    for item in getattr(response, "output", []) or []:
        if getattr(item, "type", None) == "message":
            for content in getattr(item, "content", []) or []:
                if getattr(content, "type", None) == "refusal":
                    return True
    return False


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, (APIConnectionError, RateLimitError, httpx.TransportError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code in _RETRYABLE_STATUS_CODES
    return False


class OpenAILLMProvider:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        max_retries: int | None = None,
        retry_base_delay: float | None = None,
        client: AsyncOpenAI | None = None,
    ) -> None:
        if not api_key:
            raise RuntimeError("OpenAI disabled: OPENAI_API_KEY required")
        if not model:
            raise RuntimeError("OpenAI disabled: LLM_MODEL required")

        self._client = client or AsyncOpenAI(
            api_key=api_key,
            timeout=settings.llm_timeout_s,
        )
        self._model = model
        self._max_retries = max_retries if max_retries is not None else settings.llm_max_retries
        self._retry_base_delay = (
            retry_base_delay
            if retry_base_delay is not None
            else settings.llm_retry_base_delay_seconds
        )

    def __repr__(self) -> str:
        return (
            f"OpenAILLMProvider(model={self._model!r}, "
            f"max_retries={self._max_retries}, "
            f"retry_base_delay={self._retry_base_delay})"
        )

    async def generate_structured(
        self,
        *,
        prompt_name: str,
        prompt_version: str,
        system_instructions: str,
        user_content: str,
        response_model: type[T],
        request_metadata: dict | None = None,
    ) -> LLMResult[T]:
        metadata = dict(request_metadata or {})
        metadata.setdefault("prompt_name", prompt_name)
        metadata.setdefault("prompt_version", prompt_version)

        last_error: Exception | None = None
        total_attempts = self._max_retries + 1
        for attempt in range(total_attempts):
            try:
                response, data = await self._call_once(
                    system_instructions=system_instructions,
                    user_content=user_content,
                    response_model=response_model,
                )
                if _is_refusal(response):
                    raise ValueError("OpenAI response was incomplete or refused")
                usage = _extract_usage(response)
                cost = _estimate_cost_usd(usage)
                response_id = _extract_response_id(response)
                metadata["provider_request_id"] = response_id
                metadata["attempt"] = attempt + 1
                return LLMResult(
                    data=data,
                    usage=usage,
                    estimated_cost_usd=cost,
                    actual_cost_usd=cost,
                    provider="openai",
                    model=self._model,
                    response_id=response_id,
                    request_metadata=metadata,
                )
            except ValidationError:
                raise
            except ValueError:
                raise
            except Exception as exc:
                last_error = exc
                if not _is_retryable(exc) or attempt >= total_attempts - 1:
                    raise
                delay = self._retry_base_delay * (2**attempt)
                logger.warning(
                    "OpenAI retry %s/%s for %s after %s: %s",
                    attempt + 1,
                    self._max_retries,
                    prompt_name,
                    type(exc).__name__,
                    exc,
                )
                await asyncio.sleep(delay)

        assert last_error is not None
        raise last_error

    async def _call_once(
        self,
        *,
        system_instructions: str,
        user_content: str,
        response_model: type[T],
    ) -> tuple[Any, T]:
        input_messages = [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": user_content},
        ]
        request_kwargs = {
            "model": self._model,
            "input": input_messages,
            "temperature": settings.llm_temperature,
        }

        if hasattr(self._client.responses, "parse"):
            response = await self._client.responses.parse(
                **request_kwargs,
                text_format=response_model,
            )
            parsed = getattr(response, "output_parsed", None)
            if parsed is None:
                raise ValidationError.from_exception_data(
                    title=response_model.__name__,
                    line_errors=[],
                )
            if not isinstance(parsed, response_model):
                data = response_model.model_validate(parsed)
            else:
                data = parsed
            return response, data

        schema = _prepare_openai_schema(response_model)
        response = await self._client.responses.create(
            **request_kwargs,
            text={
                "format": {
                    "type": "json_schema",
                    "name": response_model.__name__,
                    "schema": schema,
                    "strict": True,
                }
            },
        )

        output_text = getattr(response, "output_text", None)
        if not output_text:
            raise ValueError("OpenAI response contained no output_text")
        data = response_model.model_validate_json(output_text)
        return response, data
