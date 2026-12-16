import os
import tempfile
from typing import Dict, Any, List, Optional, IO
from datetime import datetime, timezone
import apscheduler
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, JobExecutionEvent

from app.core.logging import logger
from app.jobs.hourly_runner import run_hourly_master_job

# Global scheduler instance
scheduler: AsyncIOScheduler = None
_is_running: bool = False
_is_standby: bool = False

# ── Single-leader lock ────────────────────────────────────────────────────────
# Gunicorn runs several worker processes, and each one executes the app's
# lifespan. Without coordination every worker would start its own scheduler and
# the hourly job (recurring transactions, reminders, notifications) would run
# once *per worker*, creating duplicates. An exclusive, non-blocking file lock
# elects exactly one worker per host. The OS releases the lock when that process
# exits, so a recycled worker's replacement takes over.
_LEADER_LOCK_PATH = os.getenv(
    "SCHEDULER_LOCK_FILE", os.path.join(tempfile.gettempdir(), "expense-tracker-scheduler.lock")
)
_leader_lock_handle: Optional[IO] = None


def _acquire_leader_lock() -> bool:
    global _leader_lock_handle
    if _leader_lock_handle is not None:
        return True  # this process already leads
    try:
        import fcntl  # POSIX only
    except ImportError:
        return True  # Windows dev server: single process, no coordination needed
    handle = open(_LEADER_LOCK_PATH, "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _leader_lock_handle = handle  # keep open for the life of the process
    return True

# In-memory execution stats tracker
_job_stats: Dict[str, Dict[str, Any]] = {
    "hourly_master_job": {
        "name": "Hourly Master Automation",
        "description": "Executes recurring transactions, reminders, budget alerts, goal checks, and monthly summaries",
        "last_run": None,
        "last_status": "PENDING",
        "last_duration_ms": 0,
        "total_runs": 0,
        "total_errors": 0,
        "last_error": None,
    }
}

def _on_job_executed(event: JobExecutionEvent):
    job_id = event.job_id
    if job_id in _job_stats:
        _job_stats[job_id]["last_run"] = datetime.now(timezone.utc).isoformat()
        _job_stats[job_id]["last_status"] = "SUCCESS"
        _job_stats[job_id]["total_runs"] += 1
    logger.info(f"[Scheduler] Job '{job_id}' executed successfully.")

def _on_job_error(event: JobExecutionEvent):
    job_id = event.job_id
    if job_id in _job_stats:
        _job_stats[job_id]["last_run"] = datetime.now(timezone.utc).isoformat()
        _job_stats[job_id]["last_status"] = "ERROR"
        _job_stats[job_id]["total_runs"] += 1
        _job_stats[job_id]["total_errors"] += 1
        _job_stats[job_id]["last_error"] = str(event.exception)
    logger.error(f"[Scheduler] Job '{job_id}' encountered error: {event.exception}", exc_info=event.traceback)

def _create_scheduler_instance() -> AsyncIOScheduler:
    s = AsyncIOScheduler(timezone="UTC")
    s.add_listener(_on_job_executed, EVENT_JOB_EXECUTED)
    s.add_listener(_on_job_error, EVENT_JOB_ERROR)
    return s

scheduler = _create_scheduler_instance()


def register_jobs():
    """
    Registers all automated background jobs to the APScheduler instance.
    """
    global scheduler
    if not scheduler.get_job("hourly_master_job"):
        scheduler.add_job(
            run_hourly_master_job,
            trigger=IntervalTrigger(hours=1),
            id="hourly_master_job",
            name="Hourly Master Automation",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("[Scheduler] Registered 'hourly_master_job' (runs every 1 hour).")


def start_scheduler():
    """
    Starts the AsyncIOScheduler if it is not already running.
    """
    global scheduler, _is_running, _is_standby
    if os.getenv("SCHEDULER_ENABLED", "true").lower() in ("0", "false", "no"):
        _is_standby = True
        logger.info("[Scheduler] Disabled via SCHEDULER_ENABLED=false.")
        return
    if not _acquire_leader_lock():
        _is_standby = True
        logger.info(f"[Scheduler] Standby in worker pid={os.getpid()} (another worker runs the jobs).")
        return
    _is_standby = False

    if scheduler is None or not _is_running:
        scheduler = _create_scheduler_instance()
    
    if not scheduler.running:
        register_jobs()
        try:
            scheduler.start()
            _is_running = True
            logger.info("[Scheduler] APScheduler started automatically ✓")
        except RuntimeError as e:
            logger.warning(f"[Scheduler] Deferred start (no running event loop): {e}")
    else:
        _is_running = True
        logger.info("[Scheduler] APScheduler is already running.")


def shutdown_scheduler():
    """
    Gracefully shuts down APScheduler, waiting for running jobs to finish.
    """
    global scheduler, _is_running
    if scheduler is not None and (scheduler.running or _is_running):
        logger.info("[Scheduler] Shutting down APScheduler...")
        try:
            scheduler.shutdown(wait=False)
        except Exception as e:
            logger.warning(f"[Scheduler] Shutdown note: {e}")
        _is_running = False
        logger.info("[Scheduler] APScheduler shutdown complete ✓")


def get_scheduler_status() -> Dict[str, Any]:
    """
    Returns comprehensive scheduler health and job execution metrics.
    """
    global scheduler, _is_running
    is_running = _is_running and bool(scheduler and scheduler.running)
    jobs_info: List[Dict[str, Any]] = []

    if is_running:
        for job in scheduler.get_jobs():
            stats = _job_stats.get(job.id, {})
            next_run = job.next_run_time.isoformat() if job.next_run_time else None
            jobs_info.append({
                "id": job.id,
                "name": job.name,
                "next_run_time": next_run,
                "last_run": stats.get("last_run"),
                "last_status": stats.get("last_status", "PENDING"),
                "total_runs": stats.get("total_runs", 0),
                "total_errors": stats.get("total_errors", 0),
                "last_error": stats.get("last_error"),
            })

    return {
        "status": "running" if is_running else ("standby" if _is_standby else "stopped"),
        "engine": f"APScheduler {apscheduler.__version__}",
        "total_jobs": len(jobs_info),
        "jobs": jobs_info,
    }


