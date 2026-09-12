import asyncio
import logging
import signal
import time
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from ..config import settings
from ..database import get_engine, get_session_factory
from ..services import job_service
from .handlers import handle_test_job, handle_render_video

logger = logging.getLogger(__name__)
HEARTBEAT_FILE = "/tmp/dark-studio-worker-heartbeat"

_shutdown_requested = False


def _update_heartbeat():
    try:
        with open(HEARTBEAT_FILE + ".part", "w") as f:
            f.write(datetime.now(timezone.utc).isoformat())
        import os
        os.replace(HEARTBEAT_FILE + ".part", HEARTBEAT_FILE)
    except Exception:
        pass


def _handle_shutdown(signum, frame):
    global _shutdown_requested
    logger.info("Received shutdown signal %s, finishing current job...", signum)
    _shutdown_requested = True


async def run_worker():
    global _shutdown_requested

    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)

    logger.info(
        "Worker %s starting (poll=%ss, lease=%ss, max_attempts=%s)",
        settings.worker_id,
        settings.worker_poll_interval,
        settings.worker_lease_seconds,
        settings.worker_max_attempts,
    )

    engine = get_engine()
    session_factory = get_session_factory()

    while not _shutdown_requested:
        _update_heartbeat()

        try:
            async with session_factory() as session:
                await job_service.mark_max_attempts_failed(
                    session, settings.worker_max_attempts
                )

                job = await job_service.claim_next_job(
                    session,
                    worker_id=settings.worker_id,
                    lease_seconds=settings.worker_lease_seconds,
                    max_attempts=settings.worker_max_attempts,
                )

            if job is None:
                await asyncio.sleep(settings.worker_poll_interval)
                continue

            logger.info("Claimed job %s (type=%s, attempt=%s)", job.id, job.job_type, job.attempt)

            async with session_factory() as session:
                if job.job_type == "test_job":
                    await handle_test_job(session, job)
                elif job.job_type == "render_video":
                    await handle_render_video(session, job)
                else:
                    await job_service.fail_job(
                        session, job.id, 999,
                        error_code="UNKNOWN_JOB_TYPE",
                        error_message=f"Unknown job type: {job.job_type}",
                    )

            logger.info("Completed job %s", job.id)

        except Exception:
            logger.exception("Worker loop error, retrying in %ss", settings.worker_poll_interval)
            await asyncio.sleep(settings.worker_poll_interval)

    logger.info("Worker shutting down.")
    await engine.dispose()
