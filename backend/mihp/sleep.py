"""Select representative sleep records without discarding device observations."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from sqlite3 import Row

from .timeutil import parse_dt

SLEEP_STATES = {1: "deep", 2: "light", 3: "light", 4: "awake", 5: "rem"}


def sleep_details(payload: dict) -> tuple[str, int]:
    """Keep unknown stages separate and record evidence for breaking device ties."""
    totals: dict[str, int] = defaultdict(int)
    segments = payload.get("items")
    if not isinstance(segments, list):
        segments = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        try:
            start = int(segment["start_time"])
            end = int(segment["end_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        minutes = (end - start) // 60
        if minutes <= 0:
            continue
        try:
            state = int(segment.get("state"))
        except (TypeError, ValueError, OverflowError):
            state = 0
        totals[SLEEP_STATES.get(state, "unknown")] += minutes
    order = ("deep", "light", "rem", "awake", "unknown")
    stages = [{"stage": name, "minutes": totals[name]} for name in order if totals.get(name)]
    signals = 0
    for key in ("avg_hr", "avg_spo2", "deep_duration"):
        try:
            if float(payload.get(key) or 0) > 0:
                signals += 1
        except (TypeError, ValueError, OverflowError):
            continue
    return json.dumps(stages), signals


def _quality(row: Row) -> tuple:
    try:
        stages = json.loads(row["stages"] or "[]")
    except (TypeError, ValueError):
        stages = []
    if not isinstance(stages, list):
        stages = []
    known = {
        stage["stage"]
        for stage in stages
        if isinstance(stage, dict) and stage.get("stage") in SLEEP_STATES.values()
    }
    return (
        len(known), row["signal_count"] or 0, row["sleep_score"] is not None,
        row["time_asleep_minutes"], row["id"],
    )


def _duplicates_in_group(group: list[tuple[Row, datetime, datetime]]) -> dict[str, str]:
    # Compare against retained sessions only. A broad, low-detail observation
    # should never join two separate, better documented sleep periods.
    kept = []
    duplicates = {}
    for row, start, end in sorted(group, key=lambda entry: _quality(entry[0]), reverse=True):
        for other, left, right in kept:
            overlap = min(end, right) - max(start, left)
            if row["is_nap"] == other["is_nap"] and 2 * overlap > max(end - start, right - left):
                duplicates[row["id"]] = other["id"]
                break
        else:
            kept.append((row, start, end))
    return duplicates


def sleep_duplicates(rows: Iterable[Row]) -> dict[str, str]:
    """Resolve one user's intervals ordered by UTC start, across day and sync boundaries."""
    duplicates = {}
    group = []
    latest_end = None
    for row in rows:
        start, end = parse_dt(row["start_at"]), parse_dt(row["end_at"])
        if not start or not end or end <= start:
            continue
        if latest_end is not None and start >= latest_end:
            if len(group) > 1:
                duplicates.update(_duplicates_in_group(group))
            group = []
        group.append((row, start, end))
        latest_end = max(latest_end, end) if latest_end else end
    if len(group) > 1:
        duplicates.update(_duplicates_in_group(group))
    return duplicates
