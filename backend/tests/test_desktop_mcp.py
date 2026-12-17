"""Real HTTP on loopback, synthetic data, no worker or connection to Xiaomi."""

import json
import socket
from contextlib import asynccontextmanager, contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mihp.api.app import create_app

CONTROL = "/api/desktop-mcp"
TOKEN = "private-desktop-window"
WINDOW = {"X-MIHP-Desktop": TOKEN}


@asynccontextmanager
async def session(url, headers):
    async with (
        httpx.AsyncClient(headers=headers, trust_env=False) as http,
        streamable_http_client(url, http_client=http) as (rx, tx, _),
        ClientSession(rx, tx) as client,
    ):
        await client.initialize()
        yield client


def payload(result):
    assert not result.isError, result.content
    return result.structuredContent or json.loads(result.content[0].text)


@contextmanager
def bound_socket():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock.getsockname()[1]


def port_number():
    with bound_socket() as port:
        return port


def change(client, port, enabled=True):
    response = client.put(CONTROL, json={"enabled": enabled, "port": port})
    response.raise_for_status()
    return response.json()["data"]


def issue(client, sync=False):
    response = client.post(f"{CONTROL}/keys", json={"name": "Agent", "sync": sync})
    response.raise_for_status()
    return response.json()["data"]["key"]


def test_desktop_only_control_and_port_conflict(settings):
    with TestClient(create_app(settings)) as web:
        assert web.put(CONTROL, json={"enabled": True, "port": 18765}).status_code == 404
    with TestClient(create_app(settings, desktop_token=TOKEN), base_url="http://127.0.0.1") as desktop:
        assert desktop.get(CONTROL).status_code == 403
        assert desktop.post(f"{CONTROL}/keys", json={"name": "no"}).status_code == 403
        desktop.headers.update(WINDOW)
        state = desktop.get(CONTROL).json()["data"]
        assert not state["enabled"] and not state["running"] and state["port"] == 18765
        for invalid in (0, 80, 65536):
            assert desktop.put(CONTROL, json={"enabled": True, "port": invalid}).status_code == 422
        with bound_socket() as taken:
            state = change(desktop, taken)
            assert not state["running"] and str(taken) in state["error"]
            assert desktop.get("/api/health").status_code == 200
        port = port_number()
        assert change(desktop, port)["running"]
        assert desktop.post(f"{CONTROL}/keys", json={"name": "no login"}).status_code == 409
        assert not change(desktop, port, False)["running"]
    with TestClient(create_app(settings, desktop_token=TOKEN), headers=WINDOW) as desktop:
        assert not desktop.get(CONTROL).json()["data"]["enabled"]


@pytest.mark.asyncio
async def test_desktop_mcp_real_transport_and_lifecycle(settings, auth, db):
    auth.save_credentials("u1", "fixture")
    day = "2026-01-02"
    db.upsert("daily_activity", [
        {"user_id": u, "id": "act", "date": day, "steps": steps, "distance_m": 500, "active_kcal": 60}
        for u, steps in [("u1", 2468), ("u2", 5555)]
    ])
    port = port_number()
    base = f"http://127.0.0.1:{port}"
    url = base + "/mcp"
    with TestClient(create_app(settings, desktop_token=TOKEN), headers=WINDOW) as desktop:
        state = change(desktop, port)
        assert state["running"] and state["url"] == url
        read = issue(desktop)
        sync = issue(desktop, True)
        state = desktop.get(CONTROL).json()["data"]
        assert read not in str(state) and "digest" not in str(state)
        assert [k["sync"] for k in state["keys"]] == [False, True]
        read_header = {"X-API-Key": read}
        sync_header = {"Authorization": "Bearer " + sync}
        with httpx.Client(base_url=base, trust_env=False) as external:
            for route in ("/", "/api/overview", CONTROL, "/docs", "/oauth/token"):
                assert external.get(route, headers=sync_header).status_code == 404
            for headers in ({}, WINDOW, {"X-API-Key": "invalid"}):
                assert external.post("/mcp", headers=headers).status_code == 401
            for header in ({"Host": "example.org"}, {"Origin": "https://example.org"}):
                assert external.post("/mcp", headers=sync_header | header).status_code == 403

        async with session(url, read_header) as reader:
            assert len((await reader.list_tools()).tools) == 12
            result = await reader.call_tool("daily_steps", {"start_date": day, "end_date": day})
            assert payload(result)["data"]["days"][0]["steps"] == 2468
            assert payload(await reader.call_tool("data_coverage"))["data"]["types"]
            assert payload(await reader.call_tool("sync_status"))["status"] == "ok"
            denied = await reader.call_tool("trigger_sync", {"data_types": ["daily_activity"]})
            assert payload(denied)["status"] == "error"
            assert not db.list_jobs(user_id="u1")
            async with session(url, sync_header) as writer:
                result = await writer.call_tool("trigger_sync", {"data_types": ["daily_activity"]})
                assert len(payload(result)["data"]["enqueued"]) == 1
            assert payload(await reader.call_tool("trigger_sync", {}))["status"] == "error"
        assert len(db.list_jobs(user_id="u1")) == 1
        desktop.delete(f"{CONTROL}/keys/{state['keys'][0]['id']}").raise_for_status()
        assert httpx.post(url, headers=read_header, trust_env=False).status_code == 401
        assert not change(desktop, port, False)["running"]
        with pytest.raises(httpx.ConnectError):
            httpx.post(url, headers=sync_header, trust_env=False)
        assert change(desktop, port)["running"]

    with pytest.raises(httpx.ConnectError):
        httpx.post(url, headers=sync_header, trust_env=False)
    with TestClient(create_app(settings, desktop_token=TOKEN), headers=WINDOW) as desktop:
        state = desktop.get(CONTROL).json()["data"]
        assert state["url"] == url and state["running"] and len(state["keys"]) == 1
        async with session(url, sync_header) as client:
            assert payload(await client.call_tool("sync_status"))["status"] == "ok"
        auth.save_credentials("u2", "other")
        assert httpx.post(url, headers=sync_header, trust_env=False).status_code == 401
        assert desktop.get(CONTROL).json()["data"]["keys"] == []
