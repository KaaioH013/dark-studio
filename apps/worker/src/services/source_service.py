from __future__ import annotations

import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.project_pipeline_state import ProjectPipelineState
from ..models.research_claim import ResearchClaim
from ..models.research_claim_evidence import ResearchClaimEvidence
from ..models.research_pack import ResearchPack
from ..models.research_source import ResearchSource
from ..models.research_source_chunk import ResearchSourceChunk
from ..models.research_source_snapshot import ResearchSourceSnapshot
from ..models.script import Script
from ..research.fetch import ALLOWED_CONTENT_TYPES
from ..research.url_safety import UrlSafetyError, normalize_url, url_hash


class SourceServiceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def content_preview(text: str | None) -> str | None:
    if text is None:
        return None
    limit = settings.content_preview_chars
    if len(text) <= limit:
        return text
    return text[:limit]


def _validate_url_for_create(url: str) -> str:
    """Validate URL format without DNS resolution (full SSRF runs on fetch)."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()

    if scheme not in {"http", "https"}:
        raise SourceServiceError("SCHEME_NOT_ALLOWED", f"Scheme not allowed: {scheme!r}")

    if not parsed.netloc:
        raise SourceServiceError("INVALID_URL", f"Missing host in URL: {url!r}")

    if parsed.username or parsed.password:
        raise SourceServiceError("USERINFO_NOT_ALLOWED", "URLs with embedded credentials are blocked")

    host_part = parsed.netloc
    if "@" in host_part:
        raise SourceServiceError("USERINFO_NOT_ALLOWED", "URLs with embedded credentials are blocked")

    if host_part.startswith("["):
        end = host_part.find("]")
        if end == -1:
            raise SourceServiceError("INVALID_URL", f"Malformed IPv6 host: {host_part!r}")
        host = host_part[1:end]
        rest = host_part[end + 1 :]
        port = int(rest[1:]) if rest.startswith(":") else None
    elif ":" in host_part:
        host, port_str = host_part.rsplit(":", 1)
        port = int(port_str)
    else:
        host = host_part
        port = None

    if port is None:
        port = 443 if scheme == "https" else 80

    if port not in {80, 443}:
        raise SourceServiceError("PORT_NOT_ALLOWED", f"Port not allowed: {port}")

    lower_host = host.lower().rstrip(".")
    if lower_host in {"localhost"} or lower_host.endswith(".local"):
        raise SourceServiceError("HOST_BLOCKED", f"Blocked host: {host!r}")

    try:
        return normalize_url(url)
    except UrlSafetyError as exc:
        raise SourceServiceError(exc.code, str(exc)) from exc


async def _ensure_pipeline_state(session: AsyncSession, project_id: str) -> ProjectPipelineState:
    result = await session.execute(
        select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
    )
    state = result.scalar_one_or_none()
    if state is None:
        state = ProjectPipelineState(project_id=project_id)
        session.add(state)
        await session.flush()
    return state


async def _get_latest_snapshot(
    session: AsyncSession,
    source_id: str,
) -> ResearchSourceSnapshot | None:
    result = await session.execute(
        select(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source_id)
        .order_by(ResearchSourceSnapshot.version.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _snapshot_to_read(snapshot: ResearchSourceSnapshot) -> dict:
    return {
        "id": snapshot.id,
        "source_id": snapshot.source_id,
        "version": snapshot.version,
        "final_url": snapshot.final_url,
        "captured_at": snapshot.captured_at,
        "http_status": snapshot.http_status,
        "content_type": snapshot.content_type,
        "title": snapshot.title,
        "author": snapshot.author,
        "publisher": snapshot.publisher,
        "published_at": snapshot.published_at,
        "content_hash": snapshot.content_hash,
        "extraction_status": snapshot.extraction_status,
        "extraction_method": snapshot.extraction_method,
        "extractor_version": snapshot.extractor_version,
        "duplicate_of_snapshot_id": snapshot.duplicate_of_snapshot_id,
        "error_code": snapshot.error_code,
        "error_message": snapshot.error_message,
        "content_preview": content_preview(snapshot.content_text),
        "created_at": snapshot.created_at,
    }


async def add_sources(
    session: AsyncSession,
    project_id: str,
    urls: list[str],
) -> list[ResearchSource]:
    await _ensure_pipeline_state(session, project_id)
    results: list[ResearchSource] = []

    for url in urls:
        normalized = _validate_url_for_create(url)
        hash_value = url_hash(normalized)

        existing = await session.execute(
            select(ResearchSource).where(
                ResearchSource.project_id == project_id,
                ResearchSource.url_hash == hash_value,
            )
        )
        existing_source = existing.scalar_one_or_none()
        if existing_source is not None:
            results.append(existing_source)
            continue

        source = ResearchSource(
            id=str(uuid.uuid4()),
            project_id=project_id,
            original_url=url.strip(),
            normalized_url=normalized,
            url_hash=hash_value,
            status="candidate",
        )
        session.add(source)
        results.append(source)

    await session.commit()
    for source in results:
        await session.refresh(source)
    return results


async def list_sources(session: AsyncSession, project_id: str) -> list[dict]:
    result = await session.execute(
        select(ResearchSource)
        .where(ResearchSource.project_id == project_id)
        .order_by(ResearchSource.created_at.asc())
    )
    sources = list(result.scalars().all())
    items: list[dict] = []
    for source in sources:
        latest = await _get_latest_snapshot(session, source.id)
        latest_summary = None
        if latest is not None:
            latest_summary = {
                "status": latest.extraction_status,
                "title": latest.title,
                "content_hash": latest.content_hash,
                "content_preview": content_preview(latest.content_text),
            }
        items.append(
            {
                "id": source.id,
                "project_id": source.project_id,
                "original_url": source.original_url,
                "normalized_url": source.normalized_url,
                "status": source.status,
                "duplicate_of_source_id": source.duplicate_of_source_id,
                "latest_snapshot": latest_summary,
                "created_at": source.created_at,
            }
        )
    return items


async def get_source(session: AsyncSession, project_id: str, source_id: str) -> dict | None:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        return None

    snapshots_result = await session.execute(
        select(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source_id)
        .order_by(ResearchSourceSnapshot.version.desc())
    )
    snapshots = list(snapshots_result.scalars().all())
    latest_read = _snapshot_to_read(snapshots[0]) if snapshots else None

    return {
        "id": source.id,
        "project_id": source.project_id,
        "original_url": source.original_url,
        "normalized_url": source.normalized_url,
        "status": source.status,
        "duplicate_of_source_id": source.duplicate_of_source_id,
        "latest_snapshot": latest_read,
        "snapshots": [_snapshot_to_read(s) for s in snapshots],
        "created_at": source.created_at,
        "updated_at": source.updated_at,
    }


async def list_snapshots(
    session: AsyncSession,
    project_id: str,
    source_id: str,
) -> list[dict] | None:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        return None

    result = await session.execute(
        select(ResearchSourceSnapshot)
        .where(ResearchSourceSnapshot.source_id == source_id)
        .order_by(ResearchSourceSnapshot.version.desc())
    )
    return [_snapshot_to_read(s) for s in result.scalars().all()]


async def get_snapshot(
    session: AsyncSession,
    project_id: str,
    source_id: str,
    snapshot_id: str,
) -> dict | None:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        return None

    snapshot = await session.get(ResearchSourceSnapshot, snapshot_id)
    if snapshot is None or snapshot.source_id != source_id:
        return None
    return _snapshot_to_read(snapshot)


async def get_snapshot_content(
    session: AsyncSession,
    project_id: str,
    source_id: str,
    snapshot_id: str,
) -> dict | None:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        return None

    snapshot = await session.get(ResearchSourceSnapshot, snapshot_id)
    if snapshot is None or snapshot.source_id != source_id:
        return None

    return {
        "id": snapshot.id,
        "source_id": snapshot.source_id,
        "content_text": snapshot.content_text,
    }


async def list_chunks(
    session: AsyncSession,
    project_id: str,
    source_id: str,
    snapshot_id: str,
    offset: int = 0,
    limit: int = 50,
) -> dict | None:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        return None

    snapshot = await session.get(ResearchSourceSnapshot, snapshot_id)
    if snapshot is None or snapshot.source_id != source_id:
        return None

    count_result = await session.execute(
        select(func.count())
        .select_from(ResearchSourceChunk)
        .where(ResearchSourceChunk.snapshot_id == snapshot_id)
    )
    total = count_result.scalar() or 0

    result = await session.execute(
        select(ResearchSourceChunk)
        .where(ResearchSourceChunk.snapshot_id == snapshot_id)
        .order_by(ResearchSourceChunk.position.asc())
        .offset(offset)
        .limit(limit)
    )
    items = list(result.scalars().all())
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def _content_type_allowed(content_type: str | None) -> bool:
    if content_type is None:
        return False
    normalized = content_type.split(";", 1)[0].strip().lower()
    return normalized in ALLOWED_CONTENT_TYPES


async def _source_used_in_approved_pack(
    session: AsyncSession,
    project_id: str,
    source_id: str,
    pack_id: str,
) -> bool:
    result = await session.execute(
        select(ResearchClaimEvidence.claim_id)
        .join(ResearchClaim, ResearchClaim.id == ResearchClaimEvidence.claim_id)
        .join(
            ResearchSourceSnapshot,
            ResearchSourceSnapshot.id == ResearchClaimEvidence.snapshot_id,
        )
        .where(
            ResearchClaim.research_pack_id == pack_id,
            ResearchClaim.project_id == project_id,
            ResearchSourceSnapshot.source_id == source_id,
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _mark_pack_and_script_stale(
    session: AsyncSession,
    project_id: str,
    pack_id: str,
    reason: str,
) -> None:
    pack = await session.get(ResearchPack, pack_id)
    if pack is not None and pack.project_id == project_id:
        pack.is_stale = True
        pack.stale_at = _now()
        pack.stale_reason = reason

    scripts_result = await session.execute(
        select(Script).where(
            Script.project_id == project_id,
            Script.research_pack_id == pack_id,
            Script.status == "approved",
        )
    )
    for script in scripts_result.scalars().all():
        script.is_stale = True
        script.stale_at = _now()
        script.stale_reason = reason


async def update_source_status(
    session: AsyncSession,
    project_id: str,
    source_id: str,
    status: str,
) -> ResearchSource:
    source = await session.get(ResearchSource, source_id)
    if source is None or source.project_id != project_id:
        raise SourceServiceError("SOURCE_NOT_FOUND", "Source not found")

    if status == "approved":
        latest = await _get_latest_snapshot(session, source_id)
        if latest is None or latest.extraction_status != "ready":
            raise SourceServiceError(
                "SNAPSHOT_NOT_READY",
                "Source cannot be approved without a ready snapshot",
            )
        if not latest.content_hash:
            raise SourceServiceError(
                "MISSING_CONTENT_HASH",
                "Source cannot be approved without content hash",
            )
        content_len = len(latest.content_text or "")
        if content_len < settings.min_source_content_chars:
            raise SourceServiceError(
                "CONTENT_TOO_SHORT",
                f"Content must be at least {settings.min_source_content_chars} characters",
            )
        if not _content_type_allowed(latest.content_type):
            raise SourceServiceError(
                "CONTENT_TYPE_NOT_ALLOWED",
                f"Content-Type not allowed: {latest.content_type}",
            )
        source.status = "approved"
    elif status == "rejected":
        if source.status == "approved":
            state = await session.execute(
                select(ProjectPipelineState).where(ProjectPipelineState.project_id == project_id)
            )
            pipeline = state.scalar_one_or_none()
            if pipeline and pipeline.current_approved_research_pack_id:
                used = await _source_used_in_approved_pack(
                    session,
                    project_id,
                    source_id,
                    pipeline.current_approved_research_pack_id,
                )
                if used:
                    await _mark_pack_and_script_stale(
                        session,
                        project_id,
                        pipeline.current_approved_research_pack_id,
                        f"Approved source rejected: {source.original_url}",
                    )
        source.status = "rejected"
    else:
        raise SourceServiceError("INVALID_STATUS", f"Invalid status: {status!r}")

    source.updated_at = _now()
    await session.commit()
    await session.refresh(source)
    return source
