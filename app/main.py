"""FastAPI entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import JSONResponse
from starlette.requests import Request

from app import __version__
from app.api import admin, health, jobs, webhooks
from app.config import settings
from app.lib.errors import AuthError, ForbiddenError, PipelineError
from app.logging_config import configure_logging, get_logger
from app.utils.correlation import CorrelationIdMiddleware

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    log.info("app.startup", version=__version__, env=settings.app_env.value)
    yield
    log.info("app.shutdown")


app = FastAPI(
    title="Zoom Trim & Archive Pipeline",
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if not settings.is_production else None,
    redoc_url=None,
)

app.add_middleware(CorrelationIdMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.session_secret_key.get_secret_value(),
    https_only=settings.is_production,
    same_site="lax",
    max_age=8 * 3600,
)

app.include_router(health.router)
app.include_router(webhooks.router, prefix="/webhooks", tags=["webhooks"])
app.include_router(jobs.router, prefix="/jobs", tags=["jobs"])
app.include_router(admin.router, prefix="/admin", tags=["admin"])


@app.exception_handler(AuthError)
async def auth_error_handler(_: Request, exc: AuthError) -> JSONResponse:
    status = 403 if isinstance(exc, ForbiddenError) else 401
    return JSONResponse(status_code=status, content={"error": exc.code})


@app.exception_handler(PipelineError)
async def pipeline_error_handler(_: Request, exc: PipelineError) -> JSONResponse:
    log.error("pipeline.error", code=exc.code, detail=str(exc))
    return JSONResponse(status_code=400, content={"error": exc.code})
