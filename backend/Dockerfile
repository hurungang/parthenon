# Multi-stage backend image.
#
# The last stage is `dev`, so `docker build` (and docker-compose, which does
# not pass a target) keeps the current development behaviour. Production
# builds must use `--target prod`.

FROM python:3.11-slim AS base

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Single-image contract: one image serves control-center / agent-runtime /
# communication-hub through these two build arguments.
ARG APP_MODULE=app.main:app
ARG APP_PORT=8000
ENV APP_MODULE=${APP_MODULE} \
    APP_PORT=${APP_PORT} \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

FROM base AS prod

COPY . .
RUN pip install --no-cache-dir .

# Non-root: the EFS access point for certificate storage is provisioned with
# uid/gid 1000, so this user can write certs/ on the shared volume.
RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/certs /app/logs \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS "http://localhost:${APP_PORT}/health" || exit 1

CMD ["sh", "-c", "uvicorn ${APP_MODULE} --host 0.0.0.0 --port ${APP_PORT}"]

FROM base AS dev

RUN pip install --no-cache-dir -e ".[dev]"
COPY . .

EXPOSE 8000
CMD ["sh", "-c", "uvicorn ${APP_MODULE} --host 0.0.0.0 --port ${APP_PORT} --reload"]
