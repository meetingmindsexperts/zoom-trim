"""Admin UI routes: OIDC login, job list, job detail, retry/delete, logs."""

from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import redis
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from app.auth import oidc
from app.auth.rbac import Action, current_principal, require
from app.config import settings
from app.db.session import session_scope
from app.lib.errors import FetchBatchError
from app.logging_config import LOG_STREAM_KEY, get_logger
from app.models.job import Job
from app.services.fetch_batch import fetch_and_enqueue

router = APIRouter()
log = get_logger(__name__)

templates = Jinja2Templates(directory=str(Path(__file__).parent.parent / "ui" / "templates"))


@router.get("/login")
async def login(request: Request) -> RedirectResponse:
    if settings.dev_auth_bypass:
        # No OIDC configured — skip login entirely.
        return RedirectResponse("/admin/jobs")
    return await oidc.login_redirect(request)


@router.get("/auth/callback")
async def auth_callback(request: Request) -> RedirectResponse:
    if settings.dev_auth_bypass:
        return RedirectResponse("/admin/jobs")
    claims = await oidc.handle_callback(request)
    roles = oidc.roles_from_claims(claims)
    if not roles:
        log.warning("oidc.no_roles", email=claims.get("email"))
    request.session["principal"] = {
        "email": claims.get("email") or claims.get("preferred_username"),
        "name": claims.get("name"),
        "oid": claims.get("oid"),
        "roles": [r.value for r in roles],
    }
    return RedirectResponse("/admin/jobs")


@router.get("/logout")
def logout(request: Request) -> RedirectResponse:
    request.session.pop("principal", None)
    return RedirectResponse("/admin/login")


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(
    request: Request,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_LIST)),
    flash: str | None = None,
    flash_kind: str | None = None,
) -> HTMLResponse:
    with session_scope() as s:
        rows = s.scalars(select(Job).order_by(Job.created_at.desc()).limit(100)).all()
    return templates.TemplateResponse(
        request,
        "jobs_list.html",
        {
            "jobs": rows,
            "principal": current_principal(request),
            "flash": flash,
            "flash_kind": flash_kind or "info",
        },
    )


def _enqueue_pipeline(job_id: uuid.UUID) -> None:
    from rq import Queue

    from app.workers.runner import QUEUE_NAME

    conn = redis.Redis.from_url(settings.redis_url.get_secret_value())
    q = Queue(QUEUE_NAME, connection=conn)
    q.enqueue("app.workers.pipeline.run_pipeline", str(job_id), job_timeout=7200)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    request: Request,
    job_id: uuid.UUID,
    _: dict[str, object] = Depends(require(Action.RETRY_JOB)),
) -> RedirectResponse:
    """Mark a non-terminal job as cancelled.

    Pending jobs vanish from the queue immediately. In-flight jobs see the
    status change at their next state-transition checkpoint — the worker
    UPDATEs are guarded by `WHERE status = <expected_previous>`, so once
    the row is `failed`, any further write becomes a no-op.
    """
    principal = current_principal(request)
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        prior = job.status
        if prior in ("succeeded", "failed", "skipped_empty", "failed_orphaned"):
            log.info("admin.cancel.noop", job_id=str(job_id), status=prior)
            return RedirectResponse(
                f"/admin/jobs/{job_id}?flash=Already+terminal+({prior})&flash_kind=info",
                status_code=303,
            )
        job.status = "failed"
        job.error_code = "cancelled_by_operator"
        job.error_detail = f"Cancelled by {principal.get('email')} from status={prior}"
    log.warning(
        "admin.cancel.applied",
        job_id=str(job_id),
        principal=principal.get("email"),
        prior_status=prior,
    )
    return RedirectResponse(
        f"/admin/jobs/{job_id}?flash=Job+cancelled+(was+{prior})&flash_kind=success",
        status_code=303,
    )


@router.post("/jobs/{job_id}/retry")
def retry_job(
    request: Request,
    job_id: uuid.UUID,
    _: dict[str, object] = Depends(require(Action.RETRY_JOB)),
) -> RedirectResponse:
    """Reset a failed job and re-enqueue it.

    Preserves the original recording_uuid + source_event so the new run
    picks up exactly where the failure happened (resumable download will
    short-circuit if the scratch file is already complete).
    """
    principal = current_principal(request)
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        if job.status not in ("failed", "failed_orphaned"):
            return RedirectResponse(
                f"/admin/jobs/{job_id}?flash=Only+failed+jobs+can+be+retried&flash_kind=error",
                status_code=303,
            )
        job.status = "pending"
        job.error_code = None
        job.error_detail = None
        job.attempts = 0
        job.last_heartbeat = None
    _enqueue_pipeline(job_id)
    log.info(
        "admin.retry.enqueued", job_id=str(job_id), principal=principal.get("email")
    )
    return RedirectResponse(
        f"/admin/jobs/{job_id}?flash=Job+re-enqueued&flash_kind=success",
        status_code=303,
    )


@router.post("/trigger")
def trigger_fetch(
    request: Request,
    from_date: date = Form(...),
    to_date: date = Form(...),
    user_id: str = Form("me"),
    _: dict[str, object] = Depends(require(Action.RETRY_JOB)),
) -> RedirectResponse:
    """Admin form handler — same logic as POST /jobs/fetch but session-gated."""
    principal = current_principal(request)
    log.info(
        "admin.trigger.invoked",
        principal=principal.get("email"),
        from_date=str(from_date),
        to_date=str(to_date),
        user_id=user_id,
    )
    try:
        if to_date < from_date:
            raise FetchBatchError("to_date_before_from_date")
        if (to_date - from_date).days > 31:
            raise FetchBatchError("range_too_wide_max_31_days")
        result = fetch_and_enqueue(from_date, to_date, user_id)
    except FetchBatchError as e:
        log.warning("admin.trigger.invalid", reason=str(e))
        return RedirectResponse(
            f"/admin/jobs?flash=Fetch+rejected:+{e}&flash_kind=error",
            status_code=303,
        )
    except Exception as e:
        log.error("admin.trigger.error", error=repr(e))
        return RedirectResponse(
            f"/admin/jobs?flash=Fetch+failed:+{type(e).__name__}&flash_kind=error",
            status_code=303,
        )
    msg = (
        f"Fetched+{from_date}..{to_date}:+enqueued+{result.enqueued},+"
        f"skipped_duplicate+{result.skipped_duplicate},+skipped_no_video+{result.skipped_no_video}"
    )
    return RedirectResponse(f"/admin/jobs?flash={msg}&flash_kind=success", status_code=303)


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(
    request: Request,
    job_id: uuid.UUID,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_DETAIL)),
    flash: str | None = None,
    flash_kind: str | None = None,
) -> HTMLResponse:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
    return templates.TemplateResponse(
        request,
        "job_detail.html",
        {
            "job": job,
            "principal": current_principal(request),
            "flash": flash,
            "flash_kind": flash_kind or "info",
        },
    )


_LEVELS = ("debug", "info", "warning", "error", "critical")


def _read_log_entries(min_level: str, query: str | None, limit: int) -> list[dict[str, Any]]:
    """Read most recent entries from the Redis log stream, newest first."""
    try:
        r = redis.Redis.from_url(settings.redis_url.get_secret_value())
        raw = r.xrevrange(LOG_STREAM_KEY, count=limit * 4)  # over-fetch for filter
    except Exception:
        return []

    min_idx = _LEVELS.index(min_level) if min_level in _LEVELS else 0
    out: list[dict[str, Any]] = []
    for stream_id, fields in raw:
        try:
            data = json.loads(fields[b"json"])
        except Exception:
            continue
        level = (data.get("level") or "info").lower()
        if level in _LEVELS and _LEVELS.index(level) < min_idx:
            continue
        if query and query.lower() not in json.dumps(data, default=str).lower():
            continue
        data["_id"] = stream_id.decode() if isinstance(stream_id, bytes) else str(stream_id)
        out.append(data)
        if len(out) >= limit:
            break
    return out


@router.get("/pipeline", response_class=HTMLResponse)
def pipeline_page(
    request: Request,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_LIST)),
) -> HTMLResponse:
    # Surface live in-flight jobs so the diagram isn't just abstract — each
    # stage card shows which job is currently in that state, if any.
    with session_scope() as s:
        live = s.scalars(
            select(Job).where(Job.status.in_(["pending", "downloading", "trimming", "finalizing"]))
        ).all()
        recent = s.scalars(
            select(Job).where(Job.status.in_(["succeeded", "failed"])).order_by(Job.updated_at.desc()).limit(3)
        ).all()
    by_status: dict[str, list[Job]] = {}
    for j in live:
        by_status.setdefault(j.status, []).append(j)
    return templates.TemplateResponse(
        request,
        "pipeline.html",
        {
            "principal": current_principal(request),
            "by_status": by_status,
            "recent": recent,
        },
    )


@router.get("/docker", response_class=HTMLResponse)
def docker_page(
    request: Request,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_LIST)),
) -> HTMLResponse:
    return templates.TemplateResponse(
        request, "docker.html", {"principal": current_principal(request)}
    )


@router.get("/logs", response_class=HTMLResponse)
def logs_page(
    request: Request,
    level: str = "info",
    q: str | None = None,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_LIST)),
) -> HTMLResponse:
    entries = _read_log_entries(level.lower(), q, limit=200)
    return templates.TemplateResponse(
        request,
        "logs.html",
        {
            "entries": entries,
            "principal": current_principal(request),
            "level": level.lower(),
            "query": q or "",
            "levels": _LEVELS,
        },
    )
