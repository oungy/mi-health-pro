from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from mihp.api.app import create_app
from mihp.config import Settings
from mihp.db import Database
from mihp.services.scheduler import Worker
from mihp.services.sync import DATA_TYPES


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def _seed(db_path, user: str = "u1") -> None:
    db = Database(db_path)
    db.init()
    db.upsert(
        "daily_activity",
        [
            {
                "user_id": user,
                "id": "mi:act:2026-01-02",
                "date": "2026-01-02",
                "steps": 8231,
                "distance_m": 6120.0,
                "active_kcal": 320.0,
                "total_kcal": None,
                "floors": None,
                "active_minutes": 42,
                "timezone": "Asia/Shanghai",
                "collected_at": "2026-01-02T13:00:00+00:00",
            }
        ],
    )
    db.mark_sync_success(user, "daily_activity", "2026-01-02T13:00:00+00:00")


def test_liveness(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_web_serves_assets_and_only_the_app_entry_for_client_routes(settings, tmp_path):
    dist = tmp_path / "web"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("app entry", encoding="utf-8")
    (dist / "logo.png").write_bytes(b"logo")
    (dist / "assets" / "app.js").write_bytes(b"bundle")
    (dist / "sync").write_bytes(b"unrelated file")
    with TestClient(create_app(replace(settings, frontend_dist=dist))) as web:
        assert web.get("/").text == "app entry"
        assert web.get("/sync").text == "app entry"
        assert web.get("/settings").text == "app entry"
        assert web.get("/logo.png").content == b"logo"
        assert web.get("/assets/app.js").content == b"bundle"
        assert web.get("/api/health").json() == {"status": "ok"}


def test_status_without_account(client):
    payload = client.get("/api/status").json()
    assert payload["status"] == "ok"
    assert payload["data"]["account"]["configured"] is False
    assert payload["data"]["last_synced_at"] is None
    assert payload["data"]["stale"] is True


def test_status_can_skip_history_counts(client, settings, db, auth, monkeypatch):
    auth.save_credentials("u1", "fixture")
    _seed(settings.db_path)
    _seed(settings.db_path, "another")
    db.create_job("u1", "heart_rate")
    full = client.get("/api/status").json()
    assert full["data"]["types"][0]["rows"] == 1

    scanned = []
    def record_scan(self, user_id):
        scanned.append(user_id)
        return []

    monkeypatch.setattr(Database, "coverage", record_scan)
    poll = client.get("/api/status?include_counts=false").json()
    assert not scanned
    full["data"]["types"][0]["rows"] = None
    assert poll == full


def test_overview_shape(client, settings, db):
    _seed(settings.db_path)
    from mihp.security import CredentialCipher

    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "u1", "cn", cipher.encrypt_json({"user_id": "u1", "pass_token": "t", "region": "cn"})
    )
    payload = client.get("/api/overview?date=2026-01-02").json()
    assert payload["status"] == "ok"
    data = payload["data"]
    assert data["date"] == "2026-01-02"
    assert data["activity"]["available"] is True
    assert data["activity"]["steps"] == 8231
    assert data["activity"]["rings"]["steps"] == 1.0  # ring progress is capped
    assert data["activity"]["rings"]["active_kcal"] == pytest.approx(320 / 500)
    assert "last_synced_at" in payload["meta"]
    assert "data_as_of" in payload["meta"]


def test_missing_activity_differs_from_a_recorded_zero(client, db, auth):
    auth.save_credentials("u1", "fixture")
    url = "/api/overview?date=2026-01-02"
    assert client.get(url).json()["data"]["activity"]["available"] is False
    db.upsert("daily_activity", [{
        "user_id": "u1", "id": "zero", "date": "2026-01-02", "steps": 0,
        "distance_m": 0.0, "active_kcal": 0.0,
    }])
    activity = client.get(url).json()["data"]["activity"]
    assert activity["available"] is True
    assert activity["steps"] == 0


def test_overview_uses_the_most_recent_workout_for_freshness(client, db, auth):
    auth.save_credentials("u1", "fixture")
    db.upsert("workouts", [
        {"user_id": "u1", "id": hour, "workout_id": hour, "activity_type": "walk",
         "start_at": f"2026-01-02T{hour}:00:00+00:00", "end_at": f"2026-01-02T{hour}:20:00+00:00",
         "local_date": "2026-01-02", "duration_minutes": 20}
        for hour in ("08", "12")
    ])
    payload = client.get("/api/overview?date=2026-01-02").json()
    assert payload["meta"]["data_as_of"] == "2026-01-02T12:00:00+00:00"


def test_daily_series(client, settings, db):
    _seed(settings.db_path)
    from mihp.security import CredentialCipher

    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "u1", "cn", cipher.encrypt_json({"user_id": "u1", "pass_token": "t", "region": "cn"})
    )
    payload = client.get("/api/daily?start=2026-01-01&end=2026-01-03").json()
    assert len(payload["data"]["days"]) == 1
    assert payload["data"]["days"][0]["steps"] == 8231


def test_trends_validation(client):
    assert client.get("/api/trends?metric=nope").status_code == 422
    assert client.get("/api/trends?metric=steps&granularity=hour").status_code == 422


@pytest.mark.parametrize(
    ("metric", "granularity", "expected"),
    [
        ("distance_km", "day", [6.12, 1.5]),
        ("distance_km", "week", [7.62]),
        ("steps", "week", [9231]),
        ("steps", "month", [9231]),
    ],
)
def test_activity_trends_scale_and_sum(client, settings, db, auth, metric, granularity, expected):
    _seed(settings.db_path)
    auth.save_credentials("u1", "fixture")
    db.upsert("daily_activity", [{
        "user_id": "u1", "id": "mi:act:2026-01-03", "date": "2026-01-03",
        "steps": 1000, "distance_m": 1500.0, "active_kcal": 10.0,
        "timezone": settings.timezone,
    }])

    response = client.get("/api/trends", params={
        "metric": metric, "granularity": granularity, "start": "2026-01-02", "end": "2026-01-03",
    })
    assert response.status_code == 200
    data = response.json()["data"]
    assert [point["value"] for point in data["points"]] == pytest.approx(expected)
    assert data["summary"]["total"] == pytest.approx(sum(expected))


@pytest.mark.parametrize(
    ("sampling", "limit", "expected_bpm", "truncated"),
    [("latest", 2, [60, 80], True), ("range", 2, [150, 80], True),
     ("range", 1, [80], True), ("range", 5, [150, 60, 80], False)],
)
def test_heart_rate_limit_only_applies_to_chart_samples(
    client, db, auth, sampling, limit, expected_bpm, truncated,
):
    auth.save_credentials("u1", "fixture")
    db.upsert("heart_rate", [
        {"user_id": "u1", "id": str(day), "ts": f"2026-01-0{day}T08:00:00+00:00",
         "local_date": f"2026-01-0{day}", "bpm": bpm, "sample_type": kind}
        for day, bpm, kind in [(1, 150, "active"), (2, 60, "resting"), (3, 80, "active")]
    ])

    response = client.get("/api/heart-rate", params={
        "start": "2026-01-01", "end": "2026-01-03", "limit": limit, "sampling": sampling,
    })
    assert response.status_code == 200
    data = response.json()["data"]
    assert [row["bpm"] for row in data["samples"]] == expected_bpm
    assert data["summary"] == {
        "count": 3, "min": 60, "max": 150, "avg": 96.7, "resting": 60,
        "by_type": {"active": {"count": 2, "avg": 115.0}, "resting": {"count": 1, "avg": 60.0}},
        "truncated": truncated,
    }


def test_bad_date_rejected(client):
    response = client.get("/api/daily?start=2026-13-01")
    assert response.status_code == 422


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "0000-01"])
def test_invalid_calendar_month_rejected(client, month):
    assert client.get("/api/calendar", params={"month": month}).status_code == 422


@pytest.mark.parametrize("dates", [
    {"start_date": "2026-02-30"},
    {"end_date": "20260101"},
    {"start_date": "2026-01-03", "end_date": "2026-01-01"},
])
def test_invalid_sync_dates_are_rejected_before_queueing(client, auth, db, dates):
    auth.save_credentials("u1", "fixture")
    assert client.post("/api/sync", json=dates).status_code == 422
    assert db.list_jobs() == []


def test_sync_requires_account(client):
    response = client.post("/api/sync", json={"data_types": ["daily_activity"]})
    assert response.status_code == 409


def test_sync_enqueues_without_running(client, settings, db):
    from mihp.security import CredentialCipher

    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "u1", "cn", cipher.encrypt_json({"user_id": "u1", "pass_token": "t", "region": "cn"})
    )
    response = client.post("/api/sync", json={"data_types": ["sleep", "spo2"]})
    assert response.status_code == 200
    body = response.json()
    assert len(body["data"]["enqueued"]) == 2
    jobs = client.get("/api/sync/jobs").json()["data"]["jobs"]
    assert {job["data_type"] for job in jobs} == {"sleep", "spo2"}
    assert all(job["status"] == "pending" for job in jobs)


def test_unknown_sync_type_rejected(client, settings, db):
    from mihp.security import CredentialCipher

    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "u1", "cn", cipher.encrypt_json({"user_id": "u1", "pass_token": "t", "region": "cn"})
    )
    response = client.post("/api/sync", json={"data_types": ["blood"]})
    assert response.status_code == 422


def test_sync_status_and_history_are_scoped_to_active_account(client, db, auth):
    auth.save_credentials("active", "fixture")
    old_job = db.create_job("previous", "sleep")
    db.finish_job(old_job, "error", "previous sync failed")
    for day in range(1, 24):
        db.create_job("active", "daily_activity", start_date=f"2026-01-{day:02d}")

    status = client.get("/api/status").json()["data"]
    assert status["queue"] == {"pending": 23, "running": 0, "failed": 0}
    assert all(job["user_id"] == "active" for job in status["jobs"])
    assert len(client.get("/api/sync/jobs").json()["data"]["jobs"]) == 23
    assert client.get(f"/api/sync/jobs/{old_job}").status_code == 404
    assert client.post(f"/api/sync/jobs/{old_job}/retry").status_code == 404
    assert client.post("/api/sync/retry-failed").json()["data"]["retried"] == []


def test_manual_retry_preserves_progress_and_does_not_requeue_running_job(client, db, auth):
    auth.save_credentials("u1", "fixture")
    job_id = db.create_job("u1", "sleep", mode="backfill")
    db.ensure_chunks(job_id, [("2026-01-01", "2026-01-07"), ("2026-01-08", "2026-01-14")])
    db.mark_chunk(job_id, 0, "done", 7)
    db.mark_chunk(job_id, 1, "failed", error="fixture failure")
    db.finish_job(job_id, "error", "fixture failure")

    response = client.post(f"/api/sync/jobs/{job_id}/retry")
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "pending"

    assert db.claim_job(user_id="u1")["id"] == job_id
    assert client.post(f"/api/sync/jobs/{job_id}/retry").status_code == 409
    assert db.job_detail(job_id)["status"] == "running"
    assert [chunk["seq"] for chunk in db.pending_chunks(job_id)] == [1]


def test_api_key_lifecycle(client):
    created = client.post("/api/keys", json={"name": "claude", "scopes": ["read"]})
    assert created.status_code == 200
    key = created.json()["data"]["key"]
    assert key.startswith("mihp_")

    listed = client.get("/api/keys").json()["data"]["keys"]
    assert len(listed) == 1
    assert "digest" not in listed[0]

    key_id = created.json()["data"]["id"]
    assert client.delete(f"/api/keys/{key_id}").status_code == 200
    assert client.get("/api/keys").json()["data"]["keys"] == []


def test_settings_roundtrip(client):
    updated = client.put("/api/settings", json={"sync_interval_minutes": 15, "auto_sync_enabled": False})
    assert updated.status_code == 200
    settings = client.get("/api/settings").json()["data"]
    assert settings["sync_interval_minutes"] == 15
    assert settings["auto_sync_enabled"] is False
    status = client.get("/api/status?include_counts=false").json()["data"]
    assert status["auto_sync_enabled"] is False
    assert status["backfill_days"] == settings["backfill_days"]


@pytest.mark.parametrize(
    ("saved_minutes", "elapsed_minutes", "expected"),
    [
        (None, 5, {"daily_activity", "heart_rate"}),
        (None, 10, {"daily_activity", "heart_rate", "spo2", "stress"}),
        (60, 6, set()),
        (60, 30, {"sleep", "workouts"}),
        (60, 60, set(DATA_TYPES) - {"body_measurements"}),
    ],
)
def test_worker_uses_saved_sync_interval(
    settings, monkeypatch, saved_minutes, elapsed_minutes, expected
):
    settings = replace(settings, sync_interval_minutes=5, min_interval_minutes=5, require_auth=False)
    app = create_app(settings)
    state = app.state
    worker = Worker(settings, state.db, state.auth, state.client, state.engine)
    last_sync = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr("mihp.db._now", lambda: last_sync.isoformat())
    current_time = last_sync + timedelta(minutes=elapsed_minutes)
    monkeypatch.setattr("mihp.services.scheduler.utcnow", lambda: current_time)

    with TestClient(app) as client:
        for data_type in DATA_TYPES:
            state.db.mark_sync_success("u1", data_type, None)
        if saved_minutes is not None:
            response = client.put("/api/settings", json={"sync_interval_minutes": saved_minutes})
            assert response.status_code == 200
            status = client.get("/api/status")
            assert status.status_code == 200
            assert status.json()["data"]["interval_minutes"] == saved_minutes

        worker.schedule_due("u1")

    assert {job["data_type"] for job in state.db.list_jobs()} == expected


def test_require_auth_blocks_anonymous(settings: Settings):
    strict = Settings.from_env(
        data_dir=settings.data_dir,
        db_path=settings.db_path,
        master_key=settings.master_key,
        require_auth=True,
    )
    app = create_app(strict)
    with TestClient(app) as client:
        assert client.get("/api/status").status_code == 401
        created = client.post("/api/keys", json={"name": "x"})
        # Creating a key is itself protected; bootstrap through the database instead.
        assert created.status_code == 401
        db = Database(strict.db_path)
        db.init()
        from mihp.security import hash_api_key, issue_api_key

        issued = issue_api_key()
        db.add_api_key("bootstrap", issued.prefix, hash_api_key(issued.plaintext), "read,sync,admin")
        response = client.get("/api/status", headers={"X-API-Key": issued.plaintext})
        assert response.status_code == 200


def test_mcp_streamable_http_handshake(client):
    """The SPA catch-all must not swallow POST /mcp (regression: 405)."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    }
    response = client.post(
        "/mcp",
        json=payload,
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert response.status_code == 200
    assert "mi-health-pro" in response.text
    assert "tools" in response.text
