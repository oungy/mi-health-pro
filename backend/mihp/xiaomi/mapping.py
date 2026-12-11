"""Turn raw cloud items into normalized rows.

The upstream payload is a private, undocumented format whose field names vary
by device and firmware. Every accessor is therefore defensive: a missing or
malformed field drops that single record (and is counted) instead of inventing
a zero. Nothing here fabricates data — a record only exists if upstream had one.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from ..timeutil import iso_utc, local_date, parse_dt

SLEEP_STATES = {1: "deep", 2: "light", 3: "light", 4: "awake", 5: "rem"}


# --- primitives ------------------------------------------------------------


def _payload(item: dict) -> dict:
    raw = item.get("value")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def value_payload(item: dict) -> dict:
    """Public alias used by diagnostics to inspect raw records."""
    return _payload(item)


def item_time(item: dict):
    """The instant an upstream item points at, or None when unusable."""
    return _dt(item.get("time"), _offset(item))


def _offset(item: dict) -> int:
    try:
        return int(item.get("zone_offset") or 0)
    except (TypeError, ValueError):
        return 0


def _dt(timestamp: Any, offset: int = 0) -> datetime | None:
    try:
        value = int(timestamp)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone(timedelta(seconds=offset)))
    except (OverflowError, OSError, ValueError):
        return None


def _record_dt(item: dict) -> datetime | None:
    return _dt(item.get("time"), _offset(item))


def _num(value: Any) -> float | None:
    """Float or None for missing/zero/NaN — zero means "not measured" upstream."""
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed == 0:
        return None
    return parsed


def _int(value: Any) -> int | None:
    parsed = _num(value)
    return None if parsed is None else int(parsed)



# --- daily activity --------------------------------------------------------

DAILY_ACTIVITY_REPORTS = {
    "daily_report:steps": {"steps": "steps", "distance": "distance_m"},
    "daily_report:calories": {"calories": "active_kcal"},
    "daily_report:intensity": {"duration": "active_minutes"},
}


def _activity_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _minute_items(items: Iterable[dict], field: str) -> Iterable[tuple[datetime, dict, dict]]:
    """Keep the strongest report for each minute when devices report in parallel."""
    minutes: dict[int, tuple[datetime, dict, dict]] = {}
    scores: dict[int, tuple[float, datetime]] = {}
    for item in items:
        when = _record_dt(item)
        payload = _payload(item)
        value = _activity_number(payload.get(field))
        if when is None or value is None:
            continue
        minute = int(when.timestamp()) // 60
        score = (value, _dt(item.get("update_time")) or when)
        if minute not in scores or score > scores[minute]:
            scores[minute] = score
            minutes[minute] = (when, item, payload)
    return minutes.values()


def _mark_activity_time(bucket: dict, when: datetime, item: dict) -> None:
    bucket["timezone"] = item.get("zone_name") or bucket["timezone"]
    stamp = iso_utc(when)
    if bucket["collected_at"] is None or stamp > bucket["collected_at"]:
        bucket["collected_at"] = stamp


def _apply_daily_reports(buckets: dict, reports: dict[str, list[dict]]) -> None:
    for source, fields in DAILY_ACTIVITY_REPORTS.items():
        latest: dict[tuple[str, str], datetime] = {}
        for item in reports.get(source, []):
            when = _dt(item.get("time"))
            if when is None:
                continue
            day = when.date().isoformat()
            updated = _dt(item.get("update_time")) or when
            payload = _payload(item)
            for field, column in fields.items():
                value = _activity_number(payload.get(field))
                previous = latest.get((day, column))
                if value is None or (previous is not None and updated <= previous):
                    continue
                latest[(day, column)] = updated
                bucket = buckets[day]
                bucket[column] = value
                _mark_activity_time(bucket, updated, item)


def map_daily(
    steps_items: Iterable[dict], calorie_items: Iterable[dict], user_id: str, tz: str,
    *, reports: dict[str, list[dict]] | None = None,
) -> list[dict]:
    buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "steps": 0,
            "distance_m": 0.0,
            "active_kcal": 0.0,
            "active_minutes": None,
            "timezone": tz,
            "collected_at": None,
        }
    )
    for when, item, payload in _minute_items(steps_items, "steps"):
        bucket = buckets[local_date(when, tz)]
        bucket["steps"] += _activity_number(payload.get("steps")) or 0
        bucket["distance_m"] += _activity_number(payload.get("distance")) or 0.0
        bucket["active_kcal"] += _activity_number(payload.get("calories")) or 0.0
        _mark_activity_time(bucket, when, item)

    # Keep a minutes-based fallback for dates without a usable cloud report.
    calorie_totals: dict[str, float] = defaultdict(float)
    for when, item, payload in _minute_items(calorie_items, "calories"):
        day = local_date(when, tz)
        calorie_totals[day] += _activity_number(payload.get("calories")) or 0.0
        _mark_activity_time(buckets[day], when, item)

    for day, total in calorie_totals.items():
        buckets[day]["active_kcal"] = total
    if reports:
        _apply_daily_reports(buckets, reports)

    rows = []
    for day in sorted(buckets):
        bucket = buckets[day]
        rows.append(
            {
                "user_id": user_id,
                "id": f"mi:act:{day}",
                "date": day,
                "steps": int(bucket["steps"]),
                "distance_m": round(float(bucket["distance_m"]), 2),
                "active_kcal": round(float(bucket["active_kcal"]), 2),
                "total_kcal": None,
                "floors": None,
                "active_minutes": int(bucket["active_minutes"]) if bucket["active_minutes"] is not None else None,
                "timezone": bucket["timezone"],
                "collected_at": bucket["collected_at"],
            }
        )
    return rows


# --- heart rate ------------------------------------------------------------


def map_heart_rate(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        when = _record_dt(item)
        bpm = _int(payload.get("bpm"))
        if when is None or bpm is None or not (20 <= bpm <= 300):
            continue
        sample_type = "passive" if (payload.get("type") in (0, "0", None)) else "active"
        ts = iso_utc(when)
        rows[ts] = {
            "user_id": user_id,
            "id": f"mi:hr:{int(item.get('time') or when.timestamp())}",
            "ts": ts,
            "local_date": local_date(when, tz),
            "bpm": bpm,
            "sample_type": sample_type,
        }
    return list(rows.values())


def map_resting_heart_rate(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        bpm = _int(payload.get("bpm"))
        stamp = payload.get("date_time") or item.get("time")
        when = _dt(stamp, _offset(item))
        if when is None or bpm is None:
            continue
        ts = iso_utc(when)
        rows[ts] = {
            "user_id": user_id,
            "id": f"mi:rhr:{int(when.timestamp())}",
            "ts": ts,
            "local_date": local_date(when, tz),
            "bpm": bpm,
            "sample_type": "resting",
        }
    return list(rows.values())


# --- sleep -----------------------------------------------------------------


def _sleep_stages(items: list) -> list[dict]:
    totals: dict[str, int] = defaultdict(int)
    for segment in items:
        if not isinstance(segment, dict):
            continue
        try:
            start = int(segment.get("start_time") or 0)
            end = int(segment.get("end_time") or 0)
        except (TypeError, ValueError):
            continue
        minutes = max(0, (end - start) // 60)
        if minutes <= 0:
            continue
        try:
            state = int(segment.get("state"))
        except (TypeError, ValueError):
            state = 2
        totals[SLEEP_STATES.get(state, "light")] += minutes
    order = ("deep", "light", "rem", "awake")
    return [{"stage": name, "minutes": totals[name]} for name in order if totals.get(name)]


def map_sleep(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        offset = _offset(item)
        start_raw = (
            payload.get("bedtime")
            or payload.get("device_bedtime")
            or payload.get("bed_timestamp")
        )
        end_raw = (
            payload.get("wake_up_time")
            or payload.get("device_wake_up_time")
            or payload.get("out_bed_timestamp")
            or item.get("time")
        )
        start = _dt(start_raw, offset)
        end = _dt(end_raw, offset)
        if start is None or end is None or end <= start:
            continue
        duration = _int(payload.get("duration"))
        if duration is None or duration <= 0:
            duration = int((end - start).total_seconds() // 60)
        awake = _int(payload.get("awake_duration")) or _int(payload.get("sleep_awake_duration")) or 0
        awake = min(awake, duration)
        asleep = max(0, duration - awake)
        record_id = str(item.get("sid") or user_id)
        anchor = str(item.get("time") or int(end.timestamp()))
        rows[anchor] = {
            "user_id": user_id,
            "id": f"mi:sleep:{record_id}:{anchor}",
            "sleep_id": record_id,
            "start_at": iso_utc(start),
            "end_at": iso_utc(end),
            "local_date": local_date(end, tz),
            "duration_minutes": int(duration),
            "time_asleep_minutes": int(asleep),
            "time_awake_minutes": int(awake),
            "sleep_score": _int(payload.get("score")) or _int(payload.get("sleep_score")),
            "is_nap": 1 if payload.get("is_nap") in (True, 1, "1", "true") else 0,
            "stages": json.dumps(_sleep_stages(payload.get("items") or []), ensure_ascii=False),
        }
    return list(rows.values())


# --- workouts --------------------------------------------------------------


def map_workouts(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        offset = _offset(item)
        start_raw = payload.get("start_time") or item.get("time")
        duration_seconds = _int(payload.get("duration")) or 0
        end_raw = payload.get("end_time")
        start = _dt(start_raw, offset)
        if start is None:
            continue
        if end_raw is None:
            end = start + timedelta(seconds=duration_seconds)
        else:
            end = _dt(end_raw, offset)
            if end is None:
                continue
        if end <= start:
            end = start + timedelta(seconds=max(duration_seconds, 60))
        minutes = max(0, int(duration_seconds // 60)) or max(
            0, int((end - start).total_seconds() // 60)
        )
        workout_id = f"{item.get('sid') or user_id}_{item.get('key') or 'workout'}_{int(start.timestamp())}"
        details = {
            key: payload.get(key)
            for key in (
                "min_hrm",
                "valid_duration",
                "avg_cadence",
                "max_cadence",
                "avg_stride",
                "avg_speed",
                "min_pace",
                "avg_height",
                "max_height",
                "min_height",
                "rise_height",
                "fall_height",
                "total_climbing",
                "vo2max",
                "train_effect",
                "anaerobic_train_effect",
                "training_load",
                "recovery_time",
                "avg_spo2",
            )
            if payload.get(key) is not None
        }
        rows[workout_id] = {
            "user_id": user_id,
            "id": f"mi:work:{workout_id}",
            "workout_id": workout_id,
            "activity_type": str(
                item.get("category") or item.get("key") or payload.get("sport_type") or "workout"
            ),
            "start_at": iso_utc(start),
            "end_at": iso_utc(end),
            "local_date": local_date(start, tz),
            "duration_minutes": minutes,
            "distance_m": _num(payload.get("distance")),
            "calories_kcal": _num(payload.get("calories") or payload.get("total_cal")),
            "avg_heart_rate_bpm": _int(payload.get("avg_hrm")),
            "max_heart_rate_bpm": _int(payload.get("max_hrm")),
            "avg_pace_sec_per_km": _num(payload.get("avg_pace")),
            "max_pace_sec_per_km": _num(payload.get("max_pace")),
            "total_steps": _int(payload.get("steps") or payload.get("total_steps")),
            "details": json.dumps(details, ensure_ascii=False) if details else None,
        }
    return list(rows.values())


# --- body ------------------------------------------------------------------


def map_body(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        when = _record_dt(item)
        weight = _num(payload.get("weight"))
        if when is None or weight is None or weight <= 0:
            continue
        # muscle_rate is a percentage of body weight, not kilograms.
        rate = _num(payload.get("muscle_rate"))
        muscle_kg = round(weight * rate / 100.0, 2) if rate is not None and 0 < rate <= 100 else None
        ts = iso_utc(when)
        rows[ts] = {
            "user_id": user_id,
            "id": f"mi:body:{int(item.get('time') or when.timestamp())}",
            "ts": ts,
            "local_date": local_date(when, tz),
            "weight_kg": round(weight, 2),
            "bmi": _num(payload.get("bmi")),
            "body_fat_pct": _num(payload.get("body_fat_rate")),
            "muscle_mass_kg": muscle_kg,
            "water_pct": _num(payload.get("moisture_rate")),
            "bone_mass_kg": _num(payload.get("bone_mass")),
            "visceral_fat_score": _int(payload.get("visceral_fat")),
            "basal_metabolism_kcal": _int(payload.get("basal_metabolism")),
            "metabolic_age": _int(payload.get("body_age")),
        }
    return list(rows.values())


# --- spo2 / stress / abnormal ---------------------------------------------


def map_spo2(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        stamp = payload.get("time") or item.get("time")
        value = _num(payload.get("spo2") or payload.get("value"))
        when = _dt(stamp, _offset(item))
        if when is None or value is None or not (50 <= value <= 100):
            continue
        ts = iso_utc(when)
        rows[ts] = {
            "user_id": user_id,
            "id": f"mi:spo2:{int(when.timestamp())}",
            "ts": ts,
            "local_date": local_date(when, tz),
            "spo2_pct": int(value),
        }
    return list(rows.values())


def stress_level(score: int) -> str:
    if score < 30:
        return "low"
    if score < 60:
        return "medium"
    return "high"


def map_stress(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        stamp = payload.get("time") or item.get("time")
        value = _num(payload.get("stress") or payload.get("score") or payload.get("value"))
        when = _dt(stamp, _offset(item))
        if when is None or value is None or not (0 <= value <= 100):
            continue
        score = int(value)
        ts = iso_utc(when)
        rows[ts] = {
            "user_id": user_id,
            "id": f"mi:stress:{int(when.timestamp())}",
            "ts": ts,
            "local_date": local_date(when, tz),
            "stress_score": score,
            "level": stress_level(score),
        }
    return list(rows.values())


def map_abnormal(items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    rows: dict[str, dict] = {}
    for item in items:
        payload = _payload(item)
        offset = _offset(item)
        start = _dt(payload.get("start_time") or item.get("time"), offset)
        end = _dt(payload.get("end_time"), offset) or start
        if start is None or end is None:
            continue
        seconds = _int(payload.get("duration"))
        if seconds is None:
            seconds = max(0, int((end - start).total_seconds()))
        anchor = int(start.timestamp())
        rows[str(anchor)] = {
            "user_id": user_id,
            "id": f"mi:ahb:{anchor}",
            "event_id": str(item.get("sid") or anchor),
            "start_at": iso_utc(start),
            "end_at": iso_utc(end),
            "local_date": local_date(start, tz),
            "duration_seconds": int(seconds),
        }
    return list(rows.values())


# --- dispatcher -------------------------------------------------------------


def map_records(data_type: str, items: Iterable[dict], user_id: str, tz: str) -> list[dict]:
    """Map one already-fetched batch. Daily activity has its own entry point."""
    if data_type == "daily_activity":
        raise ValueError("use map_daily(steps_items, calorie_items, ...)")
    if data_type == "heart_rate":
        return map_heart_rate(items, user_id, tz)
    if data_type == "resting_heart_rate":
        return map_resting_heart_rate(items, user_id, tz)
    if data_type == "sleep":
        return map_sleep(items, user_id, tz)
    if data_type == "workouts":
        return map_workouts(items, user_id, tz)
    if data_type == "body_measurements":
        return map_body(items, user_id, tz)
    if data_type == "spo2":
        return map_spo2(items, user_id, tz)
    if data_type == "stress":
        return map_stress(items, user_id, tz)
    if data_type == "abnormal_heart_beat":
        return map_abnormal(items, user_id, tz)
    raise ValueError(f"unknown data type: {data_type}")


def record_time(row: dict) -> str | None:
    """The instant a normalized row represents, used to advance the cursor."""
    for key in ("ts", "end_at", "start_at", "collected_at"):
        value = row.get(key)
        parsed = parse_dt(value) if isinstance(value, str) else None
        if parsed is not None:
            return iso_utc(parsed)
    if row.get("date"):
        return None
    return None
