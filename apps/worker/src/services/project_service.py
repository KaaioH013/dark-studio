from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ..models.project import Project
from ..models.project_pipeline_state import ProjectPipelineState


async def create_project(session: AsyncSession, data: dict) -> Project:
    project = Project(**data)
    session.add(project)
    await session.flush()
    session.add(ProjectPipelineState(project_id=project.id))
    await session.commit()
    await session.refresh(project)
    return project


async def list_projects(session: AsyncSession) -> list[Project]:
    result = await session.execute(select(Project).order_by(Project.created_at.desc()))
    return list(result.scalars().all())


async def get_project(session: AsyncSession, project_id: str) -> Project | None:
    result = await session.execute(select(Project).where(Project.id == project_id))
    return result.scalar_one_or_none()


async def update_project(session: AsyncSession, project: Project, data: dict) -> Project:
    for key, value in data.items():
        setattr(project, key, value)
    await session.commit()
    await session.refresh(project)
    return project
