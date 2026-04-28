"""Liveness and readiness."""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import text

from app.db.session import engine
from app.logging_config import get_logger

router = APIRouter(tags=["health"])
log = get_logger(__name__)


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> dict[str, str]:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        log.error("readyz.db_failed", error=str(e))
        return {"status": "degraded", "db": "unreachable"}
    return {"status": "ready"}
