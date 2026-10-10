"""
Standalone worker process that owns APScheduler for automated deal sweeps.
Run this as a dedicated background worker:

    python -m app.worker

Guarantees:
- Only this process runs automated sweeps if API process has SCHEDULER_ENABLED=false.
- Distributed database lock (scheduler_locks) prevents duplicate/overlapping executions.
- Records all run metrics to SQLite for transparent FastAPI /api/v1/scheduler/status reporting.
- Publishes a persistent heartbeat to `scheduler_worker_state` so the API
  process can see the worker as ONLINE/SCANNING/OFFLINE across processes.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db
from .config import settings
from .services.scheduler import (
    _future_or_none,
    build_scheduler,
    get_next_run_at,
    get_scan_state,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dealfinder.worker")


async def heartbeat_loop(stop_event: asyncio.Event) -> None:
    """Publish a heartbeat to the shared worker-state row while alive.

    STATUS is 'SCANNING' while a sweep is running (surfaced from the in-process
    scan state), otherwise 'RUNNING'. `last_heartbeat_at` refreshes every
    `worker_heartbeat_interval_seconds`; the API treats the worker as OFFLINE
    once this timestamp is older than `worker_stale_heartbeat_seconds`.
    """
    worker_id = f"worker-{socket.gethostname() or 'local'}-{os.getpid()}"
    pid = os.getpid()
    started_at: Optional[str] = None

    while not stop_event.is_set():
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            if started_at is None:
                started_at = now_iso
            scan_state = get_scan_state()
            status = "SCANNING" if scan_state == "RUNNING" else "RUNNING"
            next_run = _future_or_none(get_next_run_at())
            if next_run is None:
                next_run = (
                    datetime.now(timezone.utc)
                    + timedelta(minutes=settings.deal_scan_interval_minutes)
                ).isoformat()
            db.touch_worker_heartbeat(
                worker_id=worker_id,
                pid=pid,
                status=status,
                started_at=started_at,
                next_scan_at=next_run,
                interval_minutes=settings.deal_scan_interval_minutes,
                timezone=settings.scheduler_timezone,
            )
        except Exception:
            logger.exception("[DEALFINDER WORKER] heartbeat update failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.worker_heartbeat_interval_seconds)
        except asyncio.TimeoutError:
            pass


async def run_worker() -> None:
    db.init_db()
    logger.info("[DEALFINDER WORKER] Initializing dedicated deal scan worker (PID %d)...", os.getpid())

    bot_or_none = None
    if settings.telegram_bot_token:
        try:
            from telegram import Bot
            bot_or_none = Bot(token=settings.telegram_bot_token)
            logger.info("[DEALFINDER WORKER] Telegram bot notifications enabled for worker broadcasts.")
        except Exception as exc:
            logger.warning("[DEALFINDER WORKER] Could not instantiate Telegram bot: %s", exc)

    scheduler = build_scheduler(bot_or_none)
    scheduler.start()
    logger.info(
        "[DEALFINDER WORKER] Scheduler started successfully. Sweeping every %d minutes (Timezone: %s).",
        settings.deal_scan_interval_minutes,
        settings.scheduler_timezone,
    )

    stop_event = asyncio.Event()

    def handle_signal() -> None:
        logger.info("[DEALFINDER WORKER] Shutdown signal received.")
        stop_event.set()

    loop = asyncio.get_running_loop()
    if sys.platform != "win32":
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, handle_signal)

    heartbeat_task = asyncio.create_task(heartbeat_loop(stop_event))

    try:
        # Run one initial sweep if never run before or requested
        latest = db.get_latest_scheduler_run()
        if not latest:
            logger.info("[DEALFINDER WORKER] No previous runs found. Triggering bootstrap scan...")
            from .services.scheduler import deal_scan_job
            asyncio.create_task(deal_scan_job(bot_or_none))

        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass
    except (KeyboardInterrupt, SystemExit):
        logger.info("[DEALFINDER WORKER] Worker stopping...")
    finally:
        logger.info("[DEALFINDER WORKER] Shutting down scheduler...")
        stop_event.set()
        try:
            heartbeat_task.cancel()
        except Exception:
            pass
        scheduler.shutdown(wait=False)
        logger.info("[DEALFINDER WORKER] Worker shutdown complete.")


def main() -> None:
    try:
        asyncio.run(run_worker())
    except (KeyboardInterrupt, SystemExit):
        pass


if __name__ == "__main__":
    main()