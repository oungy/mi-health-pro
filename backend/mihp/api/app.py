"""FastAPI application assembly."""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..api import (
    routes_admin,
    routes_auth,
    routes_diagnostics,
    routes_health,
    routes_oauth,
    routes_sync,
)
from ..bootstrap import build_services
from ..config import Settings
from ..oauth import OAuthService
from ..services.query import QueryService

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, *, desktop_token: str | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    db, auth, client, engine = build_services(settings)
    db.init()
    query = QueryService(db, settings, auth)
    oauth = OAuthService(db, settings)
    admin_password = settings.resolve_admin_password()
    if not settings.admin_password:
        logger.info(
            "管理密码未配置，已自动生成到 %s（0600），可用于网页登录与 OAuth 授权",
            settings.admin_password_file,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            if desktop_token is not None:
                await stack.enter_async_context(app.state.desktop_mcp.lifespan())
            mcp = getattr(app.state, "mcp", None)
            manager = getattr(mcp, "session_manager", None) if mcp is not None else None
            if manager is not None and hasattr(manager, "run"):
                await stack.enter_async_context(manager.run())
            try:
                yield
            finally:
                await client.aclose()
                await auth.aclose()

    app = FastAPI(
        title="Mi Health Pro",
        version=__version__,
        description=(
            "本地优先的小米运动健康数据中心。REST 与 MCP 共享同一查询层；"
            "数据来自 https://hlth.io.mi.com，不做任何模拟。"
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.auth = auth
    app.state.client = client
    app.state.engine = engine
    app.state.query = query
    app.state.oauth = oauth
    app.state.admin_password = admin_password
    app.state.qr_sessions = {}

    origins = settings.cors_origins or [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    allowed = settings.allowed_host_list

    @app.middleware("http")
    async def host_guard(request: Request, call_next):
        # The SPA catch-all only serves GET, so a POST to "/mcp" would otherwise
        # be reported as 405 before the mount is considered. Normalise first.
        if request.scope.get("path") == "/mcp":
            request.scope["path"] = "/mcp/"
            request.scope["raw_path"] = b"/mcp/"
        if "*" not in allowed:
            host = (request.headers.get("host") or "").split(":")[0].lower()
            if host and host not in allowed:
                return JSONResponse({"detail": "host not allowed"}, status_code=400)
        return await call_next(request)

    app.include_router(routes_health.router)
    app.include_router(routes_sync.router)
    app.include_router(routes_auth.router)
    app.include_router(routes_admin.router)
    app.include_router(routes_diagnostics.router)
    app.include_router(routes_oauth.router)

    @app.get("/api/health", tags=["ops"])
    def liveness() -> dict:
        return {"status": "ok"}

    # --- MCP (Streamable HTTP) -------------------------------------------
    if desktop_token is not None:
        from ..desktop_mcp import install_desktop_access

        install_desktop_access(app, desktop_token)
    else:
        try:
            from ..mcp_context import McpAuthMiddleware
            from ..mcp_server import build_mcp, mcp_asgi

            mcp = build_mcp(query, settings, db, engine)
            app.state.mcp = mcp
            app.mount("/mcp", McpAuthMiddleware(mcp_asgi(mcp), settings, db, oauth))
            logger.info("MCP mounted at /mcp")
        except Exception:  # noqa: BLE001 - MCP must not take the API down
            logger.exception("MCP mount failed")

    # --- built frontend ----------------------------------------------------
    dist = settings.frontend_dist
    if dist and Path(dist).is_dir() and (Path(dist) / "index.html").exists():
        assets = Path(dist) / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        # The logo is the only public file outside Vite's assets directory.
        # Client-side routes always render the same entry point.
        logo = Path(dist) / "logo.png"
        if logo.is_file():
            @app.get("/logo.png", include_in_schema=False)
            def app_logo():
                return FileResponse(logo)

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            return FileResponse(Path(dist) / "index.html")

    return app
