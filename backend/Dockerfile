FROM python:3.12.16-slim-bookworm AS dependencies

WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
COPY app ./app
COPY scripts ./scripts
COPY alembic.ini .
COPY migrations ./migrations
RUN install -d -o 10001 -g 10001 -m 0700 /app/backups
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--ws", "websockets", "--ws-max-size", "4096", "--ws-ping-interval", "20", "--ws-ping-timeout", "15", "--no-proxy-headers", "--timeout-keep-alive", "5", "--limit-concurrency", "200", "--limit-max-requests", "5000", "--backlog", "512", "--no-access-log"]
