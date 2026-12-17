"""Opt-in desktop MCP on its own loopback socket, separate from the Electron API."""

from __future__ import annotations

import asyncio
import logging
import secrets
import socket
from contextlib import asynccontextmanager, nullcontext
from dataclasses import replace

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.datastructures import Headers

from .mcp_context import desktop_grant
from .mcp_server import build_mcp
from .security import hash_api_key, issue_api_key

logger = logging.getLogger(__name__)
HOST = "127.0.0.1"
CONTROL = "/api/desktop-mcp"


class ListenerSettings(BaseModel):
    enabled: bool = False
    port: int = Field(18765, ge=1024, le=65535, strict=True)


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    sync: bool = False


class Grant(NewKey):
    id: str
    prefix: str
    digest: str
    binding: str


class DesktopSettings(ListenerSettings):
    keys: list[Grant] = Field(default_factory=list)


class _LocalServer(uvicorn.Server):
    def capture_signals(self):
        # The Electron API's outer Uvicorn server owns shutdown.
        return nullcontext()


class DesktopMcp:
    def __init__(self, app: FastAPI):
        self.state = app.state
        self.db = app.state.db
        self.lock = asyncio.Lock()
        self.server: _LocalServer | None = None
        self.task: asyncio.Task | None = None
        self.error: str | None = None
        try:
            self.config = DesktopSettings.model_validate_json(self.db.get_setting("desktop_mcp") or "{}")
        except ValidationError:
            self.config = DesktopSettings()
            self.error = "无法读取 MCP 设置，服务已关闭。请重新配置。"

    def binding(self) -> str | None:
        row = self.db.load_credentials()
        return row["binding_id"] if row else None

    @property
    def running(self) -> bool:
        return bool(self.task and not self.task.done() and self.server and self.server.started)

    def status(self) -> dict:
        binding = self.binding()
        return {"status": "ok", "data": {
            "enabled": self.config.enabled,
            "running": self.running,
            "port": self.config.port,
            "url": f"http://{HOST}:{self.config.port}/mcp",
            "error": self.error,
            "keys": [
                key.model_dump(exclude={"digest", "binding"})
                for key in self.config.keys if binding and key.binding == binding
            ],
        }}

    def save(self, **updates) -> None:
        config = self.config.model_copy(update=updates)
        self.db.set_setting("desktop_mcp", config.model_dump_json())
        self.config = config

    def transport(self):
        settings = replace(self.state.settings, require_auth=True)
        mcp = build_mcp(self.state.query, settings, self.db, self.state.engine, desktop=True)
        inner = mcp.streamable_http_app()
        host = f"{HOST}:{self.config.port}"

        async def guarded(scope, receive, send):
            if scope["type"] != "http":
                return await inner(scope, receive, send)
            headers = Headers(scope=scope)
            if scope["path"] not in ("/mcp", "/mcp/"):
                return await JSONResponse({"error": "not found"}, 404)(scope, receive, send)
            if headers.get("host") != host or headers.get("origin") not in (None, "http://" + host):
                return await JSONResponse({"error": "invalid host or origin"}, 403)(scope, receive, send)
            raw = headers.get("x-api-key", "").strip()
            auth = headers.get("authorization", "")
            if not raw and auth.lower().startswith("bearer "):
                raw = auth[7:].strip()
            digest = hash_api_key(raw)
            key = next((k for k in self.config.keys if secrets.compare_digest(k.digest, digest)), None)
            if not raw or not self.config.enabled or not key or not key.binding or key.binding != self.binding():
                response = JSONResponse({"error": "unauthorized"}, 401, headers={"WWW-Authenticate": "Bearer"})
                return await response(scope, receive, send)
            with desktop_grant(key.binding, sync=key.sync):
                await inner({**scope, "path": "/mcp", "raw_path": b"/mcp"}, receive, send)

        return guarded

    async def serve(self) -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                listener.bind((HOST, self.config.port))
                config = uvicorn.Config(
                    self.transport(), host=HOST, port=self.config.port, loop="asyncio",
                    http="h11", ws="none", proxy_headers=False, access_log=False,
                    lifespan="on", log_config=None, timeout_graceful_shutdown=2,
                )
                self.server = _LocalServer(config)
                await self.server.serve(sockets=[listener])
                if not self.server.should_exit:
                    self.error = "MCP 已意外停止，请重新启动。"
        except OSError:
            self.error = f"无法使用本机端口 {self.config.port}，请更换端口后重试。"
        except Exception:
            logger.exception("Desktop MCP failed")
            self.error = "MCP 启动失败，请重试或检查应用安装是否完整。"

    async def start(self) -> None:
        self.error = None
        self.task = asyncio.create_task(self.serve())
        for _ in range(500):
            if self.running or self.task.done():
                return
            await asyncio.sleep(0.01)
        await self.stop()
        self.error = "MCP 启动超时，请重试。"

    async def stop(self) -> None:
        if self.server:
            self.server.should_exit = True
        if self.task:
            await self.task
        self.task = self.server = None

    @asynccontextmanager
    async def lifespan(self):
        try:
            if self.config.enabled:
                await self.start()
            yield
        finally:
            await self.stop()

    async def configure(self, body: ListenerSettings) -> dict:
        async with self.lock:
            if self.running and body.enabled and self.config.port == body.port:
                return self.status()
            await self.stop()
            self.save(enabled=body.enabled, port=body.port)
            self.error = None
            if body.enabled:
                await self.start()
            return self.status()

    async def issue(self, body: NewKey) -> dict:
        async with self.lock:
            binding = self.binding()
            if not self.running or not binding:
                raise HTTPException(409, "请先开启 MCP 并登录小米账号。")
            issued = issue_api_key()
            key = Grant(
                id=secrets.token_hex(16), name=body.name.strip() or "Agent", sync=body.sync,
                prefix=issued.prefix, digest=issued.digest, binding=binding,
            )
            current = [k for k in self.config.keys if k.binding == binding]
            self.save(keys=[*current, key])
            return {"status": "ok", "data": {"key": issued.plaintext, "id": key.id}}

    async def revoke(self, key_id: str) -> dict:
        async with self.lock:
            self.save(keys=[k for k in self.config.keys if k.id != key_id])
            return self.status()


def install_desktop_access(app: FastAPI, token: str) -> None:
    if not token:
        raise ValueError("A private desktop token is required")

    @app.middleware("http")
    async def desktop_access(request: Request, call_next):
        presented = request.headers.get("x-mihp-desktop", "").encode("utf-8")
        if not secrets.compare_digest(presented, token.encode("ascii")):
            return JSONResponse({"detail": "desktop access required"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    manager = DesktopMcp(app)
    app.state.desktop_mcp = manager
    app.get(CONTROL)(manager.status)
    app.put(CONTROL)(manager.configure)
    app.post(CONTROL + "/keys")(manager.issue)
    app.delete(CONTROL + "/keys/{key_id}")(manager.revoke)
