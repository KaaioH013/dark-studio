import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from ..database import get_session
from ..schemas.research import (
    ChunkPage,
    ChunkRead,
    SourceCreate,
    SourceDetail,
    SourceListItem,
    SourceStatusUpdate,
    SnapshotContentRead,
    SnapshotRead,
)
from ..services import source_service
from ..services.source_service import SourceServiceError

router = APIRouter(tags=["sources"])


@router.post(
    "/api/v1/projects/{project_id}/sources",
    response_model=list[SourceListItem],
    status_code=201,
)
async def create_sources(
    project_id: str,
    body: SourceCreate,
    session: AsyncSession = Depends(get_session),
):
    try:
        sources = await source_service.add_sources(session, project_id, body.urls)
    except SourceServiceError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=404, detail="Project not found")

    items = await source_service.list_sources(session, project_id)
    created_ids = {s.id for s in sources}
    return [item for item in items if item["id"] in created_ids]


@router.get(
    "/api/v1/projects/{project_id}/sources",
    response_model=list[SourceListItem],
)
async def list_sources(
    project_id: str,
    session: AsyncSession = Depends(get_session),
):
    return await source_service.list_sources(session, project_id)


@router.get(
    "/api/v1/projects/{project_id}/sources/{source_id}",
    response_model=SourceDetail,
)
async def get_source(
    project_id: str,
    source_id: str,
    session: AsyncSession = Depends(get_session),
):
    detail = await source_service.get_source(session, project_id, source_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return detail


@router.get(
    "/api/v1/projects/{project_id}/sources/{source_id}/snapshots",
    response_model=list[SnapshotRead],
)
async def list_snapshots(
    project_id: str,
    source_id: str,
    session: AsyncSession = Depends(get_session),
):
    snapshots = await source_service.list_snapshots(session, project_id, source_id)
    if snapshots is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return snapshots


@router.get(
    "/api/v1/projects/{project_id}/sources/{source_id}/snapshots/{snapshot_id}/content",
    response_model=SnapshotContentRead,
)
async def get_snapshot_content(
    project_id: str,
    source_id: str,
    snapshot_id: str,
    session: AsyncSession = Depends(get_session),
):
    content = await source_service.get_snapshot_content(
        session, project_id, source_id, snapshot_id
    )
    if content is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return content


@router.get(
    "/api/v1/projects/{project_id}/sources/{source_id}/snapshots/{snapshot_id}/chunks",
    response_model=ChunkPage,
)
async def list_chunks(
    project_id: str,
    source_id: str,
    snapshot_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    page = await source_service.list_chunks(
        session, project_id, source_id, snapshot_id, offset=offset, limit=limit
    )
    if page is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return {
        "items": [ChunkRead.model_validate(item) for item in page["items"]],
        "total": page["total"],
        "offset": page["offset"],
        "limit": page["limit"],
    }


@router.post(
    "/api/v1/projects/{project_id}/sources/{source_id}/status",
    response_model=SourceListItem,
)
async def update_source_status(
    project_id: str,
    source_id: str,
    body: SourceStatusUpdate,
    session: AsyncSession = Depends(get_session),
):
    try:
        await source_service.update_source_status(
            session, project_id, source_id, body.status
        )
    except SourceServiceError as exc:
        if exc.code == "SOURCE_NOT_FOUND":
            raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})

    detail = await source_service.get_source(session, project_id, source_id)
    assert detail is not None
    return {
        "id": detail["id"],
        "project_id": detail["project_id"],
        "original_url": detail["original_url"],
        "normalized_url": detail["normalized_url"],
        "status": detail["status"],
        "duplicate_of_source_id": detail["duplicate_of_source_id"],
        "latest_snapshot": (
            {
                "status": detail["latest_snapshot"]["extraction_status"],
                "title": detail["latest_snapshot"]["title"],
                "content_hash": detail["latest_snapshot"]["content_hash"],
                "content_preview": detail["latest_snapshot"]["content_preview"],
            }
            if detail["latest_snapshot"]
            else None
        ),
        "created_at": detail["created_at"],
    }
