"""Content extraction from fetched bytes using trafilatura with fallbacks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from html import unescape
from importlib.metadata import version as pkg_version

import trafilatura

TRAFILATURA_VERSION = pkg_version("trafilatura")

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_STYLE_RE = re.compile(
    r"(?is)<(script|style|nav|noscript|iframe|object|embed|svg)[^>]*>.*?</\1>"
)
_HIDDEN_RE = re.compile(
    r'(?is)<[^>]+(?:hidden|aria-hidden\s*=\s*["\']true["\']|style\s*=\s*["\'][^"\']*display\s*:\s*none)[^>]*>.*?</[^>]+>'
)


@dataclass(frozen=True)
class ExtractResult:
    title: str | None
    author: str | None
    publisher: str | None
    published_at: datetime | None
    content_text: str
    method: str
    version: str
    status: str  # ready | empty


def extract_from_bytes(body: bytes, content_type: str | None, url: str) -> ExtractResult:
    """Extract readable text from response bytes."""
    mime = (content_type or "").split(";", 1)[0].strip().lower()

    if mime == "text/plain":
        text = _decode_plain(body)
        text = _normalize_whitespace(text)
        status = "ready" if len(text.strip()) >= 1 else "empty"
        return ExtractResult(
            title=None,
            author=None,
            publisher=None,
            published_at=None,
            content_text=text,
            method="plain_decode",
            version="builtin",
            status=status,
        )

    html = _decode_html(body)
    cleaned_html = _clean_html(html)

    metadata = trafilatura.extract_metadata(cleaned_html, default_url=url)
    extracted = trafilatura.extract(
        cleaned_html,
        url=url,
        include_comments=False,
        include_tables=True,
        favor_precision=True,
    )

    method = "trafilatura"
    version = TRAFILATURA_VERSION

    if extracted and len(extracted.strip()) >= 50:
        text = _normalize_whitespace(extracted)
        status = "ready" if text else "empty"
        return ExtractResult(
            title=_none_if_blank(getattr(metadata, "title", None)),
            author=_none_if_blank(getattr(metadata, "author", None)),
            publisher=_none_if_blank(getattr(metadata, "sitename", None)),
            published_at=_parse_date(getattr(metadata, "date", None)),
            content_text=text,
            method=method,
            version=version,
            status=status,
        )

    fallback_text = _strip_html_tags(cleaned_html)
    fallback_text = _normalize_whitespace(unescape(fallback_text))
    status = "ready" if len(fallback_text.strip()) >= 1 else "empty"

    return ExtractResult(
        title=_none_if_blank(getattr(metadata, "title", None)),
        author=_none_if_blank(getattr(metadata, "author", None)),
        publisher=_none_if_blank(getattr(metadata, "sitename", None)),
        published_at=_parse_date(getattr(metadata, "date", None)),
        content_text=fallback_text,
        method="html_tag_strip",
        version=version if extracted else "builtin",
        status=status,
    )


def _decode_plain(body: bytes) -> str:
    for encoding in ("utf-8", "latin-1"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


def _decode_html(body: bytes) -> str:
    return _decode_plain(body)


def _clean_html(html: str) -> str:
    html = _SCRIPT_STYLE_RE.sub(" ", html)
    html = _HIDDEN_RE.sub(" ", html)
    return html


def _strip_html_tags(html: str) -> str:
    return _TAG_RE.sub(" ", html)


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _none_if_blank(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    candidates = [value, value.replace("Z", "")]
    for candidate in candidates:
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            continue
    return None
