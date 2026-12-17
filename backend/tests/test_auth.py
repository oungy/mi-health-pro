from __future__ import annotations

import base64
import json

import httpx
import pytest

from mihp.security import CredentialCipher
from mihp.services.scheduler import AUTO_SYNC_SETTING, Worker
from mihp.services.sync import SyncEngine
from mihp.xiaomi.auth import AuthManager, MiAuthenticationError
from mihp.xiaomi.client import MiCloudClient

LOGIN_PREFIX = "&&&START&&&"


def _login_payload(user_id: str = "10086", token: str = "rotated-token") -> str:
    return LOGIN_PREFIX + json.dumps(
        {
            "code": 0,
            "userId": user_id,
            "passToken": token,
            "ssecurity": base64.b64encode(b"s" * 16).decode(),
            "location": "https://sts-hlth.io.mi.com/healthapp/sts?ticket=abc",
        }
    )


def _transport(handler):
    return httpx.MockTransport(handler)


@pytest.fixture
def login_transport():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "account.xiaomi.com":
            assert request.url.path == "/pass/serviceLogin"
            assert "passToken=stored-token" in request.headers.get("cookie", "")
            return httpx.Response(200, text=_login_payload(), headers={"set-cookie": "a=1; Path=/"})
        if request.url.host == "sts-hlth.io.mi.com":
            return httpx.Response(
                200,
                text="ok",
                headers=[
                    ("set-cookie", "serviceToken=st-123; Path=/"),
                    ("set-cookie", "cUserId=abc; Path=/"),
                ],
            )
        return httpx.Response(404)

    transport = _transport(handler)
    transport.seen = seen  # type: ignore[attr-defined]
    return transport


def test_token_login_persists_rotated_credentials(settings, db, login_transport):
    cipher = CredentialCipher(settings.resolve_master_key())
    auth = AuthManager(settings, db, cipher, transport=login_transport)
    db.save_credentials(
        "10086",
        "cn",
        cipher.encrypt_json({"user_id": "10086", "pass_token": "stored-token", "region": "cn"}),
    )

    import asyncio

    session = asyncio.run(auth.ensure_session())

    assert session.user_id == "10086"
    assert session.ssecurity == b"s" * 16
    assert "serviceToken=st-123" in session.cookies
    assert "cUserId=abc" in session.cookies

    stored = db.load_credentials()
    payload = cipher.decrypt_json(stored["secret"])
    assert payload["pass_token"] == "rotated-token"
    assert payload["pass_token"] != "stored-token"


async def test_worker_session_follows_active_account_binding(settings, db, cipher):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "account.xiaomi.com":
            user = "second" if "userId=second;" in request.headers["cookie"] else "first"
            return httpx.Response(200, text=_login_payload(user, f"rotated-{user}"))
        return httpx.Response(200, headers={"set-cookie": "serviceToken=fixture"})

    api_auth = AuthManager(settings, db, cipher, transport=_transport(handler))
    worker_auth = AuthManager(settings, db, cipher, transport=_transport(handler))
    try:
        await api_auth.complete_qr("first", "fixture-first")
        assert (await worker_auth.ensure_session()).user_id == "first"
        assert api_auth.status()["connected"]

        api_auth.save_credentials("second", "fixture-second")
        assert (await worker_auth.ensure_session()).user_id == "second"
        assert api_auth.stored_credentials()["user_id"] == "second"
        with pytest.raises(MiAuthenticationError):
            await worker_auth.ensure_session(expected_user_id="first")
        assert (await worker_auth.ensure_session(expected_user_id="second")).user_id == "second"

        api_auth.forget()
        assert not worker_auth.is_connected()
    finally:
        await api_auth.aclose()
        await worker_auth.aclose()


async def test_worker_writes_records_for_only_the_active_account(settings, db, cipher, monkeypatch):
    auth = AuthManager(settings, db, cipher, transport=_transport(lambda request: (
        httpx.Response(200, text=_login_payload("active"))
        if request.url.host == "account.xiaomi.com" else httpx.Response(200)
    )))
    cloud = MiCloudClient(settings, auth)

    async def send(session, path, payload, sign_path):
        assert session.user_id == "active"
        assert payload["key"] == "heart_rate" or payload["key"] == "resting_heart_rate"
        return {"data_list": [{"time": 1767315600, "zone_offset": 28800, "value": {"bpm": 71}}]}

    monkeypatch.setattr(cloud, "_send", send)
    engine = SyncEngine(settings, db, auth, cloud)
    worker = Worker(settings, db, auth, cloud, engine)
    db.set_setting(AUTO_SYNC_SETTING, "0")
    old_job = db.create_job("previous", "heart_rate", priority=10)
    auth.save_credentials("active", "fixture")
    active_job = db.create_job(
        "active", "heart_rate", mode="backfill", start_date="2026-01-02", end_date="2026-01-02",
    )

    try:
        assert await worker.run_once()
        assert db.job_detail(active_job)["status"] == "done"
        assert db.job_detail(old_job)["status"] == "pending"
        assert db.query("SELECT DISTINCT user_id FROM heart_rate_samples") == [{"user_id": "active"}]
        assert db.query("SELECT DISTINCT user_id FROM raw_records") == [{"user_id": "active"}]
    finally:
        await worker.aclose()


def test_login_rejects_non_xiaomi_redirect(settings, db):
    cipher = CredentialCipher(settings.resolve_master_key())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "account.xiaomi.com":
            body = json.loads(_login_payload()[len(LOGIN_PREFIX) :])
            body["location"] = "https://evil.example.com/steal"
            return httpx.Response(200, text=LOGIN_PREFIX + json.dumps(body))
        return httpx.Response(200)

    auth = AuthManager(settings, db, cipher, transport=_transport(handler))
    with pytest.raises(MiAuthenticationError):
        import asyncio

        asyncio.run(auth._exchange_token("10086", "stored-token", "cn"))


def test_qr_start_and_poll(settings, db):
    cipher = CredentialCipher(settings.resolve_master_key())
    state = {"polls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/longPolling/loginUrl":
            return httpx.Response(
                200,
                text=LOGIN_PREFIX
                + json.dumps(
                    {
                        "loginUrl": "https://account.xiaomi.com/longPolling/qr/abc",
                        "lp": "https://account.xiaomi.com/longPolling/lp/abc",
                        "timeout": 120,
                        "qrTips": "可使用小米手机或平板扫码登录",
                    }
                ),
            )
        if request.url.path == "/longPolling/lp/abc":
            state["polls"] += 1
            if state["polls"] == 1:
                return httpx.Response(200, text=LOGIN_PREFIX + json.dumps({"code": 70016}))
            return httpx.Response(
                200,
                text=LOGIN_PREFIX
                + json.dumps({"code": 0, "userId": 42, "passToken": "qr-token"}),
            )
        return httpx.Response(404)

    auth = AuthManager(settings, db, cipher, transport=_transport(handler))

    import asyncio

    started = asyncio.run(auth.start_qr())
    assert started["login_url"].startswith("https://account.xiaomi.com/")
    assert started["tips"] == "可使用小米手机或平板扫码登录"
    assert asyncio.run(auth.poll_qr(started["lp"]))["status"] == "waiting"
    confirmed = asyncio.run(auth.poll_qr(started["lp"]))
    assert confirmed == {"status": "confirmed", "user_id": "42", "pass_token": "qr-token"}


def test_status_masks_user_id(settings, db):
    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "1234567890",
        "cn",
        cipher.encrypt_json({"user_id": "1234567890", "pass_token": "t", "region": "cn"}),
    )
    auth = AuthManager(settings, db, cipher, transport=_transport(lambda r: httpx.Response(500)))
    status = auth.status()
    assert status["configured"] is True
    assert status["user_id_masked"] == "123*****90"
    assert status["connected"] is False


def test_missing_credentials_raise(settings, db):
    cipher = CredentialCipher(settings.resolve_master_key())
    auth = AuthManager(settings, db, cipher, transport=_transport(lambda r: httpx.Response(500)))

    import asyncio

    with pytest.raises(MiAuthenticationError):
        asyncio.run(auth.ensure_session())


def test_refresh_coalesces_after_failure(settings, db):
    cipher = CredentialCipher(settings.resolve_master_key())
    db.save_credentials(
        "1",
        "cn",
        cipher.encrypt_json({"user_id": "1", "pass_token": "t", "region": "cn"}),
    )
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, text=LOGIN_PREFIX + json.dumps({"code": 70016}))

    auth = AuthManager(settings, db, cipher, transport=_transport(handler))

    import asyncio

    ok = asyncio.run(auth.refresh(0))
    assert ok is False
    assert auth.last_error is not None
    assert calls["n"] == 1
