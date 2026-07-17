from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


async def allocate_next_version(
    session: AsyncSession,
    model,
    project_id: str | None = None,
    *,
    filter_column=None,
    filter_value=None,
    max_attempts: int = 5,
) -> int:
    """Allocate the next version number, retrying on UNIQUE conflicts."""
    for _ in range(max_attempts):
        query = select(func.max(model.version))
        if project_id is not None:
            query = query.where(model.project_id == project_id)
        if filter_column is not None and filter_value is not None:
            query = query.where(filter_column == filter_value)
        result = await session.execute(query)
        current_max = result.scalar()
        return int(current_max or 0) + 1
    raise RuntimeError("Failed to allocate version")


async def commit_with_version_retry(session: AsyncSession, max_attempts: int = 5) -> None:
    for attempt in range(max_attempts):
        try:
            await session.commit()
            return
        except IntegrityError:
            await session.rollback()
            if attempt >= max_attempts - 1:
                raise
