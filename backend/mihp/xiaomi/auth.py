"""Xiaomi account authentication.

Two entry points are supported:

* ``authenticate_with_token`` — the long-lived path. A stored ``userId`` +
  ``passToken`` is exchanged for ``ssecurity`` + service cookies. The response
  rotates ``passToken``, so the rotated value is persisted immediately.
* ``start_qr`` / ``poll_qr`` — scan with the Mi Fitness app. The long-polling
  endpoint hands back credentials once the phone approves the login.

Only ``https://*.xiaomi.com`` and ``https://*.io.mi.com`` redirects are followed,
so a compromised response cannot turn this into an SSRF primitive.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import random
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from ..config import Settings
from ..db import Database
from ..security import CredentialCipher
from .crypto import parse_login_body

logger = logging.getLogger(__name__)

ACCOUNT_HOST = "account.xiaomi.com"
LOGIN_PATH = "/pass/serviceLogin"
QR_URL_PATH = "/longPolling/loginUrl"
HEALTH_SID = "miothealth"
HEALTH_STS_CALLBACK = "https://sts-hlth.io.mi.com/healthapp/sts"
ALLOWED_SUFFIXES = ("xiaomi.com", "io.mi.com")
# Fallback when Xiaomi omits qrTips. The Mi Fitness app only scans device-pairing codes.
QR_SCAN_HINT = "用小米手机「设置 → 小米账号」右上角扫一扫，或用米家 / 小米商城 App 扫码"


class MiAuthenticationError(RuntimeError):
    """The stored session is no longer accepted by Xiaomi."""


def _allowed(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_SUFFIXES)


@dataclass
class Session:
    user_id: str
    pass_token: str
    ssecurity: bytes
    cookies: str
    region: str
    epoch: int = 0


class AuthManager:
    """Owns the one and only Xiaomi session for this process."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        cipher: CredentialCipher,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.settings = settings
        self.db = db
        self.cipher = cipher
        self.transport = transport
        self._session: Session | None = None
        self._session_binding: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._login_lock = asyncio.Lock()
        self._epoch = 0
        self._cooldown_until = 0.0
        self.last_error: str | None = None

    # --- transport -------------------------------------------------------

    def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=10.0,
                    read=self.settings.http_timeout_seconds,
                    write=15.0,
                    pool=10.0,
                ),
                follow_redirects=False,
                headers={"User-Agent": self.settings.xiaomi_user_agent},
                transport=self.transport,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- stored credentials ---------------------------------------------

    def stored_credentials(self) -> dict | None:
        row = self.db.load_credentials()
        if not row:
            return None
        try:
            payload = self.cipher.decrypt_json(row["secret"])
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI verbatim
            self.last_error = str(exc)
            return None
        user_id = str(payload.get("user_id") or row["user_id"])
        pass_token = str(payload.get("pass_token") or "")
        if not user_id or not pass_token:
            return None
        return {
            "user_id": user_id,
            "pass_token": pass_token,
            "region": str(payload.get("region") or row["region"] or self.settings.region),
            "_secret": row["secret"],
            "_binding_id": row["binding_id"],
        }

    def _encrypt_session(self, session: Session) -> str:
        return self.cipher.encrypt_json(
            {
                "user_id": session.user_id,
                "pass_token": session.pass_token,
                "region": session.region,
            }
        )
    def _persist_binding(self, session: Session) -> str:
        return self.db.save_credentials(session.user_id, session.region, self._encrypt_session(session))

    def save_credentials(self, user_id: str, pass_token: str, region: str | None = None) -> None:
        session = Session(
            user_id=str(user_id),
            pass_token=str(pass_token),
            ssecurity=b"",
            cookies="",
            region=region or self.settings.region,
        )
        self._persist_binding(session)

    def forget(self) -> None:
        self._session = None
        self._session_binding = None
        self.db.clear_credentials()

    # --- session lifecycle ------------------------------------------------

    @property
    def epoch(self) -> int:
        return self._epoch

    def is_connected(self) -> bool:
        row = self.db.load_credentials()
        return self._session is not None and row is not None and row["binding_id"] == self._session_binding

    def _credentials_for(self, expected_user_id: str | None) -> dict:
        creds = self.stored_credentials()
        if creds is None:
            raise MiAuthenticationError("尚未登录小米账号")
        if expected_user_id is not None and creds["user_id"] != expected_user_id:
            raise MiAuthenticationError("小米账号绑定已变更，请重新同步")
        return creds

    async def _renew_bound_session(self, creds: dict) -> Session:
        await self._wait_for_cooldown()
        session = await self._exchange_token(creds["user_id"], creds["pass_token"], creds["region"])
        if session.user_id != creds["user_id"]:
            raise MiAuthenticationError("小米会话与当前绑定账号不一致")
        if not self.db.replace_credential_secret(creds["_secret"], self._encrypt_session(session)):
            raise MiAuthenticationError("小米账号绑定已变更，请重新同步")
        self._session_binding = creds["_binding_id"]
        self._session = session
        self._epoch += 1
        self.last_error = None
        return session

    async def ensure_session(self, *, expected_user_id: str | None = None) -> Session:
        async with self._login_lock:
            creds = self._credentials_for(expected_user_id)
            if self._session is not None and self._session_binding == creds["_binding_id"]:
                return self._session
            return await self._renew_bound_session(creds)

    async def refresh(self, observed_epoch: int, *, expected_user_id: str | None = None) -> bool:
        """Refresh after a 401. Concurrent callers coalesce on one login."""
        async with self._login_lock:
            try:
                creds = self._credentials_for(expected_user_id)
                if (self._session is not None and self._epoch != observed_epoch
                        and self._session_binding == creds["_binding_id"]):
                    return True
                await self._renew_bound_session(creds)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"登录状态续期失败：{exc}"
                logger.warning("Mi session refresh failed: %s", exc)
                self._session = None
                self._session_binding = None
                self._epoch += 1
                return False
            return True

    async def _wait_for_cooldown(self) -> None:
        while (remaining := self._cooldown_until - time.monotonic()) > 0:
            await asyncio.sleep(min(remaining, 5.0))

    def _cooldown(self, seconds: float) -> None:
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + min(seconds, 30.0))

    async def _exchange_token(self, user_id: str, pass_token: str, region: str) -> Session:
        """serviceLogin → ssecurity → STS cookies."""
        client = self._http()
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await client.get(
                    f"https://{ACCOUNT_HOST}{LOGIN_PATH}",
                    params={"_json": "true", "sid": HEALTH_SID},
                    headers={"Cookie": f"userId={user_id}; passToken={pass_token}"},
                )
                response.raise_for_status()
                payload = parse_login_body(response.text)
                break
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = exc
                if attempt == 0:
                    await asyncio.sleep(0.6 + random.random() * 0.4)
                    continue
                raise MiAuthenticationError(f"无法连接小米账号服务：{exc}") from exc
            except (httpx.HTTPError, ValueError) as exc:
                raise MiAuthenticationError(f"小米账号登录失败：{exc}") from exc
        else:  # pragma: no cover - loop always breaks or raises
            raise MiAuthenticationError(str(last_error))

        code = payload.get("code")
        if code not in (0, "0", None) and not payload.get("ssecurity"):
            raise MiAuthenticationError(str(payload.get("desc") or payload.get("description") or code))
        new_token = payload.get("passToken") or pass_token
        new_user = str(payload.get("userId") or user_id)
        ssecurity_b64 = payload.get("ssecurity")
        location = payload.get("location")
        if not ssecurity_b64 or not location:
            raise MiAuthenticationError("小米未返回有效会话（ssecurity/location 缺失）")
        if not _allowed(str(location)):
            raise MiAuthenticationError("小米返回了非白名单的跳转地址")

        try:
            redirect = await client.get(str(location))
            redirect.raise_for_status()
        except httpx.HTTPError as exc:
            raise MiAuthenticationError(f"小米 STS 授权失败：{exc}") from exc

        cookie_parts = [value.split(";", 1)[0] for value in redirect.headers.get_list("set-cookie")]
        session = Session(
            user_id=new_user,
            pass_token=str(new_token),
            ssecurity=base64.b64decode(ssecurity_b64),
            cookies="; ".join(cookie_parts),
            region=region or self.settings.region,
        )
        logger.info("Mi session established for user %s***", new_user[:3])
        return session

    # --- QR login ---------------------------------------------------------

    async def start_qr(self) -> dict:
        """Ask Xiaomi for a scannable login URL plus its long-poll handle."""
        client = self._http()
        params = {
            "_qrsize": "480",
            "qs": f"?sid={HEALTH_SID}&_json=true",
            "callback": HEALTH_STS_CALLBACK,
            "_hasLogo": "false",
            "sid": HEALTH_SID,
            "serviceParam": "",
            "_locale": "zh_CN",
            "_dc": str(int(time.time() * 1000)),
        }
        try:
            response = await client.get(f"https://{ACCOUNT_HOST}{QR_URL_PATH}", params=params)
            response.raise_for_status()
            payload = parse_login_body(response.text)
        except (httpx.HTTPError, ValueError) as exc:
            raise MiAuthenticationError(f"无法获取扫码登录地址：{exc}") from exc

        login_url = payload.get("loginUrl")
        lp = payload.get("lp")
        if not login_url or not lp:
            raise MiAuthenticationError("小米未返回扫码登录地址")
        if not _allowed(str(lp)):
            raise MiAuthenticationError("小米返回了非白名单的轮询地址")
        return {
            "login_url": str(login_url),
            "lp": str(lp),
            "expires_in": int(payload.get("timeout") or 300),
            # Xiaomi's own scan instructions; the Mi Fitness app cannot scan account QR codes.
            "tips": str(payload.get("qrTips") or "").strip() or None,
        }

    async def poll_qr(self, lp: str) -> dict:
        """Return {'status': 'waiting'|'confirmed', ...} — never raises on a pending scan."""
        if not _allowed(lp):
            raise MiAuthenticationError("非法的轮询地址")
        client = self._http()
        try:
            response = await client.get(lp)
        except httpx.HTTPError as exc:
            logger.debug("QR poll transport error: %s", exc)
            return {"status": "waiting"}
        if response.status_code != 200:
            return {"status": "waiting"}
        try:
            payload = parse_login_body(response.text)
        except ValueError:
            return {"status": "waiting"}
        if payload.get("code") not in (0, "0") or not payload.get("userId") or not payload.get("passToken"):
            return {"status": "waiting"}
        return {
            "status": "confirmed",
            "user_id": str(payload["userId"]),
            "pass_token": str(payload["passToken"]),
        }

    async def complete_qr(self, user_id: str, pass_token: str, region: str | None = None) -> Session:
        """Persist the scanned credentials and prove them by opening a session."""
        target_region = region or self.settings.region
        async with self._login_lock:
            session = await self._exchange_token(user_id, pass_token, target_region)
            if session.user_id != user_id:
                raise MiAuthenticationError("小米会话与扫码账号不一致")
            self._session_binding = self._persist_binding(session)
            self._session = session
            self._epoch += 1
            self.last_error = None
            return session

    # --- status -----------------------------------------------------------

    def status(self) -> dict:
        return self.status_for(self.stored_credentials())

    def status_for(self, creds: dict | None) -> dict:
        binding = creds["_binding_id"] if creds else None
        session = self._session if binding and self._session_binding == binding else None
        connected = session is not None
        return {
            "configured": creds is not None,
            "connected": connected,
            "user_id_masked": _mask(creds["user_id"]) if creds else None,
            "binding_id": binding,
            "region": (session.region if session else (creds["region"] if creds else self.settings.region)),
            "last_error": self.last_error,
        }


def _mask(user_id: str) -> str:
    if len(user_id) <= 4:
        return "*" * len(user_id)
    return user_id[:3] + "*" * (len(user_id) - 5) + user_id[-2:]
