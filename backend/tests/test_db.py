from __future__ import annotations

import pytest

from mihp.db import Database


def _activity(day: str, steps: int, user: str = "u1") -> dict:
    return {
        "user_id": user,
        "id": f"mi:act:{day}",
        "date": day,
        "steps": steps,
        "distance_m": 0.0,
        "active_kcal": 0.0,
        "total_kcal": None,
        "floors": None,
        "active_minutes": None,
        "timezone": "Asia/Shanghai",
        "collected_at": None,
    }


def test_read_snapshot_is_consistent_while_worker_writes(db: Database):
    worker = Database(db.path)
    try:
        with db.read_snapshot():
            assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 0
            worker.upsert("daily_activity", [_activity("2026-01-02", 1000)])
            with db.read_snapshot():
                assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 0
            assert db.conn.in_transaction
        assert db.scalar("SELECT COUNT(*) FROM daily_activity") == 1
        assert not db.conn.in_transaction
    finally:
        worker.close()


def test_coverage_keeps_counts_and_bounds_per_user(db: Database):
    db.upsert("daily_activity", [
        _activity("2026-01-07", 7), _activity("2026-01-02", 2),
        _activity("2026-01-01", 1, "other"),
    ])
    by_type = {row["data_type"]: row for row in db.coverage("u1")}
    assert by_type["daily_activity"] == {
        "data_type": "daily_activity", "rows": 2, "first": "2026-01-02", "last": "2026-01-07",
    }
    assert by_type["heart_rate"] == {
        "data_type": "heart_rate", "rows": 0, "first": None, "last": None,
    }


def test_upsert_is_idempotent(db: Database):
    first = db.upsert("daily_activity", [_activity("2026-01-02", 1000)])
    assert first == {"records": 1, "changed": 1, "unchanged": 0}

    second = db.upsert("daily_activity", [_activity("2026-01-02", 1000)])
    assert second["records"] == 1
    assert second["changed"] == 0
    assert second["unchanged"] == 1

    rows = db.query("SELECT COUNT(*) AS c FROM daily_activity")
    assert rows[0]["c"] == 1


def test_upsert_updates_changed_values_only(db: Database):
    db.upsert("daily_activity", [_activity("2026-01-02", 1000)])
    before = db.query_one("SELECT updated_at, created_at FROM daily_activity")
    db.upsert("daily_activity", [_activity("2026-01-02", 1200)])
    row = db.query_one("SELECT steps, updated_at, created_at FROM daily_activity")
    assert row["steps"] == 1200
    # Unchanged rows must not be rewritten; changed values are.
    assert before is not None
    assert row["created_at"] == before["created_at"]


def test_sync_cursor_never_regresses(db: Database):
    db.mark_sync_success("u1", "heart_rate", "2026-01-05T00:00:00+00:00")
    db.mark_sync_success("u1", "heart_rate", "2026-01-03T00:00:00+00:00")
    state = db.get_sync_state("u1", "heart_rate")
    assert state["cursor_at"] == "2026-01-05T00:00:00+00:00"
    assert state["consecutive_failures"] == 0


def test_failure_counter_then_reset(db: Database):
    db.mark_sync_failure("u1", "sleep", "boom")
    db.mark_sync_failure("u1", "sleep", "boom again")
    assert db.get_sync_state("u1", "sleep")["consecutive_failures"] == 2
    db.mark_sync_success("u1", "sleep", None)
    state = db.get_sync_state("u1", "sleep")
    assert state["consecutive_failures"] == 0
    assert state["last_error"] is None


def test_create_job_deduplicates_pending_work(db: Database):
    first = db.create_job("u1", "sleep", mode="incremental")
    second = db.create_job("u1", "sleep", mode="incremental")
    assert first == second
    assert len(db.list_jobs()) == 1


def test_claim_and_recover_interrupted_jobs(db: Database):
    job_id = db.create_job("u1", "sleep", mode="incremental")
    claimed = db.claim_job()
    assert claimed is not None and claimed["id"] == job_id
    assert claimed["status"] == "running"
    assert db.claim_job() is None

    assert db.recover_interrupted_jobs() == 1
    again = db.claim_job()
    assert again is not None and again["id"] == job_id
    assert again["attempts"] == 2


def test_chunk_progress_survives_recovery(db: Database):
    job_id = db.create_job("u1", "sleep")
    db.claim_job()
    db.ensure_chunks(job_id, [("2026-01-01", "2026-01-07"), ("2026-01-08", "2026-01-14")])
    db.mark_chunk(job_id, 0, "done", 12)
    db.mark_chunk(job_id, 1, "running")

    db.recover_interrupted_jobs()
    pending = db.pending_chunks(job_id)
    assert [chunk["seq"] for chunk in pending] == [1]
    assert pending[0]["status"] == "pending"


def test_api_keys_store_only_hash(db: Database):
    from mihp.security import hash_api_key

    db.add_api_key("claude", "mihp_abcd", hash_api_key("mihp_secret"), "read,sync")
    assert db.find_api_key(hash_api_key("mihp_secret")) is not None
    assert db.find_api_key("mihp_secret") is None
    stored = db.list_api_keys()[0]
    assert "digest" not in stored
    assert stored["prefix"] == "mihp_abcd"


def test_credentials_roundtrip(db: Database):
    db.save_credentials("u1", "cn", "ciphertext")
    row = db.load_credentials()
    assert row["user_id"] == "u1"
    assert row["secret"] == "ciphertext"
    db.save_credentials("u1", "cn", "rotated")
    assert db.load_credentials()["secret"] == "rotated"
    db.clear_credentials()
    assert db.load_credentials() is None


@pytest.mark.parametrize("rows", [0, 1, 50])
def test_raw_records_are_deduplicated(db: Database, rows: int):
    items = [{"time": 1000 + i, "value": "{}"} for i in range(rows)]
    db.save_raw("u1", "steps", items)
    db.save_raw("u1", "steps", items)
    count = db.scalar("SELECT COUNT(*) FROM raw_records")
    assert count == rows
def test_account_job_claim_leaves_other_accounts_pending(db):
    unrelated = db.create_job("other", "sleep", priority=10)
    own = db.create_job("active", "sleep", priority=100)

    assert db.claim_job(user_id="active")["id"] == own
    assert db.job_detail(unrelated)["status"] == "pending"


def test_credential_rotation_preserves_new_binding(db):
    db.save_credentials("active", "cn", "current-secret")

    assert not db.replace_credential_secret("outdated-secret", "rotated-old-secret")
    assert db.load_credentials()["secret"] == "current-secret"
    assert db.replace_credential_secret("current-secret", "rotated-current-secret")
    assert db.load_credentials()["secret"] == "rotated-current-secret"


def test_legacy_credentials_gain_stable_binding_without_losing_secret(tmp_path):
    db = Database(tmp_path / "legacy.db")
    try:
        db.conn.executescript("""
            CREATE TABLE credentials (
                id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, region TEXT NOT NULL,
                secret TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            INSERT INTO credentials VALUES (1, 'legacy', 'cn', 'fixture-secret', 'then', 'then');
        """)

        db.init()
        legacy = db.load_credentials()
        assert legacy["user_id"] == "legacy"
        assert legacy["secret"] == "fixture-secret"
        assert legacy["binding_id"]
        db.init()
        assert db.load_credentials()["binding_id"] == legacy["binding_id"]
    finally:
        db.close()
