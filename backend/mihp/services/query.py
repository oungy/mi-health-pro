"""The single read path shared by REST and MCP.

Every method returns the same envelope:

    {"status": "ok", "data": ..., "meta": {...}}

``meta`` always carries ``data_as_of`` (the newest record actually returned),
``last_synced_at`` (the newest successful sync for the involved types) and
``stale``. The UI and the MCP tools therefore cannot disagree about freshness.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Literal

from ..config import Settings
from ..db import Database, parse_json_column
from ..mcp_context import check_binding
from ..timeutil import (
    date_range,
    month_bounds,
    parse_dt,
    shift_days,
    today,
    utcnow,
)
from ..xiaomi.auth import AuthManager
from .scheduler import auto_sync_enabled, configured_interval

# Metric -> how it is aggregated from the normalized tables.
METRICS: dict[str, tuple[str, str]] = {
    "steps": ("daily_activity", "sum"),
    "distance_km": ("daily_activity", "sum_km"),
    "active_kcal": ("daily_activity", "sum"),
    "sleep_minutes": ("sleep", "sum"),
    "workout_minutes": ("workouts", "sum"),
    "workout_kcal": ("workouts", "sum"),
    "resting_hr": ("heart_rate", "min_resting"),
    "avg_hr": ("heart_rate", "avg"),
    "spo2": ("spo2", "avg"),
    "stress": ("stress", "avg"),
    "weight_kg": ("body_measurements", "latest"),
    "bmi": ("body_measurements", "latest"),
    "body_fat_pct": ("body_measurements", "latest"),
}

METRIC_TYPES = {
    "steps": ["daily_activity"],
    "distance_km": ["daily_activity"],
    "active_kcal": ["daily_activity"],
    "sleep_minutes": ["sleep"],
    "workout_minutes": ["workouts"],
    "workout_kcal": ["workouts"],
    "resting_hr": ["heart_rate"],
    "avg_hr": ["heart_rate"],
    "spo2": ["spo2"],
    "stress": ["stress"],
    "weight_kg": ["body_measurements"],
    "bmi": ["body_measurements"],
    "body_fat_pct": ["body_measurements"],
}

DEFAULT_GOALS = {"steps": 8000, "active_kcal": 500, "active_minutes": 30, "sleep_minutes": 480}


class QueryService:
    def __init__(self, db: Database, settings: Settings, auth: AuthManager):
        self.db = db
        self.settings = settings
        self.auth = auth

    # --- envelope helpers ---------------------------------------------------

    def credentials(self) -> dict | None:
        creds = self.auth.stored_credentials()
        check_binding(creds)
        return creds

    def _user_id(self) -> str | None:
        creds = self.credentials()
        return creds["user_id"] if creds else None

    def _sync_rows(self, user_id: str | None) -> dict[str, dict]:
        if not user_id:
            return {}
        return {row["data_type"]: row for row in self.db.list_sync_states(user_id)}

    def _meta(self, user_id: str | None, data_types: list[str], data_as_of: str | None) -> dict:
        states = self._sync_rows(user_id)
        stamps = [
            states[t]["last_success_at"]
            for t in data_types
            if t in states and states[t].get("last_success_at")
        ]
        last_synced = max(stamps) if stamps else None
        stale = True
        if last_synced:
            parsed = parse_dt(last_synced)
            if parsed is not None:
                age = utcnow() - parsed
                stale = age > timedelta(minutes=self.settings.stale_minutes)
        return {
            "source": "mi_fitness_cloud",
            "timezone": self.settings.timezone,
            "data_as_of": data_as_of,
            "last_synced_at": last_synced,
            "stale": stale,
        }

    def _ok(self, data: Any, user_id: str | None, data_types: list[str], data_as_of: str | None) -> dict:
        return {"status": "ok", "data": data, "meta": self._meta(user_id, data_types, data_as_of)}

    def _range(self, start: str | None, end: str | None, default_days: int = 7) -> tuple[str, str]:
        tz = self.settings.timezone
        end_day = end or today(tz)
        start_day = start or shift_days(end_day, -(default_days - 1))
        if start_day > end_day:
            start_day, end_day = end_day, start_day
        return start_day, end_day

    # --- account / status ----------------------------------------------------

    def account(self) -> dict:
        status = self.auth.status()
        return {"status": "ok", "data": status, "meta": {"source": "local_config"}}

    def status(self, *, include_counts: bool = True) -> dict:
        creds = self.credentials()
        user_id = creds["user_id"] if creds else None
        if user_id is None:
            sync_state: list[dict] = []
            coverage: list[dict] = []
            jobs: list[dict] = []
            counts: dict[str, int] = {}
        else:
            sync_state = self.db.list_sync_states(user_id)
            coverage = self.db.coverage(user_id) if include_counts else []
            jobs = self.db.list_jobs(limit=20, user_id=user_id)
            counts = self.db.job_counts(user_id)
        account = self.auth.status_for(creds)

        cover_by_type = {row["data_type"]: row for row in coverage}
        last_stamps = [row["last_success_at"] for row in sync_state if row.get("last_success_at")]
        last_sync = max(last_stamps) if last_stamps else None
        stale = True
        if last_sync:
            parsed = parse_dt(last_sync)
            stale = parsed is None or (utcnow() - parsed) > timedelta(minutes=self.settings.stale_minutes)

        data = {
            "account": account,
            "types": [
                {
                    "data_type": row["data_type"],
                    "cursor_at": row.get("cursor_at"),
                    "last_success_at": row.get("last_success_at"),
                    "last_attempt_at": row.get("last_attempt_at"),
                    "last_error": row.get("last_error"),
                    "consecutive_failures": row.get("consecutive_failures", 0),
                    "rows": cover_by_type.get(row["data_type"], {}).get("rows", 0)
                    if include_counts else None,
                }
                for row in sync_state
            ],
            "last_synced_at": last_sync,
            "stale": stale,
            "interval_minutes": configured_interval(self.settings, self.db),
            "auto_sync_enabled": auto_sync_enabled(self.db),
            "backfill_days": self.settings.backfill_days,
            "queue": {
                "running": counts.get("running", 0),
                "pending": counts.get("pending", 0),
                "failed": counts.get("error", 0) + counts.get("blocked", 0),
            },
            "jobs": jobs,
        }
        return {
            "status": "ok",
            "data": data,
            "meta": {
                "source": "local_db",
                "timezone": self.settings.timezone,
                "last_synced_at": last_sync,
                "stale": stale,
            },
        }

    def coverage(self) -> dict:
        user_id = self._user_id()
        rows = self.db.coverage(user_id) if user_id else []
        return self._ok({"types": rows}, user_id, [], None)

    # --- daily -------------------------------------------------------------

    def daily(self, start: str | None = None, end: str | None = None) -> dict:
        user_id = self._user_id()
        start, end = self._range(start, end, 7)
        if user_id is None:
            return self._ok({"days": [], "start": start, "end": end}, None, [], None)
        rows = self.db.query(
            "SELECT * FROM daily_activity WHERE user_id = ? AND date BETWEEN ? AND ? ORDER BY date",
            (user_id, start, end),
        )
        for row in rows:
            row.pop("user_id", None)
        as_of = max((row.get("collected_at") or "" for row in rows), default="") or None
        return self._ok(
            {"days": rows, "start": start, "end": end}, user_id, ["daily_activity"], as_of
        )

    def overview(self, day: str | None = None) -> dict:
        user_id = self._user_id()
        day = day or today(self.settings.timezone)
        if user_id is None:
            return self._ok(self._empty_overview(day), None, [], None)

        activity = self.db.query_one(
            "SELECT * FROM daily_activity WHERE user_id = ? AND date = ?", (user_id, day)
        )
        steps = int(activity["steps"]) if activity else 0
        kcal = float(activity["active_kcal"]) if activity else 0.0
        active_minutes = int(activity["active_minutes"] or 0) if activity else 0

        heart = self.db.query(
            "SELECT ts, bpm, sample_type FROM heart_rate_samples "
            "WHERE user_id = ? AND local_date = ? ORDER BY ts",
            (user_id, day),
        )
        resting = [row["bpm"] for row in heart if row["sample_type"] == "resting"]
        latest_hr = heart[-1] if heart else None

        sleeps = self._nights(self._sleep_rows(user_id, day, day, include_naps=False))
        sleep = sleeps[-1] if sleeps else None

        spo2_rows = self.db.query(
            "SELECT ts, spo2_pct FROM spo2_samples WHERE user_id = ? AND local_date = ? ORDER BY ts",
            (user_id, day),
        )
        stress_rows = self.db.query(
            "SELECT ts, stress_score, level FROM stress_samples "
            "WHERE user_id = ? AND local_date = ? ORDER BY ts",
            (user_id, day),
        )
        workouts = self.db.query(
            "SELECT * FROM workouts WHERE user_id = ? AND local_date = ? ORDER BY start_at",
            (user_id, day),
        )
        body = self.db.query_one(
            "SELECT * FROM body_measurements WHERE user_id = ? AND local_date <= ? "
            "ORDER BY ts DESC LIMIT 1",
            (user_id, day),
        )

        for row in workouts:
            row.pop("user_id", None)
            row.pop("details", None)
        if body:
            body.pop("user_id", None)

        data = {
            "date": day,
            "activity": {
                "available": activity is not None,
                "steps": steps,
                "distance_m": float(activity["distance_m"]) if activity else 0.0,
                "active_kcal": kcal,
                "active_minutes": active_minutes,
                "active_minutes_available": activity is not None and activity["active_minutes"] is not None,
                "goals": dict(DEFAULT_GOALS),
                "rings": {
                    "steps": min(1.0, steps / DEFAULT_GOALS["steps"]),
                    "active_kcal": min(1.0, kcal / DEFAULT_GOALS["active_kcal"]),
                    "active_minutes": min(1.0, active_minutes / DEFAULT_GOALS["active_minutes"]),
                },
            },
            "heart": {
                "latest_bpm": latest_hr["bpm"] if latest_hr else None,
                "latest_at": latest_hr["ts"] if latest_hr else None,
                "resting_bpm": min(resting) if resting else None,
                "min_bpm": min((row["bpm"] for row in heart), default=None),
                "max_bpm": max((row["bpm"] for row in heart), default=None),
                "samples": len(heart),
            },
            "sleep": self._sleep_payload(sleep) if sleep else None,
            "spo2": {
                "latest": spo2_rows[-1]["spo2_pct"] if spo2_rows else None,
                "min": min((row["spo2_pct"] for row in spo2_rows), default=None),
                "avg": round(sum(row["spo2_pct"] for row in spo2_rows) / len(spo2_rows), 1)
                if spo2_rows
                else None,
                "samples": len(spo2_rows),
            },
            "stress": {
                "latest": stress_rows[-1]["stress_score"] if stress_rows else None,
                "avg": round(sum(row["stress_score"] for row in stress_rows) / len(stress_rows), 1)
                if stress_rows
                else None,
                "level": stress_rows[-1]["level"] if stress_rows else None,
                "samples": len(stress_rows),
            },
            "body": body,
            "workouts": workouts,
        }
        candidates = [
            latest_hr["ts"] if latest_hr else None,
            sleep.get("end_at") if sleep else None,
            spo2_rows[-1]["ts"] if spo2_rows else None,
            stress_rows[-1]["ts"] if stress_rows else None,
            body["ts"] if body else None,
            activity["collected_at"] if activity else None,
            workouts[-1]["start_at"] if workouts else None,
        ]
        as_of = max([value for value in candidates if value], default=None)
        return self._ok(
            data,
            user_id,
            ["daily_activity", "heart_rate", "sleep", "spo2", "stress", "workouts", "body_measurements"],
            as_of,
        )

    def _empty_overview(self, day: str) -> dict:
        return {
            "date": day,
            "activity": {
                "available": False,
                "steps": 0,
                "distance_m": 0.0,
                "active_kcal": 0.0,
                "active_minutes": 0,
                "active_minutes_available": False,
                "goals": dict(DEFAULT_GOALS),
                "rings": {"steps": 0.0, "active_kcal": 0.0, "active_minutes": 0.0},
            },
            "heart": {
                "latest_bpm": None,
                "latest_at": None,
                "resting_bpm": None,
                "min_bpm": None,
                "max_bpm": None,
                "samples": 0,
            },
            "sleep": None,
            "spo2": {"latest": None, "min": None, "avg": None, "samples": 0},
            "stress": {"latest": None, "avg": None, "level": None, "samples": 0},
            "body": None,
            "workouts": [],
        }

    # --- heart rate ---------------------------------------------------------

    def heart_rate(
        self,
        start: str | None = None,
        end: str | None = None,
        sample_type: str | None = None,
        limit: int | None = None,
        sampling: str = "latest",
    ) -> dict:
        user_id = self._user_id()
        start, end = self._range(start, end, 1)
        if user_id is None:
            return self._ok({"samples": [], "summary": {}}, None, [], None)
        sql = (
            "SELECT ts, local_date, bpm, sample_type FROM heart_rate_samples "
            "WHERE user_id = ? AND local_date BETWEEN ? AND ?"
        )
        params: list[Any] = [user_id, start, end]
        if sample_type:
            sql += " AND sample_type = ?"
            params.append(sample_type)
        sql += " ORDER BY ts, id"
        rows = self.db.query(sql, params)

        by_type: dict[str, list[int]] = {}
        for row in rows:
            by_type.setdefault(row["sample_type"], []).append(row["bpm"])
        summary = {
            "count": len(rows),
            "min": min((row["bpm"] for row in rows), default=None),
            "max": max((row["bpm"] for row in rows), default=None),
            "avg": round(sum(row["bpm"] for row in rows) / len(rows), 1) if rows else None,
            "resting": min(by_type["resting"]) if by_type.get("resting") else None,
            "by_type": {
                key: {"count": len(values), "avg": round(sum(values) / len(values), 1)}
                for key, values in by_type.items()
            },
            "truncated": bool(limit and 0 < limit < len(rows)),
        }
        as_of = rows[-1]["ts"] if rows else None
        if limit is not None and 0 < limit < len(rows):
            if sampling == "range" and limit > 1:
                # Spread chart points across the selected range, including both endpoints.
                rows = [rows[index * (len(rows) - 1) // (limit - 1)] for index in range(limit)]
            else:
                rows = rows[-limit:]
        return self._ok(
            {"samples": rows, "summary": summary, "start": start, "end": end},
            user_id,
            ["heart_rate"],
            as_of,
        )

    # --- sleep ---------------------------------------------------------------

    def _sleep_rows(self, user_id: str, start: str, end: str, include_naps: bool) -> list[dict]:
        sql = (
            "SELECT * FROM effective_sleep_sessions WHERE user_id = ? AND local_date BETWEEN ? AND ? "
        )
        if not include_naps:
            sql += " AND is_nap = 0 "
        sql += " ORDER BY end_at, id"
        rows = self.db.query(sql, (user_id, start, end))
        for row in rows:
            row.pop("user_id", None)
            row.pop("duplicate_of", None)
            row.pop("signal_count", None)
            row["stages"] = parse_json_column(row.get("stages")) or []
            row["is_nap"] = bool(row["is_nap"])
        return rows

    def _nights(self, sessions: list[dict]) -> list[dict]:
        """One summary per wake date. Keep separate sleep periods in the session list."""
        by_day = defaultdict(list)
        for row in sessions:
            if not row["is_nap"]:
                by_day[row["local_date"]].append(row)
        nights = []
        for day, parts in sorted(by_day.items()):
            primary = max(parts, key=lambda row: row["time_asleep_minutes"])
            nights.append({
                "local_date": day,
                "session_count": len(parts),
                "start_at": min(row["start_at"] for row in parts),
                "end_at": max(row["end_at"] for row in parts),
                "duration_minutes": sum(row["duration_minutes"] for row in parts),
                "time_asleep_minutes": sum(row["time_asleep_minutes"] for row in parts),
                "time_awake_minutes": sum(row["time_awake_minutes"] for row in parts),
                "sleep_score": primary["sleep_score"],
                "stages": [
                    {"stage": name, "minutes": minutes}
                    for name, minutes in self._stage_totals(parts).items()
                ],
            })
        return nights

    def _sleep_payload(self, row: dict | None) -> dict | None:
        if row is None:
            return None
        stages = row.get("stages") or []
        total = row["duration_minutes"] or 0
        asleep = row["time_asleep_minutes"] or 0
        return {
            "start_at": row["start_at"],
            "end_at": row["end_at"],
            "duration_minutes": total,
            "asleep_minutes": asleep,
            "awake_minutes": row["time_awake_minutes"],
            "efficiency": round(asleep / total, 3) if total else None,
            "score": row.get("sleep_score"),
            "session_count": row["session_count"],
            "is_nap": row.get("is_nap", False),
            "stages": stages,
        }

    def sleep(self, start: str | None = None, end: str | None = None, include_naps: bool = True) -> dict:
        user_id = self._user_id()
        start, end = self._range(start, end, 7)
        if user_id is None:
            return self._ok({"sessions": [], "nightly": [], "summary": {}}, None, [], None)
        rows = self._sleep_rows(user_id, start, end, include_naps)
        nights = self._nights(rows)
        durations = [row["time_asleep_minutes"] for row in nights]
        asymmetry: float | None = None
        if len(nights) >= 3:
            bedtimes = [parse_dt(row["start_at"]) for row in nights]
            minutes = [dt.hour * 60 + dt.minute for dt in bedtimes if dt]
            if len(minutes) >= 3:
                average = sum(minutes) / len(minutes)
                variance = sum((value - average) ** 2 for value in minutes) / len(minutes)
                asymmetry = round(variance**0.5, 1)
        summary = {
            "nights": len(nights),
            "avg_asleep_minutes": round(sum(durations) / len(durations)) if durations else None,
            "avg_efficiency": round(
                sum(
                    (row["time_asleep_minutes"] / row["duration_minutes"])
                    for row in nights
                    if row["duration_minutes"]
                )
                / len(nights),
                3,
            )
            if nights
            else None,
            "avg_score": round(
                sum(row["sleep_score"] for row in nights if row["sleep_score"]) /
                max(1, len([row for row in nights if row["sleep_score"]]))
            )
            if any(row["sleep_score"] for row in nights)
            else None,
            "bedtime_stddev_minutes": asymmetry,
            "stage_totals": self._stage_totals(nights),
        }
        as_of = rows[-1]["end_at"] if rows else None
        return self._ok(
            {"sessions": rows, "nightly": nights, "summary": summary, "start": start, "end": end},
            user_id,
            ["sleep"],
            as_of,
        )

    @staticmethod
    def _stage_totals(nights: list[dict]) -> dict[str, int]:
        totals: dict[str, int] = {}
        for row in nights:
            for stage in row.get("stages") or []:
                name = stage.get("stage")
                totals[name] = totals.get(name, 0) + int(stage.get("minutes") or 0)
        return totals

    # --- spo2 / stress -------------------------------------------------------

    def spo2(self, start: str | None = None, end: str | None = None, limit: int | None = None) -> dict:
        return self._vital_samples("spo2", start, end, limit)

    def stress(self, start: str | None = None, end: str | None = None, limit: int | None = None) -> dict:
        return self._vital_samples("stress", start, end, limit)

    def _vital_samples(
        self, metric: Literal["spo2", "stress"], start: str | None, end: str | None, limit: int | None,
    ) -> dict:
        """Summarize the whole range, even when only the latest samples are requested."""
        user_id = self._user_id()
        start, end = self._range(start, end, 7)
        if user_id is None:
            return self._ok({"samples": [], "summary": {}}, None, [], None)

        if metric == "spo2":
            table, value, fields = "spo2_samples", "spo2_pct", "spo2_pct"
            extra = ", SUM(spo2_pct < 95) AS low_count"
        else:
            table, value, fields = "stress_samples", "stress_score", "stress_score, level"
            extra = ""
        source = f"FROM {table} WHERE user_id = ? AND local_date BETWEEN ? AND ?"
        params = (user_id, start, end)
        # A worker may commit new samples between these reads.
        with self.db.read_snapshot():
            daily = self.db.query(
                f"SELECT local_date, COUNT(*) AS n, SUM({value}) AS total, "
                f"MIN({value}) AS minimum, MAX({value}) AS maximum{extra} "
                f"{source} GROUP BY local_date ORDER BY local_date",
                params,
            )
            if metric == "spo2":
                breakdown = {"low_count": sum(day["low_count"] for day in daily)}
            else:
                levels = self.db.query(f"SELECT level, COUNT(*) AS n {source} GROUP BY level", params)
                breakdown = {"levels": {row["level"]: row["n"] for row in levels}}
            sql = f"SELECT ts, local_date, {fields} {source}"
            if limit is not None and limit > 0:
                rows = self.db.query(sql + " ORDER BY ts DESC, rowid DESC LIMIT ?", (*params, limit))
                rows.reverse()
            else:
                rows = self.db.query(sql + " ORDER BY ts, rowid", params)

        count = sum(day["n"] for day in daily)
        summary = {
            "count": count,
            "min": min((day["minimum"] for day in daily), default=None),
            "max": max((day["maximum"] for day in daily), default=None),
            "avg": round(sum(day["total"] for day in daily) / count, 1) if count else None,
            **breakdown,
            "daily_avg": {
                day["local_date"]: round(day["total"] / day["n"], 1) for day in daily
            },
        }
        return self._ok(
            {"samples": rows, "summary": summary, "start": start, "end": end},
            user_id,
            [metric],
            rows[-1]["ts"] if rows else None,
        )

    # --- workouts ------------------------------------------------------------

    def workouts(self, start: str | None = None, end: str | None = None) -> dict:
        user_id = self._user_id()
        start, end = self._range(start, end, 30)
        if user_id is None:
            return self._ok({"workouts": [], "summary": {}}, None, [], None)
        rows = self.db.query(
            "SELECT * FROM workouts WHERE user_id = ? AND local_date BETWEEN ? AND ? "
            "ORDER BY start_at DESC",
            (user_id, start, end),
        )
        for row in rows:
            row.pop("user_id", None)
            row["details"] = parse_json_column(row.get("details"))
        total_minutes = sum(row["duration_minutes"] for row in rows)
        total_km = sum((row["distance_m"] or 0) for row in rows) / 1000.0
        summary = {
            "count": len(rows),
            "total_minutes": total_minutes,
            "total_km": round(total_km, 2),
            "total_kcal": round(sum((row["calories_kcal"] or 0) for row in rows), 1),
            "by_type": self._workout_types(rows),
        }
        return self._ok(
            {"workouts": rows, "summary": summary, "start": start, "end": end},
            user_id,
            ["workouts"],
            rows[0]["start_at"] if rows else None,
        )

    @staticmethod
    def _workout_types(rows: list[dict]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for row in rows:
            key = row["activity_type"]
            entry = out.setdefault(key, {"count": 0, "minutes": 0, "km": 0.0})
            entry["count"] += 1
            entry["minutes"] += row["duration_minutes"]
            entry["km"] += round((row["distance_m"] or 0) / 1000.0, 2)
        return out

    def workout(self, workout_id: str) -> dict | None:
        user_id = self._user_id()
        if user_id is None:
            return None
        row = self.db.query_one(
            "SELECT * FROM workouts WHERE user_id = ? AND (id = ? OR workout_id = ?)",
            (user_id, workout_id, workout_id),
        )
        if row is None:
            return None
        row.pop("user_id", None)
        row["details"] = parse_json_column(row.get("details"))
        return self._ok({"workout": row}, user_id, ["workouts"], row["start_at"])

    # --- body ----------------------------------------------------------------

    def body(self, start: str | None = None, end: str | None = None) -> dict:
        user_id = self._user_id()
        start, end = self._range(start, end, 90)
        if user_id is None:
            return self._ok({"measurements": [], "latest": None}, None, [], None)
        rows = self.db.query(
            "SELECT * FROM body_measurements WHERE user_id = ? AND local_date BETWEEN ? AND ? "
            "ORDER BY ts",
            (user_id, start, end),
        )
        for row in rows:
            row.pop("user_id", None)
        latest = rows[-1] if rows else None
        return self._ok(
            {"measurements": rows, "latest": latest, "start": start, "end": end},
            user_id,
            ["body_measurements"],
            latest["ts"] if latest else None,
        )

    # --- calendar -------------------------------------------------------------

    def calendar(self, month: str | None = None) -> dict:
        user_id = self._user_id()
        if month:
            start, end = month_bounds(month)
        else:
            today_str = today(self.settings.timezone)
            start, end = month_bounds(today_str[:7])
        empty = {
            day: {
                "date": day,
                "steps": None,
                "sleep_minutes": None,
                "resting_hr": None,
                "spo2": None,
                "stress": None,
                "workouts": 0,
            }
            for day in date_range(start, end)
        }
        if user_id is None:
            return self._ok({"month": start[:7], "days": list(empty.values())}, None, [], None)

        for row in self.db.query(
            "SELECT date, steps FROM daily_activity WHERE user_id = ? AND date BETWEEN ? AND ?",
            (user_id, start, end),
        ):
            empty[row["date"]]["steps"] = row["steps"]
        for row in self.db.query(
            "SELECT local_date, SUM(time_asleep_minutes) AS m FROM effective_sleep_sessions "
            "WHERE user_id = ? AND is_nap = 0 AND local_date BETWEEN ? AND ? GROUP BY local_date",
            (user_id, start, end),
        ):
            empty[row["local_date"]]["sleep_minutes"] = row["m"]
        for row in self.db.query(
            "SELECT local_date, MIN(bpm) AS v FROM heart_rate_samples "
            "WHERE user_id = ? AND sample_type = 'resting' AND local_date BETWEEN ? AND ? "
            "GROUP BY local_date",
            (user_id, start, end),
        ):
            empty[row["local_date"]]["resting_hr"] = row["v"]
        for row in self.db.query(
            "SELECT local_date, AVG(spo2_pct) AS v FROM spo2_samples "
            "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
            (user_id, start, end),
        ):
            empty[row["local_date"]]["spo2"] = round(row["v"], 1)
        for row in self.db.query(
            "SELECT local_date, AVG(stress_score) AS v FROM stress_samples "
            "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
            (user_id, start, end),
        ):
            empty[row["local_date"]]["stress"] = round(row["v"], 1)
        for row in self.db.query(
            "SELECT local_date, COUNT(*) AS c FROM workouts "
            "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
            (user_id, start, end),
        ):
            empty[row["local_date"]]["workouts"] = row["c"]

        return self._ok(
            {"month": start[:7], "days": list(empty.values())},
            user_id,
            ["daily_activity", "heart_rate", "sleep", "spo2", "stress", "workouts"],
            None,
        )

    # --- trends ---------------------------------------------------------------

    def trends(
        self,
        metric: str,
        start: str | None = None,
        end: str | None = None,
        granularity: str = "day",
    ) -> dict:
        user_id = self._user_id()
        if metric not in METRICS:
            raise ValueError(f"unknown metric: {metric}")
        start, end = self._range(start, end, 30)
        if user_id is None:
            return self._ok({"metric": metric, "points": []}, None, [], None)

        table, how = METRICS[metric]
        daily: dict[str, float] = {}

        if table == "daily_activity":
            column = "steps" if metric == "steps" else ("distance_m" if metric == "distance_km" else "active_kcal")
            rows = self.db.query(
                f"SELECT date AS day, {column} AS v FROM daily_activity "
                "WHERE user_id = ? AND date BETWEEN ? AND ?",
                (user_id, start, end),
            )
            for row in rows:
                value = float(row["v"] or 0)
                daily[row["day"]] = value / 1000 if how == "sum_km" else value
        elif table == "sleep":
            rows = self.db.query(
                "SELECT local_date AS day, SUM(time_asleep_minutes) AS v FROM effective_sleep_sessions "
                "WHERE user_id = ? AND is_nap = 0 AND local_date BETWEEN ? AND ? GROUP BY local_date",
                (user_id, start, end),
            )
            for row in rows:
                daily[row["day"]] = float(row["v"] or 0)
        elif table == "workouts":
            column = "duration_minutes" if metric == "workout_minutes" else "calories_kcal"
            rows = self.db.query(
                f"SELECT local_date AS day, SUM({column}) AS v FROM workouts "
                "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
                (user_id, start, end),
            )
            for row in rows:
                daily[row["day"]] = float(row["v"] or 0)
        elif table == "heart_rate":
            if how == "min_resting":
                rows = self.db.query(
                    "SELECT local_date AS day, MIN(bpm) AS v FROM heart_rate_samples "
                    "WHERE user_id = ? AND sample_type = 'resting' AND local_date BETWEEN ? AND ? "
                    "GROUP BY local_date",
                    (user_id, start, end),
                )
            else:
                rows = self.db.query(
                    "SELECT local_date AS day, AVG(bpm) AS v FROM heart_rate_samples "
                    "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
                    (user_id, start, end),
                )
            for row in rows:
                daily[row["day"]] = round(float(row["v"] or 0), 1)
        elif table == "spo2":
            rows = self.db.query(
                "SELECT local_date AS day, AVG(spo2_pct) AS v FROM spo2_samples "
                "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
                (user_id, start, end),
            )
            for row in rows:
                daily[row["day"]] = round(float(row["v"] or 0), 1)
        elif table == "stress":
            rows = self.db.query(
                "SELECT local_date AS day, AVG(stress_score) AS v FROM stress_samples "
                "WHERE user_id = ? AND local_date BETWEEN ? AND ? GROUP BY local_date",
                (user_id, start, end),
            )
            for row in rows:
                daily[row["day"]] = round(float(row["v"] or 0), 1)
        elif table == "body_measurements":
            column = {"weight_kg": "weight_kg", "bmi": "bmi", "body_fat_pct": "body_fat_pct"}[metric]
            rows = self.db.query(
                "SELECT local_date AS day, " + column + " AS v, ts FROM body_measurements "
                "WHERE user_id = ? AND local_date BETWEEN ? AND ? AND " + column + " IS NOT NULL "
                "ORDER BY ts",
                (user_id, start, end),
            )
            for row in rows:  # last measurement of the day wins
                daily[row["day"]] = round(float(row["v"]), 2)

        cumulative = how in ("sum", "sum_km")
        precision = 5 if how == "sum_km" else 2
        points = self._bucket(daily, start, end, granularity, cumulative=cumulative, precision=precision)
        values = [point["value"] for point in points if point["value"] is not None]
        summary = {
            "count": len(values),
            "avg": round(sum(values) / len(values), precision) if values else None,
            "min": min(values) if values else None,
            "max": max(values) if values else None,
            "total": round(sum(values), precision) if values else None,
        }
        as_of = max(daily) if daily else None
        return self._ok(
            {
                "metric": metric,
                "granularity": granularity,
                "points": points,
                "summary": summary,
                "start": start,
                "end": end,
            },
            user_id,
            METRIC_TYPES[metric],
            as_of,
        )

    @staticmethod
    def _bucket(
        daily: dict[str, float], start: str, end: str, granularity: str,
        *, cumulative: bool, precision: int,
    ) -> list[dict]:
        days = date_range(start, end)
        if granularity == "day":
            return [
                {"bucket": day, "label": day, "value": daily.get(day)}
                for day in days
            ]
        grouped: dict[str, list[float]] = {}
        labels: dict[str, str] = {}
        for day in days:
            parsed = date.fromisoformat(day)
            if granularity == "week":
                iso_year, iso_week, _ = parsed.isocalendar()
                key = f"{iso_year}-W{iso_week:02d}"
                labels[key] = key
            elif granularity == "month":
                key = day[:7]
                labels[key] = key
            else:
                raise ValueError(f"unknown granularity: {granularity}")
            if day in daily:
                grouped.setdefault(key, []).append(daily[day])
        return [
            {
                "bucket": key,
                "label": labels[key],
                "value": round(sum(values) if cumulative else sum(values) / len(values), precision),
            }
            for key, values in sorted(grouped.items())
        ]

    # --- sync queue ------------------------------------------------------------

    def job(self, job_id: str) -> dict | None:
        user_id = self._user_id()
        return self.db.job_detail(job_id, user_id=user_id) if user_id is not None else None
