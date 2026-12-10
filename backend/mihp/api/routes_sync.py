"""Sync control endpoints.

Triggering a sync only enqueues jobs; the worker does the work. This keeps the
HTTP request fast and guarantees the API never blocks on the cloud.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..db import Database
from ..services.sync import DATA_TYPES, SyncEngine
from ..xiaomi.auth import AuthManager
from .deps import Principal, current_principal, get_auth, get_db, get_engine

router = APIRouter(prefix="/api/sync", tags=["sync"])


class SyncRequest(BaseModel):
    data_types: list[str] | None = Field(default=None, description="默认全部类型")
    mode: str = Field(default="incremental", pattern="^(incremental|backfill|full)$")
    start_date: str | None = None
    end_date: str | None = None


def active_user_id(auth: AuthManager = Depends(get_auth)) -> str | None:
    creds = auth.stored_credentials()
    return creds["user_id"] if creds else None


@router.post("")
def trigger(
    body: SyncRequest,
    engine: SyncEngine = Depends(get_engine),
    principal: Principal = Depends(current_principal),
    user_id: str | None = Depends(active_user_id),
) -> dict:
    principal.require("sync")
    if user_id is None:
        raise HTTPException(status_code=409, detail="尚未登录小米账号")
    try:
        job_ids = engine.enqueue(
            user_id,
            body.data_types,
            mode=body.mode,
            start_date=body.start_date,
            end_date=body.end_date,
            priority=10,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "status": "ok",
        "data": {
            "enqueued": job_ids,
            "data_types": body.data_types or list(DATA_TYPES),
            "mode": body.mode,
        },
        "meta": {"note": "任务已入队，实际同步由 worker 执行"},
    }


@router.get("/jobs")
def jobs(
    limit: int = 50,
    db: Database = Depends(get_db),
    _: Any = Depends(current_principal),
    user_id: str | None = Depends(active_user_id),
) -> dict:
    rows = db.list_jobs(limit=max(1, min(limit, 200)), user_id=user_id) if user_id is not None else []
    return {"status": "ok", "data": {"jobs": rows}}


@router.get("/jobs/{job_id}")
def job(
    job_id: str,
    db: Database = Depends(get_db),
    _: Any = Depends(current_principal),
    user_id: str | None = Depends(active_user_id),
) -> dict:
    detail = db.job_detail(job_id, user_id=user_id) if user_id is not None else None
    if detail is None:
        raise HTTPException(status_code=404, detail="job not found")
    return {"status": "ok", "data": detail}


@router.post("/jobs/{job_id}/retry")
def retry(
    job_id: str,
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
    user_id: str | None = Depends(active_user_id),
) -> dict:
    principal.require("sync")
    detail = db.job_detail(job_id, user_id=user_id) if user_id is not None else None
    if detail is None:
        raise HTTPException(status_code=404, detail="job not found")
    if not db.requeue_job(job_id, bump_priority=10):
        raise HTTPException(status_code=409, detail="任务不处于失败或阻塞状态")
    return {"status": "ok", "data": {"job_id": job_id, "status": "pending"}}


@router.post("/retry-failed")
def retry_failed(
    db: Database = Depends(get_db),
    principal: Principal = Depends(current_principal),
    user_id: str | None = Depends(active_user_id),
) -> dict:
    principal.require("sync")
    retried: list[str] = []
    rows = db.list_jobs(limit=200, user_id=user_id) if user_id is not None else []
    for job in rows:
        if job["status"] in ("error", "blocked") and db.requeue_job(job["id"], bump_priority=20):
            retried.append(job["id"])
    return {"status": "ok", "data": {"retried": retried}}
