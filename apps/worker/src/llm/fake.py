from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from pydantic import BaseModel

from ..services.text_chunking import UNTRUSTED_BEGIN, UNTRUSTED_END
from .base import LLMResult, LLMUsage
from .schemas import (
    ClaimEvidenceOutput,
    ClaimOutput,
    ConsolidatePackOutput,
    ConsolidatedClaimOutput,
    ScriptOutput,
    ScriptSectionOutput,
    SectionOutput,
    SourceClaimsOutput,
)

T = TypeVar("T", bound=BaseModel)

ResponseFactory = Callable[[str, str, str, type[T], dict | None], T | Awaitable[T]]

_FALLBACK_EXCERPT = (
    "This is a comprehensive fake article used for Marco 2 pipeline tests."
)


def _unwrap_untrusted(user: str) -> str:
    start = user.find(UNTRUSTED_BEGIN)
    end = user.find(UNTRUSTED_END)
    if start >= 0 and end > start:
        return user[start + len(UNTRUSTED_BEGIN) : end].strip()
    return user


def _pick_excerpt_from_user(user: str) -> str:
    """Return a real substring from chunk text so FakeLLM evidences can be anchored."""
    body = _unwrap_untrusted(user)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        payload = None

    chunk_text = ""
    if isinstance(payload, dict):
        chunks = payload.get("chunks")
        if isinstance(chunks, list) and chunks:
            first = chunks[0]
            if isinstance(first, dict):
                chunk_text = str(first.get("text") or "")
        if not chunk_text:
            # consolidate payload: nested per-source claim evidences already present
            sources = payload.get("sources")
            if isinstance(sources, list) and sources:
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    claims = (source.get("claims") or {}).get("claims") or []
                    for claim in claims:
                        for evidence in claim.get("evidences") or []:
                            excerpt = (evidence.get("evidence_excerpt") or "").strip()
                            if excerpt:
                                return excerpt

    if not chunk_text:
        # Last resort: first substantial sentence-like span from raw user text
        cleaned = re.sub(r"\s+", " ", body).strip()
        if len(cleaned) >= 40:
            words = cleaned.split()
            return " ".join(words[:14])[:220]
        return _FALLBACK_EXCERPT

    words = chunk_text.split()
    excerpt = " ".join(words[:14]) if words else chunk_text[:220]
    excerpt = excerpt.strip()
    return excerpt or _FALLBACK_EXCERPT


def _default_source_claims(user: str) -> SourceClaimsOutput:
    excerpt = _pick_excerpt_from_user(user)
    return SourceClaimsOutput(
        claims=[
            ClaimOutput(
                statement="The source describes a notable event relevant to the project topic.",
                claim_type="fact",
                support_status="supported",
                confidence=0.82,
                evidences=[
                    ClaimEvidenceOutput(
                        evidence_excerpt=excerpt,
                        chunk_position=0,
                    )
                ],
            )
        ]
    )


def _default_consolidate(_user: str) -> ConsolidatePackOutput:
    return ConsolidatePackOutput(
        claims=[
            ConsolidatedClaimOutput(
                statement="The source describes a notable event relevant to the project topic.",
                claim_type="fact",
                support_status="supported",
                confidence=0.82,
                source_indices=[0],
            )
        ],
        unresolved_questions=["What additional context would strengthen this claim?"],
        confidence=0.78,
    )


def _default_script(_user: str) -> ScriptOutput:
    return ScriptOutput(
        title="Draft Script",
        sections=[
            ScriptSectionOutput(
                section_type="hook",
                title="Opening",
                narration="Have you ever wondered what really happened? Today we unpack the story.",
                narrative_goal="Capture attention and frame the topic.",
                claim_indices=[0],
            ),
            ScriptSectionOutput(
                section_type="body",
                title="Main narrative",
                narration="The evidence points to a compelling sequence of events worth exploring.",
                narrative_goal="Deliver core facts with clarity.",
                claim_indices=[0],
            ),
            ScriptSectionOutput(
                section_type="outro",
                title="Closing",
                narration="That is the story for now. Subscribe for more deep dives.",
                narrative_goal="Close with a clear takeaway.",
                claim_indices=[],
            ),
        ],
    )


def _default_section(_user: str) -> SectionOutput:
    return SectionOutput(
        section_type="body",
        title="Regenerated section",
        narration="This regenerated section reframes the narrative while staying aligned with the research.",
        narrative_goal="Refresh the section with improved clarity.",
        claim_ids=[],
    )


_DEFAULT_FACTORIES: dict[str, Callable[[str], BaseModel]] = {
    "extract_claims_from_source": _default_source_claims,
    "consolidate_research_pack": _default_consolidate,
    "generate_script": _default_script,
    "regenerate_section": _default_section,
}


class FakeLLMProvider:
    """Offline LLM provider for tests and local development."""

    def __init__(
        self,
        *,
        response_factory: ResponseFactory | None = None,
        canned_responses: deque[BaseModel] | list[BaseModel] | None = None,
    ) -> None:
        self._response_factory = response_factory
        self._canned: deque[BaseModel] = deque(canned_responses or [])

    async def generate_structured(
        self,
        *,
        prompt_name: str,
        prompt_version: str,
        system_instructions: str,
        user_content: str,
        response_model: type[T],
        request_metadata: dict | None = None,
        max_output_tokens: int | None = None,
    ) -> LLMResult[T]:
        metadata = dict(request_metadata or {})
        if max_output_tokens is not None:
            metadata.setdefault("max_output_tokens", max_output_tokens)
        metadata.setdefault("prompt_name", prompt_name)
        metadata.setdefault("prompt_version", prompt_version)

        raw: Any
        if self._canned:
            raw = self._canned.popleft()
        elif self._response_factory is not None:
            raw = self._response_factory(
                prompt_name,
                prompt_version,
                user_content,
                response_model,
                request_metadata,
            )
            if hasattr(raw, "__await__"):
                raw = await raw
        else:
            factory = _DEFAULT_FACTORIES.get(prompt_name)
            if factory is None:
                raise ValueError(f"No fake response configured for prompt: {prompt_name}")
            raw = factory(user_content)

        if not isinstance(raw, response_model):
            data = response_model.model_validate(raw)
        else:
            data = raw

        usage = LLMUsage(input_tokens=128, output_tokens=64, cached_input_tokens=0)
        return LLMResult(
            data=data,
            usage=usage,
            estimated_cost_usd=0.0,
            actual_cost_usd=0.0,
            provider="fake",
            model="fake",
            response_id=f"fake-{prompt_name}-{prompt_version}",
            request_metadata=metadata,
        )
