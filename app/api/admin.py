"""Admin UI routes: OIDC login, job list, job detail, retry/delete."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from app.auth import oidc
from app.auth.rbac import Action, current_principal, require
from app.config import settings
from app.db.session import session_scope
from app.logging_config import get_logger
from app.models.job import Job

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
) -> HTMLResponse:
    with session_scope() as s:
        rows = s.scalars(select(Job).order_by(Job.created_at.desc()).limit(100)).all()
    return templates.TemplateResponse(
        request, "jobs_list.html", {"jobs": rows, "principal": current_principal(request)}
    )


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_detail(
    request: Request,
    job_id: uuid.UUID,
    _: dict[str, object] = Depends(require(Action.VIEW_JOB_DETAIL)),
) -> HTMLResponse:
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
    return templates.TemplateResponse(
        request, "job_detail.html", {"job": job, "principal": current_principal(request)}
    )
