from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .. import database
from ..models.research_source import ResearchSource
from ..models.research_source_chunk import ResearchSourceChunk
from ..models.research_source_snapshot import ResearchSourceSnapshot
from ..services import job_service
from ..services.source_fetch import fetch_source
from ..services.text_chunking import chunk_text, content_hash, normalize_content_text
from ..services.versioning import allocate_next_version
from .job_helpers import ensure_lease, fail_if_cancelled
from .lease_heartbeat import lease_heartbeat

PROMPT_VERSION = "v1"


def _load_checkpoint(job) -> tuple[list[str], set[str], dict[str, str]]:
    output = job.output_json or {}
    snapshot_ids = list(output.get("snapshot_ids") or [])
    completed_source_ids = set(output.get("completed_source_ids") or [])
    failed_sources = dict(output.get("failed_sources") or {})
    return snapshot_ids, completed_source_ids, failed_sources


async def _save_checkpoint(
    session: AsyncSession,
    job,
    *,
    seq: int,
    snapshot_ids: list[str],
    completed_source_ids: set[str],
    failed_sources: dict[str, str],
    progress_percent: int,
) -> None:
    output_json = {
        "snapshot_ids": snapshot_ids,
        "completed_source_ids": sorted(completed_source_ids),
        "failed_sources": failed_sources,
        "source_ids": list((job.input_json or {}).get("source_ids") or []),
    }
    job.output_json = output_json
    await job_service.record_event_and_progress(
        session,
        job.id,
        seq,
        operation="extract_checkpoint",
        label="Extraction checkpoint saved",
        progress_percent=progress_percent,
        data={
            "completed": len(completed_source_ids),
            "failed": len(failed_sources),
        },
    )


async def handle_extract_research_sources(session: AsyncSession, job) -> None:
    input_json = job.input_json or {}
    source_ids: list[str] = list(input_json.get("source_ids") or [])
    if not source_ids:
        await job_service.fail_job(
            session,
            job.id,
            1,
            error_code="INVALID_INPUT",
            error_message="source_ids is required",
        )
        return

    snapshot_ids, _checkpoint_completed, failed_sources = _load_checkpoint(job)

    # Completed = sources with a snapshot for this job only. Failed sources stay retryable.
    completed_source_ids: set[str] = set()
    existing_result = await session.execute(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.extraction_job_id == job.id
        )
    )
    for existing_snapshot in existing_result.scalars():
        completed_source_ids.add(existing_snapshot.source_id)
        failed_sources.pop(existing_snapshot.source_id, None)
        if existing_snapshot.id not in snapshot_ids:
            snapshot_ids.append(existing_snapshot.id)

    pending_source_ids = [sid for sid in source_ids if sid not in completed_source_ids]
    if not pending_source_ids and snapshot_ids:
        output_json = {
            "snapshot_ids": snapshot_ids,
            "completed_source_ids": sorted(completed_source_ids),
            "failed_sources": failed_sources,
            "source_ids": source_ids,
        }
        await job_service.complete_job(
            session,
            job.id,
            await job_service.next_event_sequence(session, job.id),
            output_json=output_json,
        )
        return

    seq = await job_service.next_event_sequence(session, job.id)
    session_factory = database.get_session_factory()
    total = len(source_ids)

    async with lease_heartbeat(session_factory, job.id) as heartbeat:
        for index, source_id in enumerate(source_ids):
            if source_id in completed_source_ids:
                continue

            await fail_if_cancelled(session, job, seq)
            await ensure_lease(session, job.id)
            await heartbeat.check_owned()

            source = await session.get(ResearchSource, source_id)
            if source is None or source.project_id != job.project_id:
                await job_service.fail_job(
                    session,
                    job.id,
                    seq,
                    error_code="SOURCE_NOT_FOUND",
                    error_message=f"Source not found: {source_id}",
                )
                return

            await job_service.record_event_and_progress(
                session,
                job.id,
                seq,
                operation="fetch_source",
                label=f"Fetching source {index + 1}/{total}",
                progress_percent=int((index / total) * 90),
                data={"source_id": source_id},
            )
            seq += 1

            try:
                fetched = await fetch_source(source.normalized_url or source.original_url)
            except Exception as exc:
                # Keep transient failures retryable: do not mark as completed.
                failed_sources[source_id] = str(exc)
                await _save_checkpoint(
                    session,
                    job,
                    seq=seq,
                    snapshot_ids=snapshot_ids,
                    completed_source_ids=completed_source_ids,
                    failed_sources=failed_sources,
                    progress_percent=int(((index + 1) / total) * 90),
                )
                seq += 1
                await session.commit()
                continue

            await ensure_lease(session, job.id)
            await heartbeat.check_owned()

            normalized = normalize_content_text(fetched.content_text)
            hash_value = content_hash(normalized)

            duplicate_snapshot_id = await _find_duplicate_snapshot(
                session,
                project_id=job.project_id,
                content_hash_value=hash_value,
            )

            snapshot = await _get_or_create_snapshot(
                session,
                source=source,
                job_id=job.id,
                fetched=fetched,
                normalized=normalized,
                hash_value=hash_value,
                duplicate_snapshot_id=duplicate_snapshot_id,
            )

            if snapshot.extraction_status == "ready":
                existing_chunks = await session.execute(
                    select(ResearchSourceChunk.id).where(
                        ResearchSourceChunk.snapshot_id == snapshot.id
                    )
                )
                if existing_chunks.first() is None:
                    text_chunks = chunk_text(normalized)
                    for chunk in text_chunks:
                        session.add(
                            ResearchSourceChunk(
                                id=str(uuid.uuid4()),
                                snapshot_id=snapshot.id,
                                position=chunk.position,
                                content_text=chunk.content_text,
                                content_hash=chunk.content_hash,
                                token_count=chunk.token_count,
                            )
                        )

            source.status = source.status or "candidate"
            if snapshot.id not in snapshot_ids:
                snapshot_ids.append(snapshot.id)
            completed_source_ids.add(source_id)
            failed_sources.pop(source_id, None)

            await _save_checkpoint(
                session,
                job,
                seq=seq,
                snapshot_ids=snapshot_ids,
                completed_source_ids=completed_source_ids,
                failed_sources=failed_sources,
                progress_percent=int(((index + 1) / total) * 90),
            )
            seq += 1
            await session.commit()

    if not snapshot_ids:
        first_error = next(iter(failed_sources.values()), "All source fetches failed")
        await job_service.fail_job(
            session,
            job.id,
            seq,
            error_code="FETCH_FAILED",
            error_message=first_error,
        )
        return

    output = {
        "snapshot_ids": snapshot_ids,
        "completed_source_ids": sorted(completed_source_ids),
        "failed_sources": failed_sources,
        "source_ids": source_ids,
    }
    await job_service.complete_job(session, job.id, seq, output_json=output)


async def _get_or_create_snapshot(
    session: AsyncSession,
    *,
    source: ResearchSource,
    job_id: str,
    fetched,
    normalized: str,
    hash_value: str,
    duplicate_snapshot_id: str | None,
) -> ResearchSourceSnapshot:
    existing_result = await session.execute(
        select(ResearchSourceSnapshot).where(
            ResearchSourceSnapshot.source_id == source.id,
            ResearchSourceSnapshot.extraction_job_id == job_id,
        )
    )
    existing = existing_result.scalar_one_or_none()
    if existing is not None:
        return existing

    for attempt in range(5):
        version = await allocate_next_version(
            session,
            ResearchSourceSnapshot,
            filter_column=ResearchSourceSnapshot.source_id,
            filter_value=source.id,
        )
        snapshot = ResearchSourceSnapshot(
            id=str(uuid.uuid4()),
            source_id=source.id,
            extraction_job_id=job_id,
            version=version,
            final_url=fetched.final_url,
            http_status=fetched.http_status,
            content_type=fetched.content_type,
            title=fetched.title,
            author=getattr(fetched, "author", None),
            publisher=getattr(fetched, "publisher", None),
            published_at=getattr(fetched, "published_at", None),
            content_text=normalized,
            content_hash=hash_value,
            extraction_status="ready",
            extraction_method=getattr(fetched, "extraction_method", "trafilatura"),
            extractor_version=getattr(fetched, "extractor_version", settings.extractor_version),
            duplicate_of_snapshot_id=duplicate_snapshot_id,
        )
        session.add(snapshot)
        try:
            await session.flush()
            return snapshot
        except IntegrityError:
            await session.rollback()
            retry_result = await session.execute(
                select(ResearchSourceSnapshot).where(
                    ResearchSourceSnapshot.source_id == source.id,
                    ResearchSourceSnapshot.extraction_job_id == job_id,
                )
            )
            retry_existing = retry_result.scalar_one_or_none()
            if retry_existing is not None:
                return retry_existing
            if attempt >= 4:
                raise

    raise RuntimeError("Unable to create or reuse snapshot")


async def _find_duplicate_snapshot(
    session: AsyncSession,
    *,
    project_id: str,
    content_hash_value: str,
) -> str | None:
    result = await session.execute(
        select(ResearchSourceSnapshot.id)
        .join(ResearchSource, ResearchSource.id == ResearchSourceSnapshot.source_id)
        .where(
            ResearchSource.project_id == project_id,
            ResearchSourceSnapshot.content_hash == content_hash_value,
            ResearchSourceSnapshot.duplicate_of_snapshot_id.is_(None),
        )
        .order_by(ResearchSourceSnapshot.created_at.asc())
        .limit(1)
    )
    row = result.scalar_one_or_none()
    return row
