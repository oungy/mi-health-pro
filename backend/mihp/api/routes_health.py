"""Read-only health endpoints. Thin wrappers over QueryService."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..services.query import QueryService
from .deps import current_principal, get_query

router = APIRouter(prefix="/api", tags=["health"])


def _guard(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    try:
        from datetime import date

        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{name} must be YYYY-MM-DD") from exc


@router.get("/status")
def status(
    include_counts: bool = Query(default=True, description="Include historical row counts per type"),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.status(include_counts=include_counts)


@router.get("/account")
def account(
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.account()


@router.get("/coverage")
def coverage(
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.coverage()


@router.get("/overview")
def overview(
    date: str | None = Query(default=None, description="YYYY-MM-DD, defaults to today"),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.overview(_guard(date, "date"))


@router.get("/daily")
def daily(
    start: str | None = None,
    end: str | None = None,
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.daily(_guard(start, "start"), _guard(end, "end"))


@router.get("/heart-rate")
def heart_rate(
    start: str | None = None,
    end: str | None = None,
    sample_type: str | None = Query(default=None, pattern="^(resting|active|passive|workout)$"),
    limit: int | None = Query(default=None, ge=1, le=20000),
    sampling: Literal["latest", "range"] = "latest",
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.heart_rate(_guard(start, "start"), _guard(end, "end"), sample_type, limit, sampling)


@router.get("/sleep")
def sleep(
    start: str | None = None,
    end: str | None = None,
    include_naps: bool = True,
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.sleep(_guard(start, "start"), _guard(end, "end"), include_naps)


@router.get("/spo2")
def spo2(
    start: str | None = None,
    end: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=20000),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.spo2(_guard(start, "start"), _guard(end, "end"), limit)


@router.get("/stress")
def stress(
    start: str | None = None,
    end: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=20000),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.stress(_guard(start, "start"), _guard(end, "end"), limit)


@router.get("/workouts")
def workouts(
    start: str | None = None,
    end: str | None = None,
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.workouts(_guard(start, "start"), _guard(end, "end"))


@router.get("/workouts/{workout_id}")
def workout(
    workout_id: str,
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    result = query.workout(workout_id)
    if result is None:
        raise HTTPException(status_code=404, detail="workout not found")
    return result


@router.get("/body")
def body(
    start: str | None = None,
    end: str | None = None,
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    return query.body(_guard(start, "start"), _guard(end, "end"))


@router.get("/calendar")
def calendar(
    month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    try:
        return query.calendar(month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="month must be a valid YYYY-MM") from exc


@router.get("/trends")
def trends(
    metric: str = Query(..., description="steps | distance_km | active_kcal | sleep_minutes | ..."),
    start: str | None = None,
    end: str | None = None,
    granularity: str = Query(default="day", pattern="^(day|week|month)$"),
    query: QueryService = Depends(get_query),
    _: Any = Depends(current_principal),
) -> dict:
    try:
        return query.trends(metric, _guard(start, "start"), _guard(end, "end"), granularity)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
