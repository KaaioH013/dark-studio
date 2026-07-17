"""Secure source fetch using SSRF-safe client + trafilatura extraction."""

from __future__ import annotations

from dataclasses import dataclass

from ..research.extract import extract_from_bytes
from ..research.fetch import SafeUrlFetcher
from ..research.url_safety import UrlSafetyError


@dataclass
class FetchedSource:
    final_url: str
    http_status: int
    content_type: str | None
    title: str | None
    author: str | None
    publisher: str | None
    published_at: object | None
    content_text: str
    extraction_method: str
    extractor_version: str
    extraction_status: str
    error_code: str | None = None
    error_message: str | None = None


async def fetch_source(url: str) -> FetchedSource:
    fetcher = SafeUrlFetcher()
    try:
        result = await fetcher.fetch(url)
    except UrlSafetyError as exc:
        raise ValueError(f"{exc.code}: {exc}") from exc

    if result.error_code:
        raise ValueError(f"{result.error_code}: {result.error_message}")

    extracted = extract_from_bytes(result.body_bytes or b"", result.content_type, result.final_url or url)
    if extracted.status != "ready" or not extracted.content_text:
        raise ValueError("Fetched source contained no extractable text")

    return FetchedSource(
        final_url=result.final_url or url,
        http_status=result.status_code or 0,
        content_type=result.content_type,
        title=extracted.title,
        author=extracted.author,
        publisher=extracted.publisher,
        published_at=extracted.published_at,
        content_text=extracted.content_text,
        extraction_method=extracted.method,
        extractor_version=extracted.version,
        extraction_status=extracted.status,
    )
