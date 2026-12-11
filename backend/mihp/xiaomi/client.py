"""Signed HTTP client for the Mi Fitness cloud data API.

Every request is RC4-encrypted and SHA-1 signed with a per-request nonce. The
client also owns the rate budget: a token bucket plus a shared cooldown window
so a burst of page requests can never turn into an account lockout.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as dtime
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx

from ..config import Settings
from .auth import AuthManager, MiAuthenticationError, Session
from .crypto import decrypt_b64, encrypt_b64, gen_nonce, signature, signed_nonce

logger = logging.getLogger(__name__)

DATA_PATH = "/app/v1/data/get_fitness_data_by_time"
DAILY_REPORT_PATH = "/app/v1/data/get_aggregated_fitness_data_by_time"
SPORT_PATH = "/app/v1/data/get_sport_records_by_time"

AUTH_CODES = {401, 403, -6, -10001}
RATE_CODES = {429, -20001}
AUTH_MARKERS = (
    "authentication failed",
    "invalid credential",
    "invalid pass token",
    "invalid passtoken",
    "login required",
    "not logged in",
    "session expired",
    "unauthorized",
)
RATE_MARKERS = (
    "too many requests",
    "rate limit",
    "frequently",
    "system busy",
    "try again later",
    "service busy",
)


class MiCloudError(RuntimeError):
    """Any failure talking to the Mi Fitness cloud."""


class MiRateLimitError(MiCloudError):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class TokenBucket:
    """Client-side budget, shared by every request in this process."""

    def __init__(self, per_minute: int, capacity: int = 5):
        self.rate = max(1, per_minute) / 60.0
        self.capacity = float(capacity)
        self._tokens = float(capacity)
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                self._tokens = min(self.capacity, self._tokens + (now - self._updated) * self.rate)
                self._updated = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                wait = (1 - self._tokens) / self.rate
            await asyncio.sleep(min(max(wait, 0.05), 5.0))


def _is_auth_error(code: Any, message: str) -> bool:
    text = message.casefold()
    return code in AUTH_CODES or any(marker in text for marker in AUTH_MARKERS)


def _is_rate_limit(code: Any, message: str) -> bool:
    text = message.casefold()
    return code in RATE_CODES or any(marker in text for marker in RATE_MARKERS)


def _retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, min(30.0, float(raw)))
    except ValueError:
        return None


class MiCloudClient:
    def __init__(
        self,
        settings: Settings,
        auth: AuthManager,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings
        self.auth = auth
        self.transport = transport
        self.bucket = TokenBucket(settings.rate_per_minute)
        self._client: httpx.AsyncClient | None = None
        self._cooldown_until = 0.0
        self.last_error: str | None = None

    # --- transport ---------------------------------------------------------

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=10.0,
                    read=self.settings.http_timeout_seconds,
                    write=20.0,
                    pool=10.0,
                ),
                follow_redirects=False,
                headers={
                    "User-Agent": self.settings.xiaomi_user_agent,
                    "Accept": "*/*",
                },
                transport=self.transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- addressing --------------------------------------------------------

    def base_url(self, region: str | None = None) -> str:
        name = region or self.settings.region or "cn"
        if name in ("", "cn"):
            return "https://hlth.io.mi.com"
        label = name.replace("-", "")
        if not label.isascii() or not label.isalnum():
            raise MiCloudError("无效的小米区域")
        return f"https://{name}.hlth.io.mi.com"

    def zone(self, region: str | None = None) -> ZoneInfo:
        if (region or self.settings.region or "cn") in ("", "cn"):
            return ZoneInfo("Asia/Shanghai")
        return ZoneInfo("UTC")

    def _range_timestamps(self, start: str, end: str, region: str | None = None) -> tuple[int, int]:
        tz = self.zone(region)
        start_dt = datetime.combine(date.fromisoformat(start), dtime.min, tzinfo=tz)
        end_dt = datetime.combine(date.fromisoformat(end), dtime.max, tzinfo=tz)
        return int(start_dt.timestamp()), int(end_dt.timestamp())

    # --- core request ------------------------------------------------------

    async def _wait_cooldown(self) -> None:
        while (remaining := self._cooldown_until - time.monotonic()) > 0:
            await asyncio.sleep(min(remaining, 5.0))

    def _cooldown(self, seconds: float) -> None:
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + min(seconds, 30.0))

    async def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        sign_path: str | None = None,
        attempts: int = 3,
        expected_user_id: str | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(attempts):
            await self._wait_cooldown()
            await self.bucket.acquire()
            session = await self.auth.ensure_session(expected_user_id=expected_user_id)
            observed_epoch = self.auth.epoch
            try:
                result = await self._send(session, path, payload, sign_path or path)
                self.last_error = None
                return result
            except MiRateLimitError as exc:
                last_error = exc
                wait = exc.retry_after if exc.retry_after is not None else 2.0 * (2**attempt)
                wait = min(30.0, wait + random.uniform(0.1, 0.7))
                self._cooldown(wait)
                logger.warning("Mi cloud rate-limited on %s; cooling down %.1fs", path, wait)
                if attempt == attempts - 1:
                    break
                continue
            except MiAuthenticationError as exc:
                last_error = exc
                logger.info("Mi cloud auth rejected on %s; refreshing session", path)
                if attempt == attempts - 1 or not await self.auth.refresh(
                    observed_epoch, expected_user_id=expected_user_id
                ):
                    raise
                continue
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = exc
                if attempt == attempts - 1:
                    break
                await asyncio.sleep(min(4.0, 0.5 * (2**attempt)) + random.random() * 0.2)
                continue
        raise MiCloudError(f"小米云端请求失败：{last_error}") from last_error

    async def _send(
        self, session: Session, path: str, payload: dict[str, Any], sign_path: str
    ) -> dict[str, Any]:
        client = self._http()
        nonce = gen_nonce()
        signed = signed_nonce(session.ssecurity, nonce)
        plain = {"data": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}
        plain["rc4_hash__"] = signature("POST", sign_path, plain, signed)

        encrypted = {key: encrypt_b64(signed, value) for key, value in plain.items()}
        encrypted["signature"] = signature("POST", sign_path, encrypted, signed)
        encrypted["_nonce"] = base64.b64encode(nonce).decode()

        try:
            response = await client.post(
                self.base_url(session.region) + path,
                headers={
                    "Cookie": session.cookies,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                content=urlencode(encrypted),
            )
        except httpx.HTTPError:
            raise

        if response.status_code == 429:
            raise MiRateLimitError("HTTP 429", _retry_after(response.headers))
        if response.status_code in (401, 403):
            raise MiAuthenticationError(f"HTTP {response.status_code}")
        if response.status_code >= 500:
            raise MiCloudError(f"小米云端 HTTP {response.status_code}")
        if response.status_code != 200:
            raise MiCloudError(f"小米云端 HTTP {response.status_code}: {response.text[:120]}")

        try:
            body = json.loads(decrypt_b64(signed, response.text.strip()))
        except Exception as exc:  # noqa: BLE001 - malformed / tampered response
            raise MiCloudError(f"无法解析小米云端响应：{exc}") from exc

        code = body.get("code")
        if code not in (0, "0"):
            message = str(body.get("message") or body.get("desc") or "unknown error")
            if _is_auth_error(code, message):
                raise MiAuthenticationError(message)
            if _is_rate_limit(code, message):
                raise MiRateLimitError(message)
            raise MiCloudError(message)
        result = body.get("result")
        return result if isinstance(result, dict) else {}

    # --- data endpoints ----------------------------------------------------

    async def _paginate(
        self, path: str, payload: dict[str, Any], key: str, *, expected_user_id: str | None = None,
    ) -> list[dict]:
        items: list[dict] = []
        next_key: str | None = None
        seen: set[str] = set()
        for _ in range(self.settings.max_pages):
            body = dict(payload)
            if next_key:
                body["next_key"] = next_key
            result = await self._post(path, body, expected_user_id=expected_user_id)
            chunk = result.get(key)
            if isinstance(chunk, list):
                items.extend(item for item in chunk if isinstance(item, dict))
            if not result.get("has_more"):
                break
            candidate = result.get("next_key")
            if not candidate:
                break
            candidate = str(candidate)
            if candidate in seen:
                raise MiCloudError("小米云端分页游标重复，已中止以防死循环")
            seen.add(candidate)
            next_key = candidate
        else:
            raise MiCloudError("小米云端分页超过安全上限")
        return items

    async def fetch_key(
        self, key: str, start: str, end: str, *, tag: str | None = None, expected_user_id: str | None = None
    ) -> list[dict]:
        start_ts, end_ts = self._range_timestamps(start, end)
        payload: dict[str, Any] = {"start_time": start_ts, "end_time": end_ts, "key": key}
        if tag:
            payload["tag"] = tag
        return await self._paginate(DATA_PATH, payload, "data_list", expected_user_id=expected_user_id)

    async def fetch_daily_report(
        self, key: str, start: str, end: str, *, expected_user_id: str | None = None,
    ) -> list[dict]:
        # The report's UTC-midnight timestamp labels the calendar date. The API
        # excludes the lower bound, so send the previous day's key.
        first = datetime.combine(date.fromisoformat(start) - timedelta(days=1), dtime.min, tzinfo=UTC)
        last = datetime.combine(date.fromisoformat(end), dtime.min, tzinfo=UTC)
        payload = {
            "tag": "daily_report", "key": key, "reverse": True, "limit": 50,
            "start_time": int(first.timestamp()), "end_time": int(last.timestamp()),
        }
        return await self._paginate(
            DAILY_REPORT_PATH, payload, "data_list", expected_user_id=expected_user_id,
        )

    async def fetch_sport_records(self, start: str, end: str, *, expected_user_id: str | None = None) -> list[dict]:
        start_ts, end_ts = self._range_timestamps(start, end)
        payload = {"start_time": start_ts, "end_time": end_ts, "limit": 50}
        return await self._paginate(SPORT_PATH, payload, "sport_records", expected_user_id=expected_user_id)


__all__ = [
    "MiAuthenticationError",
    "MiCloudClient",
    "MiCloudError",
    "MiRateLimitError",
    "TokenBucket",
]
