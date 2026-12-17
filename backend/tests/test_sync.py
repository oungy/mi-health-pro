from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from mihp.config import Settings
from mihp.db import Database
from mihp.services.diagnostics import Diagnostics
from mihp.services.scheduler import Worker
from mihp.services.sync import DATA_TYPES, SyncEngine
from mihp.timeutil import today
from mihp.xiaomi.client import MiCloudError


def _item(value: dict, time_: int, offset: int = 28800) -> dict:
    return {"time": time_, "zone_offset": offset, "value": json.dumps(value)}


class FakeCloud:
    def __init__(self, data: dict[str, list[dict]] | None = None, failures: int = 0):
        self.data = data or {}
        self.failures = failures
        self.calls: list[tuple[str, str, str, str]] = []

    async def fetch_key(self, key: str, start: str, end: str, *, expected_user_id: str | None = None):
        self.calls.append(("key", key, start, end))
        if self.failures > 0:
            self.failures -= 1
            raise MiCloudError("simulated cloud failure")
        return self.data.get(key, [])

    async def fetch_sport_records(self, start: str, end: str, *, expected_user_id: str | None = None):
        self.calls.append(("sport", "sport", start, end))
        if self.failures > 0:
            self.failures -= 1
            raise MiCloudError("simulated cloud failure")
        return self.data.get("sport", [])

    async def fetch_daily_report(self, key: str, start: str, end: str, *, expected_user_id: str | None = None):
        self.calls.append(("daily_report", key, start, end))
        return self.data.get(f"daily_report:{key}", [])


def make_engine(settings: Settings, db: Database, cloud: FakeCloud) -> SyncEngine:
    return SyncEngine(settings, db, None, cloud)  # type: ignore[arg-type]


def test_plan_range_uses_full_backfill_without_cursor(settings: Settings, db: Database):
    engine = make_engine(settings, db, FakeCloud())
    start, end = engine.plan_range("daily_activity", "incremental", None, None, "u1")
    assert end == today(settings.timezone)
    assert start == (__import__("datetime").date.fromisoformat(end) - __import__("datetime").timedelta(days=settings.backfill_days - 1)).isoformat()


def test_plan_range_applies_overlap_from_cursor(settings: Settings, db: Database):
    engine = make_engine(settings, db, FakeCloud())
    db.mark_sync_success("u1", "daily_activity", "2026-01-10T15:59:59+00:00")
    start, _ = engine.plan_range("daily_activity", "incremental", None, "2026-01-20", "u1")
    # daily_activity keeps a 2-day overlap -> cursor day minus one day
    assert start == "2026-01-09"

    db.mark_sync_success("u1", "heart_rate", "2026-01-10T15:59:59+00:00")
    start_hr, _ = engine.plan_range("heart_rate", "incremental", None, "2026-01-20", "u1")
    assert start_hr == "2026-01-10"


@pytest.mark.parametrize(
    ("mode", "start_date", "expected"),
    [
        ("incremental", None, "2026-01-29"),
        ("backfill", None, "2026-01-02"),
        ("full", None, "2026-01-02"),
        ("backfill", "2026-01-08", "2026-01-08"),
    ],
)
def test_manual_backfill_revisits_history_with_an_existing_cursor(
    settings, db, mode, start_date, expected,
):
    engine = make_engine(settings, db, FakeCloud())
    db.mark_sync_success("u1", "heart_rate", "2026-01-29T08:00:00+00:00")
    assert engine.plan_range("heart_rate", mode, start_date, "2026-01-31", "u1") == (
        expected, "2026-01-31",
    )


def test_chunks_respect_chunk_days(settings: Settings, db: Database):
    engine = make_engine(settings, db, FakeCloud())
    ranges = engine.chunk_ranges("2026-01-01", "2026-01-15")
    assert ranges == [
        ("2026-01-01", "2026-01-07"),
        ("2026-01-08", "2026-01-14"),
        ("2026-01-15", "2026-01-15"),
    ]


@pytest.mark.asyncio
async def test_incremental_sync_is_idempotent(settings: Settings, db: Database):
    cloud = FakeCloud(
        {
            "steps": [
                _item({"steps": 500, "distance": 400, "calories": 30}, 1767315600),
            ]
        }
    )
    engine = make_engine(settings, db, cloud)
    job_id = db.create_job("u1", "daily_activity")
    job = db.claim_job()
    assert job is not None and job["id"] == job_id

    result = await engine.run_job(job)
    assert result["status"] == "ok"
    assert result["records"] >= 1
    assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 1
    assert db.scalar("SELECT steps FROM daily_activity") == 500

    # A second pass over the same data must not duplicate or rewrite rows.
    second = db.create_job("u1", "daily_activity")
    job2 = db.claim_job()
    assert job2 is not None and job2["id"] == second
    result2 = await engine.run_job(job2)
    assert result2["status"] == "ok"
    assert result2["changed"] == 0
    assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 1


@pytest.mark.asyncio
async def test_cursor_advances_after_success_only(settings: Settings, db: Database):
    cloud = FakeCloud({"steps": [_item({"steps": 10}, 1767315600)]})
    engine = make_engine(settings, db, cloud)
    job = {"id": db.create_job("u1", "daily_activity"), "user_id": "u1", "data_type": "daily_activity",
           "mode": "backfill", "start_date": "2026-01-02", "end_date": "2026-01-02"}
    await engine.run_job(job)
    state = db.get_sync_state("u1", "daily_activity")
    assert state["cursor_at"].startswith("2026-01-02")
    assert state["consecutive_failures"] == 0


async def test_activity_day_reports_replace_legacy_totals_and_survive_reparse(settings, db):
    day = "2026-01-02"
    midnight = int(datetime(2026, 1, 2, tzinfo=UTC).timestamp())
    minute = _item({"steps": 1200, "distance": 750, "calories": 200}, midnight + 3600)
    db.save_raw("u1", "daily_activity", [minute], source="steps")
    diagnostics = Diagnostics(db, settings)
    diagnostics.reparse("daily_activity", "u1")
    assert db.scalar("SELECT steps FROM daily_activity") == 1200

    cloud = FakeCloud({
        "steps": [minute],
        "daily_report:steps": [_item({"steps": 710, "distance": 480}, midnight)],
        "daily_report:calories": [_item({"calories": 135}, midnight)],
        "daily_report:intensity": [_item({"duration": 28}, midnight)],
    })
    engine = make_engine(settings, db, cloud)
    job_id = db.create_job("u1", "daily_activity", start_date=day, end_date=day)
    result = await engine.run_job(db.claim_job(user_id="u1"))

    assert result["status"] == "ok"
    assert db.job_detail(job_id)["chunks"][0]["status"] == "done"
    query = "SELECT steps, distance_m, active_kcal, active_minutes FROM daily_activity WHERE date = ?"
    assert db.query_one(query, (day,)) == {
        "steps": 710, "distance_m": 480, "active_kcal": 135, "active_minutes": 28,
    }
    assert diagnostics.reparse("daily_activity", "u1")["unchanged"] == 1


@pytest.mark.asyncio
async def test_failed_chunk_resumes_without_skipping_data(settings: Settings, db: Database):
    cloud = FakeCloud({"steps": [_item({"steps": 42}, 1767315600)]}, failures=50)
    engine = make_engine(settings, db, cloud)
    job = {"id": db.create_job("u1", "daily_activity", mode="backfill", start_date="2026-01-02",
                               end_date="2026-01-09"),
           "user_id": "u1", "data_type": "daily_activity", "mode": "backfill",
           "start_date": "2026-01-02", "end_date": "2026-01-09"}

    first = await engine.run_job(job)
    assert first["status"] == "error"
    assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 0
    state = db.get_sync_state("u1", "daily_activity")
    assert state["consecutive_failures"] == 1
    assert state["cursor_at"] is None

    # Operator retries: the failed chunk goes back to pending and nothing is skipped.
    cloud.failures = 0
    db.reset_chunk(job["id"], 0)
    db.reset_chunk(job["id"], 1)
    db.requeue_job(job["id"])
    claimed = db.claim_job()
    assert claimed is not None
    second = await engine.run_job(claimed)
    assert second["status"] == "ok"
    assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 1


@pytest.mark.asyncio
async def test_heart_rate_sync_merges_resting_samples(settings: Settings, db: Database):
    cloud = FakeCloud(
        {
            "heart_rate": [_item({"bpm": 71, "type": 0}, 1767315600)],
            "resting_heart_rate": [_item({"bpm": 52, "date_time": 1767315600}, 1767315600)],
        }
    )
    engine = make_engine(settings, db, cloud)
    job = {"id": db.create_job("u1", "heart_rate", mode="backfill", start_date="2026-01-02",
                               end_date="2026-01-02"),
           "user_id": "u1", "data_type": "heart_rate", "mode": "backfill",
           "start_date": "2026-01-02", "end_date": "2026-01-02"}
    result = await engine.run_job(job)
    assert result["status"] == "ok"
    types = {row["sample_type"] for row in db.query("SELECT sample_type FROM heart_rate_samples")}
    assert types == {"passive", "resting"}


@pytest.mark.asyncio
async def test_raw_payload_is_retained(settings: Settings, db: Database):
    cloud = FakeCloud({"steps": [_item({"steps": 7}, 1767315600)]})
    engine = make_engine(settings, db, cloud)
    job = {"id": db.create_job("u1", "daily_activity", mode="backfill", start_date="2026-01-02",
                               end_date="2026-01-02"),
           "user_id": "u1", "data_type": "daily_activity", "mode": "backfill",
           "start_date": "2026-01-02", "end_date": "2026-01-02"}
    await engine.run_job(job)
    raw = db.query_one("SELECT payload FROM raw_records")
    assert raw is not None
    assert json.loads(raw["payload"])["value"] == json.dumps({"steps": 7})


async def test_scheduled_failure_backs_off_and_resumes_existing_chunks(settings, db, auth, monkeypatch):
    settings = replace(settings, backfill_days=14, retry_attempts=1)
    now = datetime(2026, 1, 14, 15, 59, 30, tzinfo=UTC)
    today_in_shanghai = "2026-01-14"
    monkeypatch.setattr("mihp.db._now", lambda: now.isoformat())
    monkeypatch.setattr("mihp.services.scheduler.utcnow", lambda: now)
    monkeypatch.setattr("mihp.services.sync.today", lambda _: today_in_shanghai)

    class IntermittentCloud(FakeCloud):
        offline = True

        async def fetch_key(self, key, start, end, **kwargs):
            rows = await super().fetch_key(key, start, end, **kwargs)
            if self.offline and start == "2026-01-08":
                raise MiCloudError("simulated outage")
            return rows

    cloud = IntermittentCloud()
    auth.save_credentials("u1", "fixture")
    monkeypatch.setattr(auth, "is_connected", lambda: True)
    engine = SyncEngine(settings, db, auth, cloud)
    worker = Worker(settings, db, auth, cloud, engine)
    for data_type in DATA_TYPES:
        if data_type != "sleep":
            db.mark_sync_success("u1", data_type, None)

    assert await worker.run_once()
    [job] = db.list_jobs()
    assert job["status"] == "error"
    assert [chunk["status"] for chunk in db.job_detail(job["id"])["chunks"]] == ["done", "failed"]

    now += timedelta(seconds=30)
    today_in_shanghai = "2026-01-15"
    assert not await worker.run_once()

    cloud.offline = False
    now += timedelta(seconds=30)
    assert await worker.run_once()
    [retried_job] = db.list_jobs()
    assert retried_job["id"] == job["id"]
    assert retried_job["status"] == "done"
    assert retried_job["attempts"] == 2
    assert [(start, end) for _, _, start, end in cloud.calls] == [
        ("2026-01-01", "2026-01-07"),
        ("2026-01-08", "2026-01-14"),
        ("2026-01-08", "2026-01-14"),
    ]


async def test_incremental_retry_does_not_wait_for_the_normal_interval(settings, db, auth, monkeypatch):
    settings = replace(settings, backfill_days=1, retry_attempts=1)
    now = datetime(2026, 1, 14, 8, tzinfo=UTC)
    monkeypatch.setattr("mihp.db._now", lambda: now.isoformat())
    monkeypatch.setattr("mihp.services.scheduler.utcnow", lambda: now)
    auth.save_credentials("u1", "fixture")
    monkeypatch.setattr(auth, "is_connected", lambda: True)
    cloud = FakeCloud(failures=1)
    worker = Worker(settings, db, auth, cloud, SyncEngine(settings, db, auth, cloud))
    for data_type in DATA_TYPES:
        db.mark_sync_success("u1", data_type, None)
    job_id = db.create_job("u1", "body_measurements", priority=10)

    assert await worker.run_once()
    assert db.job_detail(job_id)["status"] == "error"

    now += timedelta(minutes=1)
    assert await worker.run_once()
    [job] = db.list_jobs()
    assert job["id"] == job_id
    assert job["status"] == "done"
