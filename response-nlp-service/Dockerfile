# syntax=docker/dockerfile:1

# --- builder ---------------------------------------------------------------
# Wheels are built here and only the resulting virtualenv is copied forward, so
# no compiler or build header ends up in the runtime image.
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copied alone so the layer caches on requirements.txt, not on source edits.
COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt


# --- runtime ---------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH"

# libpq5 is the runtime shared library; the -dev package stays in the builder.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/*

# Non-root. A container that cannot write to its own filesystem cannot be
# turned into a persistent foothold by an RCE in a dependency.
RUN groupadd --system --gid 1001 app \
 && useradd --system --uid 1001 --gid app --create-home app

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app

USER app

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8001/health || exit 1

# Single worker in-container; scale with replicas, not with --workers, so the
# orchestrator can see and schedule each process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
