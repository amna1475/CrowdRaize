# CrowdRaise Core API (Django + gunicorn). Build context: apps/core, plus the named contexts `schemas` = packages/schemas
# and `pocspec` = packages/poc-spec (docker buildx --build-context schemas=../../packages/schemas
# --build-context pocspec=../../packages/poc-spec, or compose `additional_contexts`).

# --- build: resolve and install locked runtime dependencies into /app/.venv ---
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
# The lock file points at ../../packages/poc-spec, so keep the repository layout under /src. --no-editable copies
# poc-spec into the venv, so the runtime stage needs only /app/.venv.
WORKDIR /src/apps/core
COPY --from=pocspec . /src/packages/poc-spec
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-editable

# --- runtime: venv + source only; files stay root-owned (read-only to the app user), process runs as uid 10001 ---
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    SCHEMAS_DIR=/app/schemas
# libmagic1: content-type sniffing for uploaded files (PLAT-F12).
RUN apt-get update && apt-get install -y --no-install-recommends libmagic1 \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY manage.py ./
COPY config ./config
COPY crowdraise ./crowdraise
# The curated knowledge base that `manage.py seed_kb` loads (MENT-F01).
COPY seed ./seed
# Core and workers load pitch, review and document schemas at runtime, not just the task registry.
COPY --from=schemas . /app/schemas
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
# Shell form so WEB_CONCURRENCY and WEB_THREADS can be set at run time; exec keeps gunicorn as PID 1 for signals.
# Threads matter: a streamed assistant question holds one while the AI service calls Core back for its tools.
CMD ["sh", "-c", "exec gunicorn config.wsgi -b 0.0.0.0:8000 -w ${WEB_CONCURRENCY:-3} -k gthread --threads ${WEB_THREADS:-8}"]
