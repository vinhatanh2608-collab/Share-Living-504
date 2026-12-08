import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

import test_api  # Initialize development settings.
from app import main
from app.core.config import settings


@pytest.fixture
def probes(monkeypatch):
    sql = SimpleNamespace(scalar=AsyncMock(return_value=1),
                          scalars=AsyncMock(return_value=list(main.migration_heads())))

    @asynccontextmanager
    async def session():
        yield sql

    redis = AsyncMock(return_value=True)
    mongo = AsyncMock(return_value={"ok": 1})
    storage = Mock()
    monkeypatch.setattr(main, "storage_client", lambda _: storage)

    def build(**overrides):
        app = main.create_app(config=settings().model_copy(update=overrides))
        app.state.resources = SimpleNamespace(sql=session, mongo=SimpleNamespace(command=mongo))
        app.state.cache = SimpleNamespace(call=redis)
        return TestClient(app)

    return build, {"mysql": sql.scalar, "alembic": sql.scalars, "redis": redis,
                   "mongo": mongo, "s3": storage.head_bucket}


@pytest.mark.parametrize("dependency", ["mysql", "redis", "s3", "alembic", "mongo"])
def test_readiness_failure_isolated_from_liveness(probes, dependency):
    build, operations = probes
    operations[dependency].side_effect = OSError("private-connection-detail")
    client = build()
    assert client.get("/health/live").json() == {"status": "ok"}
    for operation in operations.values():
        operation.assert_not_called()
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "services": {
        name: {"status": "down" if name == dependency else "ok"} for name in operations}}


def test_readiness_rejects_stale_revision_and_allows_unconfigured_mongo(probes):
    build, operations = probes
    client = build(mongo_url="")
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["services"]["mongo"] == {"status": "disabled"}
    operations["mongo"].assert_not_called()
    operations["alembic"].return_value = ["stale"]
    assert client.get("/api/v1/health").status_code == 503


def test_readiness_times_out_s3(probes, monkeypatch):
    build, _ = probes

    async def stalled(_):
        await asyncio.sleep(30)

    monkeypatch.setattr(main, "storage_call", stalled)
    response = build().get("/health/ready")
    assert response.status_code == 503
    assert response.json()["services"]["s3"] == {"status": "timeout"}


def test_loopback_liveness_with_https_required():
    app = main.create_app(config=settings().model_copy(update={"force_https": True}))
    client = TestClient(app, client=("127.0.0.1", 12345))
    assert client.get("/health/live").status_code == 200
    assert client.get("/health/ready").status_code == 400
