import asyncio
import logging
import signal
from datetime import datetime, timezone

from ..config import settings
from ..database import get_engine, get_session_factory
from ..services import job_service
from .errors import JobCancelledError, LeaseLostError
from .handlers import handle_test_job
from .handlers_extract import handle_extract_research_sources
from .handlers_research import handle_build_research_pack
from .handlers_script import handle_generate_script, handle_regenerate_section

logger = logging.getLogger(__name__)
HEARTBEAT_FILE = "/tmp/dark-studio-worker-heartbeat"

_shutdown_requested = False

JOB_HANDLERS = {
    "test_job": handle_test_job,
    "extract_research_sources": handle_extract_research_sources,
    "build_research_pack": handle_build_research_pack,
    "generate_script": handle_generate_script,
    "regenerate_section": handle_regenerate_section,
}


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
                handler = JOB_HANDLERS.get(job.job_type)
                if handler is None:
                    await job_service.fail_job(
                        session, job.id, 999,
                        error_code="UNKNOWN_JOB_TYPE",
                        error_message=f"Unknown job type: {job.job_type}",
                    )
                else:
                    try:
                        await handler(session, job)
                    except JobCancelledError:
                        logger.info("Job %s cancelled", job.id)
                    except LeaseLostError as exc:
                        logger.warning("Job %s lost lease: %s", job.id, exc)
                        await job_service.fail_job(
                            session,
                            job.id,
                            999,
                            error_code="LEASE_LOST",
                            error_message=str(exc),
                        )

            logger.info("Completed job %s", job.id)

        except Exception:
            logger.exception("Worker loop error, retrying in %ss", settings.worker_poll_interval)
            await asyncio.sleep(settings.worker_poll_interval)

    logger.info("Worker shutting down.")
    await engine.dispose()
