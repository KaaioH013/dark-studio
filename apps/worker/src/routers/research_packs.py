from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..schemas.research import ResearchPackRead, ResearchPackStatusUpdate
from ..services import research_service
from ..services.research_service import ResearchServiceError

router = APIRouter(tags=["research-packs"])


@router.get(
    "/api/v1/projects/{project_id}/research-packs",
    response_model=list[ResearchPackRead],
)
async def list_research_packs(
    project_id: str,
    session: AsyncSession = Depends(get_session),
):
    return await research_service.list_packs(session, project_id)


@router.get(
    "/api/v1/projects/{project_id}/research-packs/current-approved",
    response_model=ResearchPackRead,
)
async def get_current_approved_research_pack(
    project_id: str,
    session: AsyncSession = Depends(get_session),
):
    pack = await research_service.get_current_approved_pack(session, project_id)
    if pack is None:
        raise HTTPException(status_code=404, detail="No approved research pack")
    return pack


@router.get(
    "/api/v1/projects/{project_id}/research-packs/{pack_id}",
    response_model=ResearchPackRead,
)
async def get_research_pack(
    project_id: str,
    pack_id: str,
    session: AsyncSession = Depends(get_session),
):
    pack = await research_service.get_pack(session, project_id, pack_id)
    if pack is None:
        raise HTTPException(status_code=404, detail="Research pack not found")
    return pack


@router.post(
    "/api/v1/projects/{project_id}/research-packs/{pack_id}/status",
    response_model=ResearchPackRead,
)
async def update_research_pack_status(
    project_id: str,
    pack_id: str,
    body: ResearchPackStatusUpdate,
    session: AsyncSession = Depends(get_session),
):
    try:
        await research_service.update_pack_status(
            session, project_id, pack_id, body.status
        )
    except ResearchServiceError as exc:
        if exc.code == "PACK_NOT_FOUND":
            raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})

    pack = await research_service.get_pack(session, project_id, pack_id)
    assert pack is not None
    return pack
