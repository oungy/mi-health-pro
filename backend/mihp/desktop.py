"""Frozen Windows desktop entry point. Existing Web and Docker entry points are separate."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import secrets
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from threading import Thread

import uvicorn
from fastapi import Request
from fastapi.responses import JSONResponse

from .api.app import create_app
from .bootstrap import build_services
from .config import Settings
from .desktop_import import import_directory, recover_import
from .services.scheduler import Worker

logger = logging.getLogger(__name__)


def _report(event: str, **details: object) -> None:
    print(json.dumps({"event": event, **details}), flush=True)


def _watch_parent(loop: asyncio.AbstractEventLoop, on_close: Callable[[], None]) -> None:
    # The parent owns the write end. An orderly shutdown and a crashed parent both produce EOF.
    def watch() -> None:
        with contextlib.suppress(OSError):
            sys.stdin.buffer.read(1)
        with contextlib.suppress(RuntimeError):  # event loop already closed
            loop.call_soon_threadsafe(on_close)

    Thread(target=watch, daemon=True).start()


async def _serve(settings: Settings, secret: str) -> None:
    dist = settings.frontend_dist
    if dist is None or not (dist / "index.html").is_file():
        raise RuntimeError("找不到内置的前端页面。请重新安装或完整解压应用。")
    recover_import(settings.data_dir)
    app = create_app(settings)

    @app.middleware("http")
    async def desktop_access(request: Request, call_next):
        presented = request.headers.get("x-mihp-desktop", "").encode("utf-8")
        if not secrets.compare_digest(presented, secret.encode("ascii")):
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

    config = uvicorn.Config(
        app, host="127.0.0.1", loop="asyncio", http="h11", ws="none", lifespan="on",
        proxy_headers=False, access_log=False, log_config=None, timeout_graceful_shutdown=3,
    )
    server = uvicorn.Server(config)

    def stop() -> None:
        server.should_exit = True

    with socket.socket() as listener:
        if sys.platform == "win32":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        _watch_parent(asyncio.get_running_loop(), stop)
        _report("api-bound", port=listener.getsockname()[1])
        await server.serve(sockets=[listener])


async def _work(settings: Settings) -> None:
    db, auth, client, engine = build_services(settings)
    worker = Worker(settings, db, auth, client, engine)
    try:
        db.init()
        task = asyncio.create_task(worker.run_forever(lambda: _report("worker-ready")))
        _watch_parent(asyncio.get_running_loop(), task.cancel)
        with contextlib.suppress(asyncio.CancelledError):
            await task
    finally:
        await worker.aclose()
        db.close()


def main() -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("api", "worker", "import"))
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--frontend-dist", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    data_dir = args.data_dir.resolve()
    try:
        if args.mode == "import":
            if args.source is None:
                parser.error("--source is required for import")
            backup = import_directory(args.source, data_dir)
            _report("imported", backup=str(backup) if backup else None)
            return 0

        settings = Settings.from_env(
            data_dir=data_dir, db_path=data_dir / "mihp.db", master_key=None,
            host="127.0.0.1", allowed_hosts=["127.0.0.1"],
            frontend_dist=args.frontend_dist, require_auth=False,
            admin_password=secrets.token_urlsafe(32),
        )
        if args.mode == "api":
            secret = os.environ["MIHP_DESKTOP_TOKEN"]
            if len(secret) < 32 or not secret.isascii():
                raise ValueError("桌面访问密钥无效。")
            asyncio.run(_serve(settings, secret))
        else:
            asyncio.run(_work(settings))
    except Exception as exc:
        logger.exception("desktop %s failed", args.mode)
        _report("error", message=str(exc) or type(exc).__name__)
        return 1
    return 0
