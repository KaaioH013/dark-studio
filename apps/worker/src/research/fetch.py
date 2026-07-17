"""Safe HTTP fetcher with manual redirect handling and streaming response limits."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from ..config import settings
from .url_safety import UrlSafetyError, resolve_redirect_url, validate_url_for_fetch

ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/plain",
    }
)


@dataclass(frozen=True)
class FetchResult:
    final_url: str | None
    status_code: int | None
    content_type: str | None
    body_bytes: bytes | None
    error_code: str | None
    error_message: str | None


class SafeUrlFetcher:
    """Fetch URLs with SSRF checks on every redirect hop."""

    def __init__(
        self,
        *,
        timeout_s: float | None = None,
        max_bytes: int | None = None,
        max_redirects: int | None = None,
    ) -> None:
        self.timeout_s = timeout_s if timeout_s is not None else settings.fetch_timeout_s
        self.max_bytes = max_bytes if max_bytes is not None else settings.fetch_max_bytes
        self.max_redirects = max_redirects if max_redirects is not None else settings.fetch_max_redirects

    async def fetch(self, url: str) -> FetchResult:
        current_url = url
        redirects = 0

        async with httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout_s),
        ) as client:
            while True:
                try:
                    normalized, _resolved = validate_url_for_fetch(current_url)
                except UrlSafetyError as exc:
                    return FetchResult(
                        final_url=current_url,
                        status_code=None,
                        content_type=None,
                        body_bytes=None,
                        error_code=exc.code,
                        error_message=str(exc),
                    )

                try:
                    async with client.stream("GET", normalized) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location")
                            if not location:
                                return FetchResult(
                                    final_url=normalized,
                                    status_code=response.status_code,
                                    content_type=None,
                                    body_bytes=None,
                                    error_code="REDIRECT_NO_LOCATION",
                                    error_message="Redirect response missing Location header",
                                )

                            redirects += 1
                            if redirects > self.max_redirects:
                                return FetchResult(
                                    final_url=normalized,
                                    status_code=response.status_code,
                                    content_type=None,
                                    body_bytes=None,
                                    error_code="TOO_MANY_REDIRECTS",
                                    error_message=f"Exceeded maximum redirects ({self.max_redirects})",
                                )

                            current_url = resolve_redirect_url(normalized, location)
                            continue

                        content_length = _parse_content_length(response.headers.get("content-length"))
                        if content_length is not None and content_length > self.max_bytes:
                            return FetchResult(
                                final_url=normalized,
                                status_code=response.status_code,
                                content_type=_normalize_content_type(
                                    response.headers.get("content-type")
                                ),
                                body_bytes=None,
                                error_code="RESPONSE_TOO_LARGE",
                                error_message=(
                                    f"Content-Length {content_length} exceeds limit {self.max_bytes}"
                                ),
                            )

                        content_type = _normalize_content_type(
                            response.headers.get("content-type")
                        )
                        if content_type is not None and not _content_type_allowed(content_type):
                            return FetchResult(
                                final_url=normalized,
                                status_code=response.status_code,
                                content_type=content_type,
                                body_bytes=None,
                                error_code="CONTENT_TYPE_NOT_ALLOWED",
                                error_message=f"Content-Type not allowed: {content_type}",
                            )

                        body, too_large = await _read_body_limited(response, self.max_bytes)
                        if too_large:
                            return FetchResult(
                                final_url=normalized,
                                status_code=response.status_code,
                                content_type=content_type,
                                body_bytes=None,
                                error_code="RESPONSE_TOO_LARGE",
                                error_message=f"Response exceeded {self.max_bytes} bytes",
                            )

                        return FetchResult(
                            final_url=normalized,
                            status_code=response.status_code,
                            content_type=content_type,
                            body_bytes=body,
                            error_code=None,
                            error_message=None,
                        )
                except httpx.TimeoutException:
                    return FetchResult(
                        final_url=normalized,
                        status_code=None,
                        content_type=None,
                        body_bytes=None,
                        error_code="FETCH_TIMEOUT",
                        error_message=f"Request timed out after {self.timeout_s}s",
                    )
                except httpx.HTTPError as exc:
                    return FetchResult(
                        final_url=normalized,
                        status_code=None,
                        content_type=None,
                        body_bytes=None,
                        error_code="FETCH_NETWORK_ERROR",
                        error_message=str(exc),
                    )


def _normalize_content_type(value: str | None) -> str | None:
    if not value:
        return None
    return value.split(";", 1)[0].strip().lower()


def _content_type_allowed(content_type: str) -> bool:
    return content_type in ALLOWED_CONTENT_TYPES


def _parse_content_length(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        length = int(value.strip())
    except ValueError:
        return None
    if length < 0:
        return None
    return length


async def _read_body_limited(response: httpx.Response, max_bytes: int) -> tuple[bytes | None, bool]:
    """Read response body with a hard cap on *decompressed* byte count."""
    chunks: list[bytes] = []
    total = 0

    try:
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > max_bytes:
                await response.aclose()
                return None, True
            chunks.append(chunk)
    except httpx.StreamClosed:
        pass

    return b"".join(chunks), False
