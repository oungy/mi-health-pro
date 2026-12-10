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


def test_status_without_account(client):
    payload = client.get("/api/status").json()
    assert payload["status"] == "ok"
    assert payload["data"]["account"]["configured"] is False
    assert payload["data"]["last_synced_at"] is None
    assert payload["data"]["stale"] is True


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
    assert data["activity"]["steps"] == 8231
    assert data["activity"]["rings"]["steps"] == 1.0  # ring progress is capped
    assert data["activity"]["rings"]["active_kcal"] == pytest.approx(320 / 500)
    assert "last_synced_at" in payload["meta"]
    assert "data_as_of" in payload["meta"]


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


def test_bad_date_rejected(client):
    response = client.get("/api/daily?start=2026-13-01")
    assert response.status_code == 422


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
