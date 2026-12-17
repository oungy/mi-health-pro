"""Account login endpoints (QR scan, logout, status) and the web password gate."""

from __future__ import annotations

import secrets
import time
from hmac import compare_digest
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from .. import session as session_mod
from ..xiaomi.auth import QR_SCAN_HINT, AuthManager, MiAuthenticationError
from .deps import Principal, current_principal, get_auth

router = APIRouter(prefix="/api/auth", tags=["auth"])

LOGIN_WINDOW_SECONDS = 600.0
LOGIN_MAX_FAILURES = 5
_login_failures: dict[str, list[float]] = {}


def _client_ip(request: Request) -> str:
    forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def _too_many(ip: str) -> bool:
    now = time.monotonic()
    recent = [stamp for stamp in _login_failures.get(ip, []) if now - stamp < LOGIN_WINDOW_SECONDS]
    _login_failures[ip] = recent
    return len(recent) >= LOGIN_MAX_FAILURES


def _record_failure(ip: str) -> None:
    _login_failures.setdefault(ip, []).append(time.monotonic())


class LoginRequest(BaseModel):
    password: str


@router.get("/session")
def session_status(request: Request) -> dict:
    """Whether this browser may use the app. Also tells the SPA which mode it is in."""
    settings = request.app.state.settings
    if not settings.require_auth:
        return {"status": "ok", "data": {"authenticated": True, "mode": "open"}}
    token = request.cookies.get(session_mod.COOKIE_NAME)
    authenticated = session_mod.verify(
        request.app.state.db, token, session_mod.fingerprint(request.app.state.admin_password or "")
    )
    return {
        "status": "ok",
        "data": {"authenticated": authenticated, "mode": "password"},
    }


@router.post("/session")
def session_login(body: LoginRequest, request: Request, response: Response) -> dict:
    expected = request.app.state.admin_password
    if not expected:
        raise HTTPException(status_code=503, detail="尚未配置管理密码")
    ip = _client_ip(request)
    if _too_many(ip):
        raise HTTPException(status_code=429, detail="尝试次数过多，请稍后再试")
    if not compare_digest(body.password or "", expected):
        _record_failure(ip)
        raise HTTPException(status_code=401, detail="密码不正确")

    token = session_mod.issue(request.app.state.db, session_mod.fingerprint(expected))
    response.set_cookie(
        key=session_mod.COOKIE_NAME,
        value=token,
        max_age=int(session_mod.SESSION_TTL.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=session_mod.cookie_secure(request),
        path="/",
    )
    _login_failures.pop(ip, None)
    return {"status": "ok", "data": {"authenticated": True}}


@router.delete("/session")
def session_logout(request: Request, response: Response) -> dict:
    response.delete_cookie(session_mod.COOKIE_NAME, path="/")
    return {"status": "ok", "data": {"authenticated": False}}


def _sessions(request: Request) -> dict[str, dict]:
    if not hasattr(request.app.state, "qr_sessions"):
        request.app.state.qr_sessions = {}
    return request.app.state.qr_sessions


@router.get("/status")
def auth_status(
    auth: AuthManager = Depends(get_auth),
    _: Any = Depends(current_principal),
) -> dict:
    return {"status": "ok", "data": auth.status()}


@router.post("/qr/start")
async def qr_start(
    request: Request,
    auth: AuthManager = Depends(get_auth),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    try:
        started = await auth.start_qr()
    except MiAuthenticationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    token = secrets.token_urlsafe(24)
    _sessions(request)[token] = {
        "lp": started["lp"],
        "login_url": started["login_url"],
        "created_at": time.time(),
        "expires_in": started["expires_in"],
        "status": "waiting",
        "error": None,
    }
    return {
        "status": "ok",
        "data": {
            "token": token,
            "login_url": started["login_url"],
            "expires_in": started["expires_in"],
            "hint": started.get("tips") or QR_SCAN_HINT,
        },
    }


@router.get("/qr/poll")
async def qr_poll(
    token: str,
    request: Request,
    auth: AuthManager = Depends(get_auth),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    sessions = _sessions(request)
    session = sessions.get(token)
    if session is None:
        raise HTTPException(status_code=404, detail="unknown login session")
    if session["status"] in ("confirmed", "error", "expired"):
        return {
            "status": "ok",
            "data": {
                "state": session["status"],
                "error": session.get("error"),
            },
        }
    if time.time() - session["created_at"] > session["expires_in"]:
        session["status"] = "expired"
        return {"status": "ok", "data": {"state": "expired"}}

    try:
        polled = await auth.poll_qr(session["lp"])
    except MiAuthenticationError as exc:
        session["status"] = "error"
        session["error"] = str(exc)
        return {"status": "ok", "data": {"state": "error", "error": str(exc)}}

    if polled.get("status") != "confirmed":
        return {"status": "ok", "data": {"state": "waiting"}}

    try:
        await auth.complete_qr(polled["user_id"], polled["pass_token"])
    except MiAuthenticationError as exc:
        session["status"] = "error"
        session["error"] = str(exc)
        return {"status": "ok", "data": {"state": "error", "error": str(exc)}}

    session["status"] = "confirmed"
    session["error"] = None
    return {
        "status": "ok",
        "data": {"state": "confirmed", "user_id_masked": auth.status()["user_id_masked"]},
    }


@router.post("/logout")
def logout(
    request: Request,
    auth: AuthManager = Depends(get_auth),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    auth.forget()
    _sessions(request).clear()
    return {"status": "ok", "data": {"connected": False}}
