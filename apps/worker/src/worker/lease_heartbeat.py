"""Async lease heartbeat helper for long-running job handlers."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..services import job_service
from .errors import LeaseLostError

logger = logging.getLogger(__name__)


class LeaseHeartbeat:
    """Background lease renewal for a claimed job."""

    def __init__(
        self,
        session_factory,
        job_id: str,
        worker_id: str,
        lease_seconds: int,
    ) -> None:
        self._session_factory = session_factory
        self.job_id = job_id
        self.worker_id = worker_id
        self.lease_seconds = lease_seconds
        half_lease = lease_seconds / 2
        interval = min(settings.worker_lease_heartbeat_interval, half_lease)
        if interval >= half_lease:
            interval = max(1.0, half_lease - 0.001)
        self._interval = interval
        self.lost = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()

    @property
    def is_lost(self) -> bool:
        return self.lost.is_set()

    async def start(self) -> None:
        if self._task is not None:
            return
        self.lost.clear()
        self._stopped.clear()
        self._task = asyncio.create_task(self._run(), name=f"lease-heartbeat-{self.job_id}")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stopped.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def check_owned(self) -> None:
        """Verify lease ownership; raise :class:`LeaseLostError` if lost."""
        if self.is_lost:
            raise LeaseLostError(
                f"Worker {self.worker_id!r} lost lease for job {self.job_id!r}"
            )

        async with self._session_factory() as session:
            owned = await job_service.assert_lease_owned(
                session, self.job_id, self.worker_id
            )
        if not owned:
            self.lost.set()
            raise LeaseLostError(
                f"Worker {self.worker_id!r} lost lease for job {self.job_id!r}"
            )

    async def _run(self) -> None:
        while not self._stopped.is_set():
            try:
                await asyncio.sleep(self._interval)
                async with self._session_factory() as session:
                    renewed = await job_service.renew_lease(
                        session,
                        self.job_id,
                        self.worker_id,
                        self.lease_seconds,
                    )
                if not renewed:
                    logger.warning(
                        "Lease renewal failed for job %s worker %s",
                        self.job_id,
                        self.worker_id,
                    )
                    self.lost.set()
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "Unexpected error renewing lease for job %s",
                    self.job_id,
                )


@asynccontextmanager
async def lease_heartbeat(
    session_factory,
    job_id: str,
    worker_id: str | None = None,
    lease_seconds: int | None = None,
) -> AsyncIterator[LeaseHeartbeat]:
    """Context manager that starts/stops background lease renewal."""
    heartbeat = LeaseHeartbeat(
        session_factory,
        job_id,
        worker_id or settings.worker_id,
        lease_seconds if lease_seconds is not None else settings.worker_lease_seconds,
    )
    await heartbeat.start()
    try:
        yield heartbeat
    finally:
        await heartbeat.stop()
