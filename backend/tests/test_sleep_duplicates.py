"""Multi-device sleep, including old databases and out-of-order sync chunks."""

import json
from dataclasses import replace
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from mihp.api.app import create_app
from mihp.db import TABLES, Database
from mihp.mcp_server import build_mcp
from mihp.services.diagnostics import Diagnostics
from mihp.services.query import QueryService
from mihp.xiaomi.mapping import map_sleep

DAY = "2026-01-02"
TZ = "Asia/Shanghai"
WAKE = int(datetime.fromisoformat("2026-01-02T08:31:00+08:00").timestamp())


def sample(sid, end=WAKE, minutes=528, *, detailed=False, nap=False):
    start = end - minutes * 60
    payload = {"bedtime": start, "wake_up_time": end, "duration": minutes, "is_nap": nap}
    if detailed:
        mid = start + 60 * 60
        payload["items"] = [
            {"start_time": start, "end_time": mid, "state": 1},
            {"start_time": mid, "end_time": end, "state": 2},
        ]
        payload["avg_hr"] = 59
    else:
        payload["items"] = [{"start_time": start, "end_time": end, "state": 6}]
    return {"sid": sid, "time": end, "zone_offset": 28800, "value": payload}


def store(db, items, user="u1"):
    db.save_raw(user, "sleep", items, source="sleep")
    return db.upsert("sleep", map_sleep(items, user, TZ))


@pytest.mark.parametrize("first", ["phone", "band", "together"])
def test_same_night_across_sync_batches_and_readers(settings, auth, db, first):
    auth.save_credentials("u1", "fixture")
    band = sample("band", detailed=True)
    phone = sample("phone", WAKE + 60, 551)
    if first == "together":
        store(db, [band, phone])
    else:
        for item in ([phone, band] if first == "phone" else [band, phone]):
            store(db, [item])
    store(db, [phone], user="u2")
    assert store(db, [phone, band])["changed"] == 0
    assert Diagnostics(db, settings).reparse("sleep", "u1")["added_or_changed"] == 0
    assert db.scalar("SELECT COUNT(*) FROM raw_records WHERE user_id='u1'") == 2
    assert next(row for row in db.coverage("u2") if row["data_type"] == "sleep")["rows"] == 1

    with TestClient(create_app(settings)) as client:
        dates = {"start": DAY, "end": DAY}
        sleep = client.get("/api/sleep", params=dates).json()["data"]
        assert [row["sleep_id"] for row in sleep["sessions"]] == ["band"]
        assert sleep["summary"]["nights"] == 1
        assert sleep["summary"]["avg_asleep_minutes"] == 528
        assert sleep["summary"]["stage_totals"] == {"deep": 60, "light": 468}
        overview = client.get("/api/overview", params={"date": DAY}).json()["data"]
        assert overview["sleep"]["asleep_minutes"] == 528
        calendar = client.get("/api/calendar", params={"month": DAY[:7]}).json()["data"]
        assert calendar["days"][1]["sleep_minutes"] == 528
        trends = client.get("/api/trends", params={**dates, "metric": "sleep_minutes"}).json()
        assert trends["data"]["points"][0]["value"] == 528
        types = client.get("/api/coverage").json()["data"]["types"]
        assert next(row for row in types if row["data_type"] == "sleep")["rows"] == 1


@pytest.mark.asyncio
async def test_same_anchor_keeps_both_sources_and_prefers_richer_reading(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    band, phone = sample("band", detailed=True), sample("phone")
    store(db, [band, phone])
    assert db.scalar("SELECT COUNT(*) FROM raw_records") == 2
    Diagnostics(db, settings).reparse("sleep", "u1")
    query = QueryService(db, settings, auth)
    mcp = build_mcp(query, settings, db)
    result = await mcp.call_tool("sleep", {"start_date": DAY, "end_date": DAY})
    data = json.loads(result[0].text)["data"]
    assert [row["sleep_id"] for row in data["sessions"]] == ["band"]


def test_distinct_segments_and_naps_survive_and_nights_count_wake_dates(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    store(db, [
        sample("band", WAKE - 4 * 3600, 240),
        sample("phone", WAKE, 180),
        sample("band", WAKE + 5 * 3600, 45, nap=True),
    ])
    query = QueryService(db, settings, auth)
    sleep = query.sleep(DAY, DAY)["data"]
    assert len(sleep["sessions"]) == 3
    assert len(query.sleep(DAY, DAY, include_naps=False)["data"]["sessions"]) == 2
    assert sleep["summary"]["nights"] == 1
    assert sleep["summary"]["avg_asleep_minutes"] == 420
    assert sleep["summary"]["stage_totals"] == {"unknown": 420}
    assert len(sleep["nightly"]) == 1
    assert sleep["nightly"][0]["session_count"] == 2
    assert sleep["nightly"][0]["time_asleep_minutes"] == 420
    assert query.overview(DAY)["data"]["sleep"]["asleep_minutes"] == 420
    assert query.trends("sleep_minutes", DAY, DAY)["data"]["summary"]["total"] == 420


def test_late_correction_can_restore_a_previously_overlapping_session(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    phone = sample("phone", WAKE + 60, 551)
    store(db, [sample("band", detailed=True), phone])
    query = QueryService(db, settings, auth)
    assert len(query.sleep(DAY, DAY)["data"]["sessions"]) == 1
    corrected = sample("phone", WAKE + 4 * 3600, 45, nap=True)
    corrected["time"] = phone["time"]
    store(db, [corrected])
    assert len(query.sleep(DAY, DAY)["data"]["sessions"]) == 2


def test_overlap_threshold_and_different_wake_dates(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    query = QueryService(db, settings, auth)
    midnight = int(datetime.fromisoformat(DAY + "T00:00:00+08:00").timestamp())
    # The two sources straddle midnight. Filtering to just one day must not
    # bring the less detailed duplicate back into the result.
    store(db, [sample("band", midnight + 60, 180, detailed=True)])
    store(db, [sample("phone", midnight - 60, 180)])
    previous = "2026-01-01"
    assert query.sleep(previous, previous)["data"]["sessions"] == []
    assert query.sleep(DAY, DAY)["data"]["summary"]["avg_asleep_minutes"] == 180
    store(db, [sample("a", WAKE, 60), sample("b", WAKE + 1800, 60)])
    # Exactly half of the longer interval is not enough to discard a record.
    assert len(query.sleep(DAY, DAY)["data"]["sessions"]) == 3


@pytest.mark.parametrize("legacy_prefix", ["sleep|", ""])
def test_upgrade_resolves_old_rows_and_can_retry_after_interruption(settings, monkeypatch, legacy_prefix):
    db = Database(settings.db_path)
    spec = TABLES["sleep"]
    legacy = replace(spec, columns=tuple(c for c in spec.columns if c[0] != "signal_count"))
    with monkeypatch.context() as old:
        old.setitem(TABLES, "sleep", legacy)
        old.setattr(Database, "_init_sleep", lambda self, conn: None)
        db.init()
        db.conn.execute("UPDATE schema_meta SET version=3")
        band = sample("band", detailed=True)
        phone = sample("phone", WAKE + 60, 551)
        rows = map_sleep([band, phone], "u1", TZ)
        rows[1]["stages"] = json.dumps([{"stage": "light", "minutes": 551}])
        for row in rows:
            db.conn.execute(legacy.upsert_sql, [
                row.get(column, "2026-01-02") for column in legacy.insert_columns
            ])
        # Only the phone has a raw row. A legacy normalized row alone is still usable.
        phone["value"] = json.dumps(phone["value"])
        db.conn.execute(
            "INSERT INTO raw_records VALUES ('u1', 'sleep', ?, ?, '2026-01-02')",
            (f"{legacy_prefix}{phone['time']}", json.dumps(phone)),
        )

    def interrupt(conn, user_id):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(db, "_resolve_sleep", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            db.init()
    assert db.scalar("SELECT version FROM schema_meta") == 3
    assert "duplicate_of" not in {row["name"] for row in db.query("PRAGMA table_info(sleep_sessions)")}
    db.init()
    db.init()
    assert db.scalar("SELECT version FROM schema_meta") == 4
    assert db.scalar("SELECT COUNT(*) FROM sleep_sessions") == 2
    assert db.scalar("SELECT COUNT(*) FROM effective_sleep_sessions") == 1
    assert db.scalar("SELECT sleep_id FROM effective_sleep_sessions") == "band"
    stages = db.scalar("SELECT stages FROM sleep_sessions WHERE sleep_id='phone'")
    assert json.loads(stages) == [{"stage": "unknown", "minutes": 551}]
    assert db.scalar("SELECT COUNT(*) FROM raw_records") == 1
    corrected = sample("phone", WAKE + 60, 500)
    store(db, [corrected])
    assert Diagnostics(db, settings).reparse("sleep", "u1")["added_or_changed"] == 0
    assert db.scalar("SELECT duration_minutes FROM sleep_sessions WHERE sleep_id='phone'") == 500
    db.close()
