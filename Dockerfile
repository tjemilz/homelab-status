# syntax=docker/dockerfile:1.7

FROM python:3.12.8-alpine3.21 AS builder

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY app/pyproject.toml /build/pyproject.toml
COPY app/src /build/src

RUN pip install --no-cache-dir --upgrade pip==25.0.1 && \
    pip install --no-cache-dir .

FROM python:3.12.8-alpine3.21 AS runtime

LABEL org.opencontainers.image.title="homelab-status" \
      org.opencontainers.image.description="Lightweight HTTP availability monitor for homelab services" \
      org.opencontainers.image.source="https://github.com/OWNER/homelab-status"

RUN apk upgrade --no-cache && \
    apk add --no-cache curl && \
    addgroup -g 10001 -S appgroup && \
    adduser -u 10001 -S -G appgroup -h /app appuser && \
    mkdir -p /app /data /config && \
    chown -R 10001:10001 /app /data /config

COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 app/src /app/src

WORKDIR /app

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TARGETS_FILE=/config/targets.yaml \
    DB_PATH=/data/status.db \
    CHECK_INTERVAL_SECONDS=60 \
    CHECK_TIMEOUT_SECONDS=5.0 \
    RETENTION_DAYS=7

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -fsS http://localhost:8000/healthz || exit 1

CMD ["uvicorn", "src.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-access-log", "--log-level", "warning"]
