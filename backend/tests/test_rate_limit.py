import pytest
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import test_api
from test_living import client, account
from app.core.config import settings
from app.core.rate_limit import RateLimiter
from app.core.security import issue
from app.main import create_app
from app.api import routes_auth
from app.services.cache_service import LOGIN_FAILURES, CacheService


@pytest.mark.parametrize(("path", "method"), [("/api/v1/auth/login", "POST"), ("/missing", "GET")])
def test_ip_budget_ignores_untrusted_headers(path, method):
    cfg = settings().model_copy(update={"trust_proxy": False, "api_requests_per_minute": 3,
                                        "auth_requests_per_minute": 2})
    http = TestClient(create_app(config=cfg))
    for index in range(4):
        response = http.request(method, path, headers={"X-Forwarded-For": f"192.0.2.{index}"})
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0
    assert response.headers["X-RateLimit-Remaining"] == "0"


def test_state_is_bounded():
    limiter = RateLimiter(128)
    for index in range(3000):
        limiter.check(("general", index), 120, 60, index / 100)
    assert len(limiter.entries) == 128


def test_username_budget_spans_ips_and_resets_after_success(client, monkeypatch):
    account(client, "budget-target")
    account(client, "budget-other")
    state = client.app.state
    budget = state.config.auth_requests_per_minute
    entries = {}
    now_ms = 0

    async def evaluate(script, count, key, action, window, limit, member):
        assert script == LOGIN_FAILURES and count == 1
        if action == "reset":
            entries.pop(key, None)
            return 0
        failures = [stamp for stamp in entries.get(key, []) if stamp > now_ms - window]
        if action == "record":
            assert member
            failures.append(now_ms)
            entries[key] = failures[-limit:]
        return min(len(failures), limit)

    cache = CacheService(None, state.config.redis_namespace)
    monkeypatch.setattr(cache, "rate", AsyncMock(return_value=None))
    cache.client = SimpleNamespace(eval=evaluate)
    monkeypatch.setattr(state, "cache", cache, raising=False)
    delay = AsyncMock()
    monkeypatch.setattr(routes_auth, "sleep", delay)

    def login(ip, username, password="wrong"):
        client._transport.client = (f"192.0.2.{ip}", 12345)
        return client.post("/api/v1/auth/login", json={"username": username, "password": password})

    for index in range(budget):
        assert login(index + 1, "Budget-Target" if index % 2 else "BUDGET-TARGET").status_code == 401
        assert login(index + 50, "unknown-user").status_code == 401
    delay.assert_not_awaited()
    existing = login(100, "budget-target")
    unknown = login(101, "unknown-user")
    assert (existing.status_code, existing.json()) == (unknown.status_code, unknown.json())
    assert existing.status_code == 401
    assert delay.await_count == 2
    assert delay.await_args_list[0] == delay.await_args_list[1]
    assert login(102, "budget-other").status_code == 401
    assert delay.await_count == 2
    assert login(103, "budget-target", "test-only-long-password").status_code == 200
    assert delay.await_count == 3
    digest = sha256(b"budget-target").hexdigest()
    assert f"{state.config.redis_namespace}:login-failures:{digest}" not in entries
    assert login(104, "budget-target").status_code == 401
    now_ms += 60_000
    assert login(105, "unknown-user").status_code == 401
    assert delay.await_count == 3


@pytest.mark.parametrize(("mime", "size"), [("application/json", 1000001), ("multipart/form-data", 5065537)])
def test_declared_oversize(client, mime, size):
    response = client.post("/api/v1/groups/1/proofs/upload", headers={"Content-Type": mime, "Content-Length": str(size)})
    assert response.status_code == 413


def test_socket_frame_budget(client):
    _, headers = account(client, "socket-limit")
    with client.websocket_connect("/ws", subprotocols=["bearer", headers["Authorization"].split()[1]]) as socket:
        assert socket.receive_json()["type"] == "connected"
        for _ in range(21):
            socket.send_text("ping")
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 1008


def test_multipart_overhead_does_not_trigger_body_limit(client):
    response = client.post("/api/v1/groups/1/proofs/upload",
                           files={"file": ("receipt.jpg", b"x" * 5_000_000, "image/jpeg")})
    assert response.status_code == 400
    assert response.json()["detail"] == "Use a signed upload URL for receipt bytes"


def test_authenticated_navigation_does_not_share_budget_with_other_accounts():
    cfg = settings().model_copy(update={"api_requests_per_minute": 2})
    http = TestClient(create_app(config=cfg))
    first = {"Authorization": f"Bearer {issue(1)}"}
    second = {"Authorization": f"Bearer {issue(2)}"}
    for headers in (first, second, first, second):
        assert http.get("/api/v1/no-such-route", headers=headers).status_code == 404
    assert http.get("/api/v1/no-such-route", headers=first).status_code == 429
