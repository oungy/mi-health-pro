"""Incremental sync engine.

One data type at a time, seven-day chunks, a cursor that only advances after a
chunk has been committed. A crash mid-run loses nothing: the next worker picks
up the first chunk that is not marked ``done``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any

from ..config import Settings
from ..db import TABLES, Database
from ..timeutil import iso_utc, parse_dt, shift_days, today, zone
from ..xiaomi import auth as auth_mod
from ..xiaomi.client import MiCloudClient, MiCloudError, MiRateLimitError
from ..xiaomi.mapping import DAILY_ACTIVITY_REPORTS, map_daily, map_records, record_time

logger = logging.getLogger(__name__)

DATA_TYPES: tuple[str, ...] = (
    "daily_activity",
    "heart_rate",
    "sleep",
    "workouts",
    "body_measurements",
    "spo2",
    "stress",
    "abnormal_heart_beat",
)

# Minimum intervals for near-real-time types and fixed intervals for other types.
INTERVAL_MINUTES: dict[str, int] = {
    "daily_activity": 5,
    "heart_rate": 5,
    "spo2": 10,
    "stress": 10,
    "sleep": 30,
    "workouts": 30,
    "body_measurements": 360,
    "abnormal_heart_beat": 60,
}

# Re-fetch a small overlap so late-arriving or revised records are picked up.
OVERLAP_DAYS: dict[str, int] = {
    "daily_activity": 2,
    "heart_rate": 1,
    "spo2": 2,
    "stress": 2,
    "sleep": 7,
    "workouts": 30,
    "body_measurements": 30,
    "abnormal_heart_beat": 7,
}

FETCH_KEY: dict[str, str] = {
    "sleep": "sleep",
    "body_measurements": "weight",
    "spo2": "spo2",
    "stress": "stress",
    "abnormal_heart_beat": "abnormal_heart_beat",
}


def interval_for(data_type: str, configured_minutes: int) -> int:
    base = INTERVAL_MINUTES.get(data_type, 30)
    if base <= 10:
        return max(base, configured_minutes)
    return base


class SyncEngine:
    def __init__(self, settings: Settings, db: Database, auth: auth_mod.AuthManager, client: MiCloudClient):
        self.settings = settings
        self.db = db
        self.auth = auth
        self.client = client

    # --- range planning ---------------------------------------------------

    def plan_range(
        self,
        data_type: str,
        mode: str,
        start_date: str | None,
        end_date: str | None,
        user_id: str,
    ) -> tuple[str, str]:
        tz = self.settings.timezone
        end = end_date or today(tz)
        if start_date:
            start = start_date
        elif mode in ("backfill", "full"):
            # The sync page requests a backfill without specifying dates.
            # Only incremental jobs should skip history before the cursor.
            start = shift_days(end, -(self.settings.backfill_days - 1))
        else:
            state = self.db.get_sync_state(user_id, data_type)
            cursor = parse_dt(state["cursor_at"]) if state and state.get("cursor_at") else None
            if cursor is None:
                start = shift_days(end, -(self.settings.backfill_days - 1))
            else:
                cursor_day = cursor.astimezone(zone(tz)).date()
                overlap = OVERLAP_DAYS.get(data_type, 2)
                start = (cursor_day - timedelta(days=overlap - 1)).isoformat()
                floor = shift_days(end, -(self.settings.backfill_days - 1))
                start = max(start, floor)
        if start > end:
            start = end
        return start, end

    def chunk_ranges(self, start: str, end: str) -> list[tuple[str, str]]:
        ranges: list[tuple[str, str]] = []
        cursor = date.fromisoformat(start)
        last = date.fromisoformat(end)
        while cursor <= last:
            chunk_end = min(cursor + timedelta(days=self.settings.chunk_days - 1), last)
            ranges.append((cursor.isoformat(), chunk_end.isoformat()))
            cursor = chunk_end + timedelta(days=1)
        return ranges or [(start, end)]

    # --- fetching ---------------------------------------------------------

    async def _fetch(
        self, data_type: str, start: str, end: str, user_id: str
    ) -> list[tuple[str, list[dict]]]:
        """Return (upstream series, items) buckets.

        The series name travels with the data so raw records stay attributable:
        two series can share the same ``time`` value, and merging them into one
        unlabelled bucket would make one overwrite the other.
        """
        if data_type == "daily_activity":
            items = await asyncio.gather(
                self.client.fetch_key("steps", start, end, expected_user_id=user_id),
                self.client.fetch_key("calories", start, end, expected_user_id=user_id),
                *(
                    self.client.fetch_daily_report(
                        source.split(":", 1)[1], start, end, expected_user_id=user_id,
                    )
                    for source in DAILY_ACTIVITY_REPORTS
                ),
            )
            return list(zip(("steps", "calories", *DAILY_ACTIVITY_REPORTS), items, strict=True))
        if data_type == "heart_rate":
            samples, resting = await asyncio.gather(
                self.client.fetch_key("heart_rate", start, end, expected_user_id=user_id),
                self.client.fetch_key("resting_heart_rate", start, end, expected_user_id=user_id),
            )
            return [("heart_rate", samples), ("resting_heart_rate", resting)]
        if data_type == "workouts":
            return [("sport_records", await self.client.fetch_sport_records(start, end, expected_user_id=user_id))]
        key = FETCH_KEY[data_type]
        return [(key, await self.client.fetch_key(key, start, end, expected_user_id=user_id))]

    def _map(
        self, data_type: str, buckets: list[tuple[str, list[dict]]], user_id: str
    ) -> list[dict]:
        tz = self.settings.timezone
        series = dict(buckets)
        if data_type == "daily_activity":
            return map_daily(
                series.get("steps", []), series.get("calories", []), user_id, tz, reports=series,
            )
        if data_type == "heart_rate":
            return map_records("heart_rate", series.get("heart_rate", []), user_id, tz) + map_records(
                "resting_heart_rate", series.get("resting_heart_rate", []), user_id, tz
            )
        items = buckets[0][1] if buckets else []
        return map_records(data_type, items, user_id, tz)

    # --- cursor -----------------------------------------------------------

    def _cursor_from(self, data_type: str, rows: list[dict]) -> str | None:
        if not rows:
            return None
        tz = zone(self.settings.timezone)
        collected: list[str] = []
        if data_type == "daily_activity":
            for row in rows:
                day = row.get("date")
                if not day:
                    continue
                end_of_day = datetime.combine(date.fromisoformat(day), dtime.max, tzinfo=tz)
                collected.append(iso_utc(end_of_day))
        else:
            for row in rows:
                stamp = record_time(row)
                if stamp:
                    collected.append(stamp)
        return max(collected) if collected else None

    def _cursor_from_db(self, data_type: str, user_id: str) -> str | None:
        """Authoritative cursor: what is actually stored, not what this run saw."""
        spec = TABLES[data_type]
        column = "date" if data_type == "daily_activity" else spec.time_column
        row = self.db.query_one(
            f"SELECT MAX({column}) AS value FROM {spec.name} WHERE user_id = ?",
            (user_id,),
        )
        value = row["value"] if row else None
        if not value:
            return None
        if data_type == "daily_activity":
            tz = zone(self.settings.timezone)
            end_of_day = datetime.combine(date.fromisoformat(value), dtime.max, tzinfo=tz)
            return iso_utc(end_of_day)
        return str(value)

    # --- job execution ------------------------------------------------------

    async def run_job(self, job: dict[str, Any]) -> dict[str, Any]:
        data_type = job["data_type"]
        user_id = job["user_id"]
        mode = job.get("mode") or "incremental"
        self.db.touch_sync_attempt(user_id, data_type)
        existing_job = self.db.job_detail(job["id"])
        chunks = existing_job["chunks"] if existing_job else []
        if chunks:
            start, end = chunks[0]["start_date"], chunks[-1]["end_date"]
            chunk_count = len(chunks)
        else:
            start, end = self.plan_range(data_type, mode, job.get("start_date"), job.get("end_date"), user_id)
            ranges = self.chunk_ranges(start, end)
            self.db.ensure_chunks(job["id"], ranges)
            chunk_count = len(ranges)

        total_changed = 0
        total_records = 0
        cursor: str | None = None
        failed: str | None = None

        for chunk in self.db.pending_chunks(job["id"]):
            seq = int(chunk["seq"])
            chunk_start, chunk_end = chunk["start_date"], chunk["end_date"]
            attempt = 0
            while True:
                attempt += 1
                try:
                    self.db.mark_chunk(job["id"], seq, "running")
                    buckets = await self._fetch(data_type, chunk_start, chunk_end, user_id)
                    rows = self._map(data_type, buckets, user_id)
                    for source, items in buckets:
                        if items:
                            self.db.save_raw(user_id, data_type, items, source=source)
                    stats = self.db.upsert(data_type, rows)
                    chunk_cursor = self._cursor_from(data_type, rows)
                    if chunk_cursor and (cursor is None or chunk_cursor > cursor):
                        cursor = chunk_cursor
                    total_changed += stats["changed"]
                    total_records += stats["records"]
                    self.db.mark_chunk(job["id"], seq, "done", stats["records"])
                    break
                except MiRateLimitError as exc:
                    # Honour the cooldown then retry the same chunk without spending
                    # the retry budget: being throttled is not a data failure.
                    wait = exc.retry_after or 10.0
                    logger.warning("Rate limited on %s; retrying chunk in %.0fs", data_type, wait)
                    await asyncio.sleep(min(wait, 30.0))
                    if attempt >= 6:
                        failed = str(exc)
                        self.db.mark_chunk(job["id"], seq, "failed", 0, str(exc))
                        break
                except auth_mod.MiAuthenticationError as exc:
                    self.db.mark_chunk(job["id"], seq, "failed", 0, str(exc))
                    raise
                except MiCloudError as exc:
                    if attempt >= self.settings.retry_attempts:
                        failed = str(exc)
                        self.db.mark_chunk(job["id"], seq, "failed", 0, str(exc))
                        break
                    await asyncio.sleep(min(2.0 * attempt, 10.0))
                except Exception as exc:  # noqa: BLE001 - never kill the worker
                    logger.exception("Unexpected error syncing %s %s..%s", data_type, chunk_start, chunk_end)
                    failed = f"{type(exc).__name__}: {exc}"
                    self.db.mark_chunk(job["id"], seq, "failed", 0, failed)
                    break
            if failed:
                break

        if failed:
            self.db.mark_sync_failure(user_id, data_type, failed)
            return {
                "status": "error",
                "data_type": data_type,
                "mode": mode,
                "start_date": start,
                "end_date": end,
                "records": total_records,
                "changed": total_changed,
                "error": failed,
            }

        self.db.mark_sync_success(user_id, data_type, cursor or self._cursor_from_db(data_type, user_id))
        return {
            "status": "ok",
            "data_type": data_type,
            "mode": mode,
            "start_date": start,
            "end_date": end,
            "records": total_records,
            "changed": total_changed,
            "chunks": chunk_count,
        }

    # --- enqueue helpers -----------------------------------------------------

    @staticmethod
    def validate_request(
        targets: list[str], mode: str, start_date: str | None, end_date: str | None,
    ) -> None:
        unknown = [t for t in targets if t not in DATA_TYPES]
        if unknown:
            raise ValueError(f"unknown data type(s): {', '.join(unknown)}")
        if mode not in ("incremental", "backfill", "full"):
            raise ValueError("未知的同步模式")
        for value in (start_date, end_date):
            if value is not None:
                try:
                    parsed = date.fromisoformat(value)
                except ValueError as exc:
                    raise ValueError("请选择有效的同步日期（YYYY-MM-DD）") from exc
                if parsed.isoformat() != value:
                    raise ValueError("同步日期请使用 YYYY-MM-DD 格式")
        if start_date and end_date and start_date > end_date:
            raise ValueError("开始日期不能晚于结束日期")

    def enqueue(
        self,
        user_id: str,
        data_types: list[str] | None = None,
        *,
        mode: str = "incremental",
        start_date: str | None = None,
        end_date: str | None = None,
        priority: int = 100,
    ) -> list[str]:
        targets = data_types or list(DATA_TYPES)
        self.validate_request(targets, mode, start_date, end_date)
        return [
            self.db.create_job(
                user_id,
                data_type,
                mode=mode,
                start_date=start_date,
                end_date=end_date,
                priority=priority,
            )
            for data_type in targets
        ]


