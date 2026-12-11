"""Background worker: scheduler + job consumer.

Runs as its own process (or its own container). It never serves HTTP, so a slow
sync cannot delay a query.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
from collections.abc import Callable
from datetime import timedelta

from ..config import Settings
from ..db import Database
from ..timeutil import parse_dt, utcnow
from ..xiaomi.auth import AuthManager, MiAuthenticationError
from ..xiaomi.client import MiCloudClient
from .sync import DATA_TYPES, SyncEngine, interval_for

logger = logging.getLogger(__name__)

INTERVAL_SETTING = "sync_interval_minutes"
AUTO_SYNC_SETTING = "auto_sync_enabled"


def configured_interval(settings: Settings, db: Database) -> int:
    raw = db.get_setting(INTERVAL_SETTING)
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = settings.effective_interval_minutes
        return max(settings.min_interval_minutes, min(value, 1440))
    return settings.effective_interval_minutes


def auto_sync_enabled(db: Database) -> bool:
    raw = db.get_setting(AUTO_SYNC_SETTING)
    if raw is None:
        return True
    return raw not in ("0", "false", "False", "")


class Worker:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        auth: AuthManager,
        client: MiCloudClient,
        engine: SyncEngine,
    ):
        self.settings = settings
        self.db = db
        self.auth = auth
        self.client = client
        self.engine = engine
        self._stop = asyncio.Event()

    def request_stop(self) -> None:
        self._stop.set()

    # --- scheduling -------------------------------------------------------

    def _schedule(self, user_id: str, data_type: str, interval: int) -> bool:
        state = self.db.get_sync_state(user_id, data_type)
        if not state:
            return self.db.schedule_incremental(user_id, data_type)
        now = utcnow()
        failures = state["consecutive_failures"]
        last_attempt = parse_dt(state["last_attempt_at"])
        if failures and last_attempt is not None:
            retry_minutes = min(2 ** min(failures - 1, 6), 60)
            if now - last_attempt < timedelta(minutes=retry_minutes):
                return False
        last_success = parse_dt(state["last_success_at"])
        due = last_success is None or now - last_success >= timedelta(minutes=interval)
        if due or failures:
            return self.db.schedule_incremental(user_id, data_type, allow_new=due)
        return False

    def schedule_due(self, user_id: str) -> int:
        if not auto_sync_enabled(self.db):
            return 0
        configured_minutes = configured_interval(self.settings, self.db)
        created = 0
        for data_type in DATA_TYPES:
            interval = interval_for(data_type, configured_minutes)
            if self._schedule(user_id, data_type, interval):
                created += 1
        return created

    # --- main loop ---------------------------------------------------------

    async def run_once(self) -> bool:
        creds = self.auth.stored_credentials()
        if creds is None:
            return False
        self.schedule_due(creds["user_id"])
        job = self.db.claim_job(user_id=creds["user_id"])
        if job is None:
            return False
        try:
            if not self.auth.is_connected():
                await self.auth.ensure_session(expected_user_id=job["user_id"])
            result = await self.engine.run_job(job)
            status = "done" if result["status"] == "ok" else "error"
            self.db.finish_job(job["id"], status, result.get("error"))
            logger.info(
                "synced %s %s..%s records=%s changed=%s",
                job["data_type"],
                result.get("start_date"),
                result.get("end_date"),
                result.get("records"),
                result.get("changed"),
            )
        except MiAuthenticationError as exc:
            logger.warning("sync paused: %s", exc)
            self.db.mark_sync_failure(job["user_id"], job["data_type"], str(exc))
            self.db.finish_job(job["id"], "blocked", str(exc))
        except Exception as exc:  # noqa: BLE001 - a job must never kill the worker
            logger.exception("job %s failed", job["id"])
            self.db.mark_sync_failure(job["user_id"], job["data_type"], f"{type(exc).__name__}: {exc}")
            self.db.finish_job(job["id"], "error", f"{type(exc).__name__}: {exc}")
        return True

    async def run_forever(self, on_ready: Callable[[], None] | None = None) -> None:
        recovered = self.db.recover_interrupted_jobs()
        if recovered:
            logger.warning("requeued %s interrupted job(s)", recovered)
        logger.info(
            "worker started (poll=%ss, interval=%smin)",
            self.settings.worker_poll_seconds,
            configured_interval(self.settings, self.db),
        )
        if on_ready is not None:
            on_ready()
        while not self._stop.is_set():
            worked = False
            try:
                worked = await self.run_once()
            except MiAuthenticationError as exc:
                logger.info("waiting for login: %s", exc)
            except Exception:  # noqa: BLE001
                logger.exception("worker loop error")
            if not worked:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._stop.wait(), timeout=self.settings.worker_poll_seconds
                    )

    async def aclose(self) -> None:
        await self.client.aclose()
        await self.auth.aclose()


async def main_async(settings: Settings) -> None:  # pragma: no cover - wiring
    from ..bootstrap import build_services

    db, auth, client, engine = build_services(settings)
    db.init()
    worker = Worker(settings, db, auth, client, engine)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):  # windows
            loop.add_signal_handler(sig, worker.request_stop)

    await worker.run_forever()
    await worker.aclose()
