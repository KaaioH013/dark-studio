import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import get_session
from ..schemas.job import JobRead
from ..schemas.script import ScriptRead, ScriptSectionUpdate, ScriptStatusUpdate
from ..services import job_service, script_service
from ..services.script_service import ScriptServiceError

router = APIRouter(tags=["scripts"])


def _canonical_json(value: dict | None) -> str:
    return json.dumps(value or {}, sort_keys=True, separators=(",", ":"))


@router.get(
    "/api/v1/projects/{project_id}/scripts",
    response_model=list[ScriptRead],
)
async def list_scripts(
    project_id: str,
    session: AsyncSession = Depends(get_session),
):
    return await script_service.list_scripts(session, project_id)


@router.get(
    "/api/v1/projects/{project_id}/scripts/current-approved",
    response_model=ScriptRead,
)
async def get_current_approved_script(
    project_id: str,
    session: AsyncSession = Depends(get_session),
):
    script = await script_service.get_current_approved(session, project_id)
    if script is None:
        raise HTTPException(status_code=404, detail="No approved script")
    return script


@router.get(
    "/api/v1/projects/{project_id}/scripts/{script_id}",
    response_model=ScriptRead,
)
async def get_script(
    project_id: str,
    script_id: str,
    session: AsyncSession = Depends(get_session),
):
    script = await script_service.get_script(session, project_id, script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")
    return script


@router.patch(
    "/api/v1/projects/{project_id}/scripts/{script_id}/sections/{section_id}",
    response_model=ScriptRead,
)
async def update_script_section(
    project_id: str,
    script_id: str,
    section_id: str,
    body: ScriptSectionUpdate,
    session: AsyncSession = Depends(get_session),
):
    update_data = body.model_dump(exclude_unset=True)
    try:
        return await script_service.update_section(
            session,
            project_id,
            script_id,
            section_id,
            title=update_data.get("title"),
            narration=update_data.get("narration"),
            narrative_goal=update_data.get("narrative_goal"),
            section_type=update_data.get("section_type"),
            claim_ids=update_data.get("claim_ids"),
        )
    except ScriptServiceError as exc:
        if exc.code in {"SCRIPT_NOT_FOUND", "SECTION_NOT_FOUND"}:
            raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})


@router.post(
    "/api/v1/projects/{project_id}/scripts/{script_id}/status",
    response_model=ScriptRead,
)
async def update_script_status(
    project_id: str,
    script_id: str,
    body: ScriptStatusUpdate,
    session: AsyncSession = Depends(get_session),
):
    try:
        await script_service.update_script_status(
            session, project_id, script_id, body.status
        )
    except ScriptServiceError as exc:
        if exc.code == "SCRIPT_NOT_FOUND":
            raise HTTPException(status_code=404, detail=str(exc))
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})

    script = await script_service.get_script(session, project_id, script_id)
    assert script is not None
    return script


@router.post("/api/v1/projects/{project_id}/scripts/{script_id}/sections/{section_id}/regenerate")
async def regenerate_section(
    project_id: str,
    script_id: str,
    section_id: str,
    session: AsyncSession = Depends(get_session),
):
    script = await script_service.get_script(session, project_id, script_id)
    if script is None:
        raise HTTPException(status_code=404, detail="Script not found")

    section_ids = {s["id"] for s in script["sections"]}
    if section_id not in section_ids:
        raise HTTPException(status_code=404, detail="Section not found")

    input_json = {"script_id": script_id, "section_id": section_id}

    try:
        job, is_new = await job_service.create_job(
            session,
            project_id=project_id,
            job_type="regenerate_section",
            input_json=input_json,
        )
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=404, detail="Project not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    payload = JobRead.model_validate(job).model_dump(mode="json")

    if not is_new:
        if _canonical_json(job.input_json) != _canonical_json(input_json):
            raise HTTPException(
                status_code=409,
                detail="Idempotency key conflict: input_json differs from existing job",
            )
        return JSONResponse(status_code=200, content=payload)

    return JSONResponse(status_code=202, content=payload)
