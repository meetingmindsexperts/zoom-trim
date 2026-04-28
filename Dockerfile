# syntax=docker/dockerfile:1.7
# Pinned by digest in CI; tag here for local dev.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        ca-certificates \
        tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# --- deps stage --------------------------------------------------------------
FROM base AS deps
COPY pyproject.toml requirements.lock ./
RUN pip install -r requirements.lock \
 && pip install --no-deps auto-editor==25.3.1 \
 && pip install "numpy==2.0.2"
# auto-editor's pip metadata declares a `pyav` dependency, but `pyav` is not a
# PyPI package — the real package is `av`. We install av==13.1.0 via the lock
# file (which has aarch64 wheels), then auto-editor --no-deps. Both import as
# the `av` Python module at runtime, so auto-editor's `import av` works.
# numpy is a real auto-editor runtime dep (imports float64) but gets skipped
# by --no-deps, so we install it explicitly. 2.0.2 has wheels for both archs
# and works with av 13.1.0.
# Bumping auto-editor requires re-checking that av and numpy versions still
# have wheels for both linux/amd64 and linux/aarch64 — see
# ops/runbooks/auto-editor-upgrade.md.

# --- runtime -----------------------------------------------------------------
FROM deps AS runtime

# Non-root user. Scratch dir owned by it; mounted as encrypted volume in prod.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /var/lib/zoom-trim/scratch \
    && chown -R appuser:appuser /var/lib/zoom-trim

COPY --chown=appuser:appuser app/ ./app/
COPY --chown=appuser:appuser alembic.ini ./

USER appuser

EXPOSE 8080

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
