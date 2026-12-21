# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependency layer first: changes to source do not invalidate it.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups --no-install-project

COPY README.md ./
COPY src ./src
COPY artifacts ./artifacts
RUN uv sync --frozen --no-default-groups


# Jobs (the feature writer, the ingester, the promotion job): core plus the offline and
# sync groups, no training libraries.
# Build with --target jobs; the default target is the serving image below.
FROM python:3.12-slim AS jobs

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups --group offline --group sync --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-default-groups --group offline --group sync \
    && useradd --create-home --uid 10001 app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER app
CMD ["python", "-m", "ranker.ingestion.features", "--help"]


# Artifact sync: core plus boto3, pulling published artifacts into a shared directory.
# Build with --target sync; runs as an init container and a sidecar next to the API.
FROM python:3.12-slim AS sync

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups --group sync --no-install-project
COPY README.md ./
COPY src ./src
RUN uv sync --frozen --no-default-groups --group sync \
    && useradd --create-home --uid 10001 app \
    && mkdir -p /srv/artifacts && chown app:app /srv/artifacts

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER app
EXPOSE 9100
CMD ["python", "-m", "ranker.sync.pull"]


FROM python:3.12-slim AS runtime

# LightGBM links against the GNU OpenMP runtime.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app

WORKDIR /app
COPY --from=builder --chown=app:app /app /app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    RANKER_ALLOW_MISSING_ARTIFACT=false

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"

CMD ["uvicorn", "ranker.serving.app:app", "--host", "0.0.0.0", "--port", "8000"]
