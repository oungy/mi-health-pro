from __future__ import annotations

import json
from datetime import UTC, datetime

from mihp.xiaomi.mapping import (
    map_abnormal,
    map_body,
    map_daily,
    map_heart_rate,
    map_resting_heart_rate,
    map_sleep,
    map_spo2,
    map_stress,
    map_workouts,
)

TZ = "Asia/Shanghai"
USER = "u1"


def item(value: dict, time_: int, offset: int = 28800, **extra) -> dict:
    return {
        "time": time_,
        "zone_offset": offset,
        "zone_name": "Asia/Shanghai",
        "value": json.dumps(value),
        **extra,
    }


def test_daily_activity_sums_minute_slices_into_one_day():
    # 2026-01-02T09:00+08:00 and 18:00+08:00 are the same local day.
    items = [
        item({"steps": 100, "distance": 80, "calories": 10}, 1767315600),
        item({"steps": 250, "distance": 190, "calories": 25}, 1767348000),
    ]
    rows = map_daily(items, [], USER, TZ)
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-01-02"
    assert rows[0]["steps"] == 350
    assert rows[0]["distance_m"] == 270.0
    assert rows[0]["active_kcal"] == 35.0


def test_daily_activity_prefers_dedicated_calorie_series():
    steps = [item({"steps": 100, "distance": 80, "calories": 10}, 1767315600)]
    calories = [
        item({"calories": 40}, 1767315600),
        item({"calories": 60}, 1767348000),
    ]
    rows = map_daily(steps, calories, USER, TZ)
    assert rows[0]["active_kcal"] == 100.0


def test_daily_activity_never_invents_a_zero_day():
    rows = map_daily([], [], USER, TZ)
    assert rows == []


def test_daily_activity_day_reports_override_minute_samples_by_calendar_day():
    report_time = int(datetime(2026, 1, 2, tzinfo=UTC).timestamp())
    steps = [item({"steps": 900, "distance": 400, "calories": 54}, report_time + 43200)]
    calories = [item({"calories": 80}, report_time + 43200)]
    reports = {
        "daily_report:steps": [
            item({"steps": 600, "distance": 399, "calories": 17}, report_time, update_time=report_time + 600),
            item({"steps": 480, "distance": 320}, report_time, update_time=report_time + 60),
        ],
        "daily_report:calories": [item({"calories": 45}, report_time)],
        "daily_report:intensity": [item({"duration": 0}, report_time)],
    }

    rows = map_daily(steps, calories, USER, "America/Los_Angeles", reports=reports)

    assert len(rows) == 1
    assert rows[0]["date"] == "2026-01-02"
    assert rows[0]["steps"] == 600
    assert rows[0]["distance_m"] == 399
    assert rows[0]["active_kcal"] == 45
    assert rows[0]["active_minutes"] == 0


def test_daily_activity_fallback_deduplicates_overlapping_device_minutes():
    steps = [
        item({"steps": 50, "distance": 35}, 1767315600, sid="band"),
        item({"steps": 20, "distance": 15}, 1767315610, sid="phone"),
        item({"steps": 30, "distance": 20}, 1767315660, sid="phone"),
    ]
    calories = [item({"calories": 8}, 1767315600), item({"calories": 5}, 1767315640)]
    [row] = map_daily(steps, calories, USER, TZ)

    assert row["steps"] == 80
    assert row["distance_m"] == 55
    assert row["active_kcal"] == 8
    assert row["active_minutes"] is None


def test_heart_rate_filters_impossible_values_and_marks_type():
    items = [
        item({"bpm": 72, "type": 0}, 1767315600),
        item({"bpm": 999, "type": 1}, 1767315660),
        item({"bpm": 0, "type": 1}, 1767315720),
        item({"bpm": 120, "type": 1}, 1767315780),
    ]
    rows = map_heart_rate(items, USER, TZ)
    assert {row["bpm"] for row in rows} == {72, 120}
    assert {row["sample_type"] for row in rows} == {"passive", "active"}


def test_resting_heart_rate_uses_measurement_timestamp():
    rows = map_resting_heart_rate(
        [item({"bpm": 54, "date_time": 1767315600}, 1767400000)], USER, TZ
    )
    assert rows[0]["sample_type"] == "resting"
    assert rows[0]["ts"].startswith("2026-01-02")


def test_sleep_stages_and_wake_day_attribution():
    payload = {
        "bedtime": 1767308400,  # 2026-01-02 07:00 +08:00 (23:00 previous day UTC)
        "wake_up_time": 1767333600,
        "duration": 420,
        "awake_duration": 30,
        "score": 88,
        "items": [
            {"start_time": 1767308400, "end_time": 1767312000, "state": 1},
            {"start_time": 1767312000, "end_time": 1767315600, "state": 2},
            {"start_time": 1767315600, "end_time": 1767317400, "state": 5},
            {"start_time": 1767317400, "end_time": 1767319200, "state": 4},
        ],
    }
    rows = map_sleep([item(payload, 1767333600, sid="s1")], USER, TZ)
    assert len(rows) == 1
    row = rows[0]
    assert row["time_asleep_minutes"] == 390
    assert row["time_awake_minutes"] == 30
    assert row["sleep_score"] == 88
    stages = {stage["stage"]: stage["minutes"] for stage in json.loads(row["stages"])}
    assert stages == {"deep": 60, "light": 60, "rem": 30, "awake": 30}


def test_sleep_skips_records_without_a_valid_range():
    rows = map_sleep([item({"duration": 100}, 1767333600)], USER, TZ)
    assert rows == []


def test_body_skips_zero_weight_and_converts_muscle_rate():
    items = [
        item({"weight": 0, "bmi": 0}, 1767315600),
        item({"weight": 70, "bmi": 22.5, "body_fat_rate": 18.2, "muscle_rate": 40}, 1767402000),
    ]
    rows = map_body(items, USER, TZ)
    assert len(rows) == 1
    assert rows[0]["weight_kg"] == 70.0
    assert rows[0]["muscle_mass_kg"] == 28.0
    assert rows[0]["body_fat_pct"] == 18.2


def test_spo2_and_stress_reject_out_of_range_values():
    spo2 = map_spo2([item({"spo2": 97}, 1767315600), item({"spo2": 10}, 1767315660)], USER, TZ)
    assert [row["spo2_pct"] for row in spo2] == [97]
    stress = map_stress(
        [item({"stress": 20}, 1767315600), item({"stress": 75}, 1767315660)], USER, TZ
    )
    assert [row["level"] for row in stress] == ["low", "high"]


def test_workout_duration_and_type():
    payload = {
        "start_time": 1767315600,
        "end_time": 1767319200,
        "duration": 3600,
        "distance": 5200,
        "calories": 320,
        "avg_hrm": 140,
    }
    rows = map_workouts([item(payload, 1767315600, sid="w1", key="running")], USER, TZ)
    assert rows[0]["duration_minutes"] == 60
    assert rows[0]["distance_m"] == 5200.0
    assert rows[0]["activity_type"] in ("running", "workout")


def test_abnormal_heart_beat_duration():
    rows = map_abnormal(
        [item({"start_time": 1767315600, "end_time": 1767315900}, 1767315600)], USER, TZ
    )
    assert rows[0]["duration_seconds"] == 300
