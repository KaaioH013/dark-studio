"""Deterministic text chunking with context budget enforcement."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


class ContextBudgetExceeded(Exception):
    """Raised when required context exceeds the configured token budget."""

    error_code = "CONTEXT_BUDGET_EXCEEDED"

    def __init__(
        self,
        message: str = "Context token budget exceeded",
        *,
        total_tokens: int | None = None,
        max_tokens: int | None = None,
    ) -> None:
        self.total_tokens = total_tokens
        self.max_tokens = max_tokens
        super().__init__(message)


@dataclass(frozen=True)
class Chunk:
    position: int
    content_text: str
    content_hash: str
    token_count: int
    source_id: str | None = None


def approximate_token_count(text: str) -> int:
    return max(1, len(text) // 4)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chunk_text(
    text: str,
    max_chars: int,
    overlap: int,
    max_chunks: int,
) -> list[Chunk]:
    """Split *text* into overlapping chunks with deterministic boundaries."""
    normalized = text.strip()
    if not normalized:
        return []

    if max_chars <= 0:
        raise ValueError("max_chars must be positive")
    if overlap < 0:
        raise ValueError("overlap must be non-negative")
    if overlap >= max_chars:
        raise ValueError("overlap must be smaller than max_chars")
    if max_chunks <= 0:
        return []

    chunks: list[Chunk] = []
    start = 0
    length = len(normalized)

    while start < length and len(chunks) < max_chunks:
        end = min(start + max_chars, length)
        if end < length:
            split_at = normalized.rfind(" ", start, end)
            if split_at > start:
                end = split_at

        piece = normalized[start:end].strip()
        if piece:
            chunks.append(
                Chunk(
                    position=len(chunks),
                    content_text=piece,
                    content_hash=content_hash(piece),
                    token_count=approximate_token_count(piece),
                )
            )

        if end >= length:
            break

        next_start = end - overlap if end - overlap > start else end
        if next_start <= start:
            next_start = end
        start = next_start

    return chunks


def select_chunks_within_budget(
    chunks_by_source: dict[str, list[Chunk]],
    max_tokens: int,
    *,
    max_chunks_per_source: int | None = None,
    strict: bool = False,
) -> list[Chunk]:
    """Select chunks deterministically (source id, then position) within *max_tokens*.

    When *strict* is ``True`` (e.g. pack build), raises :class:`ContextBudgetExceeded`
    if the full selection would exceed the budget instead of truncating.

    When *strict* is ``False``, truncates at the budget boundary without splitting
    individual chunks. If the first chunk of the first source alone exceeds the
    budget, always raises.
    """
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")

    ordered_sources = sorted(chunks_by_source.keys())
    all_chunks: list[Chunk] = []

    for source_id in ordered_sources:
        source_chunks = sorted(chunks_by_source[source_id], key=lambda c: c.position)
        if max_chunks_per_source is not None:
            source_chunks = source_chunks[:max_chunks_per_source]
        for chunk in source_chunks:
            all_chunks.append(
                Chunk(
                    position=chunk.position,
                    content_text=chunk.content_text,
                    content_hash=chunk.content_hash,
                    token_count=chunk.token_count,
                    source_id=source_id,
                )
            )

    if not all_chunks:
        return []

    if all_chunks[0].token_count > max_tokens:
        raise ContextBudgetExceeded(
            "First chunk exceeds context token budget",
            total_tokens=all_chunks[0].token_count,
            max_tokens=max_tokens,
        )

    total_tokens = sum(c.token_count for c in all_chunks)
    if strict and total_tokens > max_tokens:
        raise ContextBudgetExceeded(
            "Total selected chunks exceed context token budget",
            total_tokens=total_tokens,
            max_tokens=max_tokens,
        )

    selected: list[Chunk] = []
    used = 0
    for chunk in all_chunks:
        if used + chunk.token_count > max_tokens:
            break
        selected.append(chunk)
        used += chunk.token_count

    return selected
