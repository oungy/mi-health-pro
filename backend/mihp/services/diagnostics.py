"""Data self-check: is the parser actually understanding what Xiaomi returns?

The protocol is implemented from observed behaviour, not documentation. When a
data type comes back empty there are three very different explanations:

1. the account genuinely has no such data (e.g. no smart scale),
2. the upstream changed a field name,
3. our parser rejected the rows.

This module separates those cases using only what is already stored, and can
re-run the mapping over ``raw_records`` without hitting the cloud again.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from typing import Any

from ..config import Settings
from ..db import TABLES, Database
from ..xiaomi.mapping import (
    DAILY_ACTIVITY_REPORTS,
    item_time,
    map_daily,
    map_records,
    value_payload,
)

SAMPLE_SIZE = 600
RECENT_PREVIEW = 3
PREVIEW_CHARS = 1600


class Diagnostics:
    def __init__(self, db: Database, settings: Settings):
        self.db = db
        self.settings = settings

    # --- helpers ----------------------------------------------------------

    @staticmethod
    def _loads(payload: str) -> dict | None:
        try:
            item = json.loads(payload)
        except (TypeError, json.JSONDecodeError):
            return None
        return item if isinstance(item, dict) else None

    def _raw_items(self, user_id: str, data_type: str, limit: int | None = None) -> list[dict]:
        sql = (
            "SELECT payload, source_key FROM raw_records WHERE user_id = ? AND data_type = ? "
            "ORDER BY fetched_at DESC"
        )
        params: list[Any] = [user_id, data_type]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.db.query(sql, params)
        items: list[dict] = []
        sleep_keys = {row["source_key"] for row in rows} if data_type == "sleep" else set()
        for row in rows:
            item = self._loads(row["payload"])
            if item is None:
                continue
            key = str(row.get("source_key") or "")
            # Newer rows are "<series>|<natural key>"; older ones had no series.
            item["__source"] = key.split("|", 1)[0] if "|" in key else None
            # A device-specific backfill supersedes the old time-only sleep key.
            if sleep_keys and item.get("sid"):
                anchor = item.get("time")
                device_key = f"{anchor}|{item['sid']}"
                if key in (str(anchor), f"sleep|{anchor}") and (
                    device_key in sleep_keys or f"sleep|{device_key}" in sleep_keys
                ):
                    continue
            items.append(item)
        return items

    @staticmethod
    def _split(data_type: str, items: list[dict]) -> list[list[dict]]:
        """Split the shared raw bucket back into its upstream series.

        ``daily_activity`` mixes the ``steps`` and ``calories`` series, and
        ``heart_rate`` mixes ordinary samples with resting ones. Newer rows
        carry the series explicitly; older rows are split on the field each
        series is known to carry.
        """
        legacy = [item for item in items if not item.get("__source")]

        def by_source(name: str) -> list[dict]:
            return [item for item in items if item.get("__source") == name]

        if data_type == "daily_activity":
            steps = by_source("steps") + [i for i in legacy if "steps" in value_payload(i)]
            calories = by_source("calories") + [i for i in legacy if "steps" not in value_payload(i)]
            return [steps, calories]
        if data_type == "heart_rate":
            normal = by_source("heart_rate") + [
                i for i in legacy if "date_time" not in value_payload(i)
            ]
            resting = by_source("resting_heart_rate") + [
                i for i in legacy if "date_time" in value_payload(i)
            ]
            return [normal, resting]
        return [items]

    def parse(self, data_type: str, items: list[dict], user_id: str) -> list[dict]:
        tz = self.settings.timezone
        if data_type == "daily_activity":
            steps, calories = self._split(data_type, items)
            reports = {source: [] for source in DAILY_ACTIVITY_REPORTS}
            for item in items:
                source = item.get("__source")
                if source in reports:
                    reports[source].append(item)
            return map_daily(steps, calories, user_id, tz, reports=reports)
        if data_type == "heart_rate":
            normal, resting = self._split(data_type, items)
            return map_records("heart_rate", normal, user_id, tz) + map_records(
                "resting_heart_rate", resting, user_id, tz
            )
        return map_records(data_type, items, user_id, tz)

    @staticmethod
    def _fields(items: list[dict]) -> list[dict]:
        counter: Counter[str] = Counter()
        total = 0
        for item in items:
            payload = value_payload(item)
            if not payload:
                continue
            total += 1
            counter.update(payload.keys())
        if total == 0:
            return []
        return [
            {"name": name, "count": count, "ratio": round(count / total, 3)}
            for name, count in counter.most_common(14)
        ]

    def _recent(self, items: list[dict]) -> list[dict]:
        out: list[dict] = []
        for item in items[:RECENT_PREVIEW]:
            preview = {
                "time": item.get("time"),
                "sid": item.get("sid"),
                "key": item.get("key"),
                "zone_offset": item.get("zone_offset"),
                "value": value_payload(item),
            }
            text = json.dumps(preview, ensure_ascii=False, indent=2)
            if len(text) > PREVIEW_CHARS:
                text = text[:PREVIEW_CHARS] + "\n…"
            out.append({"json": text})
        return out

    # --- public API -------------------------------------------------------

    def overview(self, user_id: str) -> dict:
        types: list[dict] = []
        warnings: list[str] = []

        for data_type, spec in TABLES.items():
            raw_total = self.db.scalar(
                "SELECT COUNT(*) FROM raw_records WHERE user_id = ? AND data_type = ?",
                (user_id, data_type),
            ) or 0
            stored = self.db.scalar(
                f"SELECT COUNT(*) FROM {spec.read_table} WHERE user_id = ?", (user_id,)
            ) or 0
            last_raw = self.db.scalar(
                "SELECT MAX(fetched_at) FROM raw_records WHERE user_id = ? AND data_type = ?",
                (user_id, data_type),
            )
            newest = self.db.scalar(
                f"SELECT MAX({spec.time_column}) FROM {spec.read_table} WHERE user_id = ?",
                (user_id,),
            )

            sample = self._raw_items(user_id, data_type, SAMPLE_SIZE)
            parsed = self.parse(data_type, sample, user_id) if sample else []
            # daily_activity aggregates many minute slices into one day, so
            # "mapped rows / raw items" would look like a 99% failure rate.
            # Judge it on how many raw items carry a usable timestamp instead.
            aggregated = data_type == "daily_activity"
            valid = sum(1 for item in sample if item_time(item) is not None) if sample else 0
            ratio_base = valid if aggregated else len(parsed)
            entry = {
                "data_type": data_type,
                "raw": int(raw_total),
                "stored": int(stored),
                "sample": len(sample),
                "parsed": len(parsed),
                "aggregated": aggregated,
                "valid_items": valid if aggregated else len(parsed),
                "parse_ratio": round(ratio_base / len(sample), 3) if sample else None,
                "last_raw_at": last_raw,
                "newest_record": str(newest) if newest else None,
                "fields": self._fields(sample),
                "recent": self._recent(sample),
                "reparse_safe": True,
            }
            if raw_total == 0 and stored == 0:
                entry["diagnosis"] = "上游未返回该类数据（账号/设备可能不支持）"
            elif raw_total > 0 and stored == 0:
                entry["diagnosis"] = "有原始数据但全部解析失败——字段可能已变更"
            elif sample and ratio_base == 0:
                entry["diagnosis"] = "最近样本无法解析"
            elif sample and ratio_base < len(sample) * 0.5:
                entry["diagnosis"] = "解析率偏低，建议检查字段"
            else:
                entry["diagnosis"] = None
            types.append(entry)

            if raw_total > 0 and stored == 0:
                warnings.append(f"{data_type}: 原始数据 {raw_total} 条，但标准化表为空")

        return {
            "user_id": user_id,
            "types": types,
            "warnings": warnings,
            "sample_size": SAMPLE_SIZE,
        }

    def reparse(self, data_type: str, user_id: str) -> dict:
        if data_type not in TABLES:
            raise ValueError(f"unknown data type: {data_type}")
        started = time.perf_counter()
        items = self._raw_items(user_id, data_type)
        rows = self.parse(data_type, items, user_id)
        stats = self.db.upsert(data_type, rows)
        return {
            "data_type": data_type,
            "raw": len(items),
            "parsed": len(rows),
            "added_or_changed": stats["changed"],
            "unchanged": stats["unchanged"],
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        }
