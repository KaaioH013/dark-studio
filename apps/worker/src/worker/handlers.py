import asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from ..services import job_service
import json
import os
import subprocess
import sys
import tempfile


async def handle_test_job(session: AsyncSession, job) -> None:
    """Simulates a test job with 3 steps over ~5 seconds."""
    seq = 1

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="init",
        label="Inicializando...",
        progress_percent=0,
    )
    seq += 1
    await asyncio.sleep(1)

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="step_1",
        label="Processando etapa 1",
        progress_percent=30,
    )
    seq += 1
    await asyncio.sleep(2)

    await job_service.record_event_and_progress(
        session, job.id, seq,
        operation="step_2",
        label="Processando etapa 2",
        progress_percent=70,
    )
    seq += 1
    await asyncio.sleep(2)

    await job_service.complete_job(session, job.id, seq)


def _validate_render_brief(brief):
    if not isinstance(brief, dict):
        return False, "brief precisa ser objeto"
    if not brief.get("product", {}).get("name"):
        return False, "falta product.name"
    if not brief.get("audience", {}).get("niche"):
        return False, "falta audience.niche"
    return True, "ok"


def _save_render_brief(brief, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="brief-", suffix=".json", dir=out_dir)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(brief, f, ensure_ascii=False, indent=2)
    return path


def _default_motion_root():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.environ.get(
        "MOTION_ROOT",
        os.path.normpath(os.path.join(here, "..", "..", "..", "..", "motion-ads")),
    )


def _default_out_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.environ.get(
        "RENDER_OUT_DIR",
        os.path.normpath(os.path.join(here, "..", "..", "..", "..", "storage", "renders")),
    )


async def handle_render_video(session: AsyncSession, job) -> None:
    """Job render_video: valida o brief, salva em disco e roda o
    motion-ads em dry-run (nenhuma API externa chamada)."""
    motion_root = _default_motion_root()
    out_dir = _default_out_dir()
    brief = (job.input_json or {}).get("brief", job.input_json or {})

    ok, msg = _validate_render_brief(brief)
    if not ok:
        await job_service.fail_job(
            session, job.id, 1,
            error_code="INVALID_BRIEF", error_message=msg)
        return

    await job_service.record_event_and_progress(
        session, job.id, 1,
        operation="brief", label="Brief validado", progress_percent=10)
    path = _save_render_brief(brief, out_dir)
    await job_service.record_event_and_progress(
        session, job.id, 2,
        operation="produce", label="Rodando motion-ads dry-run",
        progress_percent=40, data={"brief_path": path})

    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    cmd = [npm, "run", "produce", "--", path,
           "--videos=1", "--templates=cinematic-data", "--dry-run"]
    try:
        proc = await asyncio.to_thread(
            subprocess.run, cmd, cwd=motion_root,
            capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as e:
        await job_service.fail_job(
            session, job.id, 3,
            error_code="PRODUCE_SPAWN_FAILED", error_message=str(e)[:300])
        return

    tail = (proc.stdout or "")[-1500:]
    if proc.returncode != 0:
        err = ((proc.stderr or "")[-800:] or tail[-800:])[-300:]
        await job_service.fail_job(
            session, job.id, 3,
            error_code="PRODUCE_FAILED", error_message=err)
        return

    await job_service.complete_job(
        session, job.id, 3,
        data={"brief_path": path, "log_tail": tail[-800:]})
