"""Settings and API-key management."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..db import Database
from ..security import issue_api_key
from ..services.scheduler import (
    AUTO_SYNC_SETTING,
    INTERVAL_SETTING,
    auto_sync_enabled,
    configured_interval,
)
from .deps import Principal, current_principal, get_db

router = APIRouter(prefix="/api", tags=["admin"])


class SettingsUpdate(BaseModel):
    sync_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    auto_sync_enabled: bool | None = None


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = Field(default_factory=lambda: ["read"])
    write: bool = False


def _normalize_scopes(values: list[str], write: bool) -> str:
    allowed = {scope for scope in values if scope in ("read", "sync", "admin")}
    if not allowed:
        allowed = {"read"}
    if write:
        allowed |= {"read", "sync"}
    return ",".join(sorted(allowed))


@router.get("/settings")
def read_settings(
    request: Request,
    db: Database = Depends(get_db),
    _: Any = Depends(current_principal),
) -> dict:
    settings = request.app.state.settings
    return {
        "status": "ok",
        "data": {
            "sync_interval_minutes": configured_interval(settings, db),
            "min_interval_minutes": settings.min_interval_minutes,
            "auto_sync_enabled": auto_sync_enabled(db),
            "timezone": settings.timezone,
            "region": settings.region,
            "require_auth": settings.require_auth,
            "backfill_days": settings.backfill_days,
            "chunk_days": settings.chunk_days,
            "stale_minutes": settings.stale_minutes,
            "mcp_path": "/mcp",
            "api_base": "/api",
        },
        "meta": {"source": "local_config"},
    }


@router.put("/settings")
def write_settings(
    payload: SettingsUpdate,
    request: Request,
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    if payload.sync_interval_minutes is not None:
        db.set_setting(INTERVAL_SETTING, str(payload.sync_interval_minutes))
    if payload.auto_sync_enabled is not None:
        db.set_setting(AUTO_SYNC_SETTING, "1" if payload.auto_sync_enabled else "0")
    return read_settings(request, db, principal)


@router.get("/keys")
def list_keys(
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    return {"status": "ok", "data": {"keys": db.list_api_keys()}}


@router.post("/keys")
def create_key(
    payload: KeyCreate,
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    issued = issue_api_key()
    scopes = _normalize_scopes(payload.scopes, payload.write)
    key_id = db.add_api_key(payload.name.strip(), issued.prefix, issued.digest, scopes)
    return {
        "status": "ok",
        "data": {
            "id": key_id,
            "name": payload.name,
            "prefix": issued.prefix,
            "scopes": scopes.split(","),
            # Shown once; only the hash is stored.
            "key": issued.plaintext,
        },
        "meta": {"note": "请立即复制保存，服务端只保存哈希"},
    }


@router.delete("/keys/{key_id}")
def delete_key(
    key_id: str,
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
) -> dict:
    principal.require("admin")
    if not db.delete_api_key(key_id):
        raise HTTPException(status_code=404, detail="key not found")
    return {"status": "ok", "data": {"deleted": key_id}}
