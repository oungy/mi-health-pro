"""A chart can request just the latest measurements without changing its statistics."""

import pytest
from fastapi.testclient import TestClient

from mihp.api.app import create_app


@pytest.fixture
def client(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    records = [
        ("u1", "2026-01-01", 1, 90, 72, "high"),
        ("u1", "2026-01-01", 2, 94, 40, "medium"),
        ("u1", "2026-01-02", 1, 95, 10, "low"),
        ("u2", "2026-01-02", 2, 99, 99, "high"),
        ("u1", "2026-01-03", 1, 98, 98, "high"),
    ]
    # Insert out of order to exercise selection by timestamp rather than insertion.
    for user, day, hour, oxygen, stress, level in reversed(records):
        ts = f"{day}T0{hour}:00:00+00:00"
        common = {"user_id": user, "id": ts, "ts": ts, "local_date": day}
        db.upsert("spo2", [{**common, "spo2_pct": oxygen}])
        db.upsert("stress", [{**common, "stress_score": stress, "level": level}])
    with TestClient(create_app(settings)) as api:
        yield api


@pytest.mark.parametrize("limit", [1, 2, 20])
@pytest.mark.parametrize(
    ("metric", "expected"),
    [
        ("spo2", {
            "count": 3, "min": 90, "max": 95, "avg": 93.0, "low_count": 2,
            "daily_avg": {"2026-01-01": 92.0, "2026-01-02": 95.0},
        }),
        ("stress", {
            "count": 3, "min": 10, "max": 72, "avg": 40.7,
            "levels": {"high": 1, "medium": 1, "low": 1},
            "daily_avg": {"2026-01-01": 56.0, "2026-01-02": 10.0},
        }),
    ],
)
def test_sample_limit_preserves_full_range(client, metric, expected, limit):
    params = {"start": "2026-01-01", "end": "2026-01-02"}
    full = client.get(f"/api/{metric}", params=params).json()
    limited = client.get(f"/api/{metric}", params={**params, "limit": limit}).json()
    assert limited["data"]["summary"] == full["data"]["summary"] == expected
    assert limited["data"]["samples"] == full["data"]["samples"][-limit:]
    assert [s["ts"] for s in full["data"]["samples"]] == [
        "2026-01-01T01:00:00+00:00", "2026-01-01T02:00:00+00:00", "2026-01-02T01:00:00+00:00",
    ]
    assert limited["meta"]["data_as_of"] == "2026-01-02T01:00:00+00:00"


@pytest.mark.parametrize("metric", ["spo2", "stress"])
def test_empty_range_with_sample_limit(client, metric):
    params = {"start": "2026-01-04", "end": "2026-01-04", "limit": 1}
    response = client.get(f"/api/{metric}", params=params).json()
    assert response["data"]["samples"] == []
    assert response["data"]["summary"] == {
        "count": 0, "min": None, "max": None, "avg": None, "daily_avg": {},
        **({"levels": {}} if metric == "stress" else {"low_count": 0}),
    }
    assert response["meta"]["data_as_of"] is None
