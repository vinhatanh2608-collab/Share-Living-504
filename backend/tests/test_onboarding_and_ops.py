import gzip
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import update

from app.core.config import settings
from app.core.security import passwords
from app.main import create_app
from app.models.living import MonthlyReminder
from app.models.mysql_models import User
from app.services import email_service, reminder_service
from scripts.backup_db import upload_offsite
from test_living import account, client  # noqa: F401


class RedisFixture:
    def __init__(self):
        self.values = {}

    async def call(self, command, *args):
        assert command == "eval"
        script, _, key, *values = args
        if script == email_service.STORE_CODE:
            attempts, digest = values
            self.values[key] = digest
            self.values.pop(attempts, None)
            return 1
        if script == email_service.VERIFY:
            attempts, digest = values
            if key not in self.values:
                return 0
            self.values[attempts] = self.values.get(attempts, 0) + 1
            if self.values[attempts] <= 5 and self.values.get(key) == digest:
                del self.values[key]
                del self.values[attempts]
                return 1
            return 0
        if "'NX'" in script:
            return int(self.values.setdefault(key, "pending") != "sent" and not self.values.update({key: "sent"}))
        self.values[key] = self.values.get(key, 0) + 1
        return self.values[key]

    async def invalidate(self):
        pass

    async def rate(self, *_):
        return None


def test_verified_email_and_password_recovery(client, monkeypatch):
    client.app.state.cache = RedisFixture()
    client.app.state.cache.rate = AsyncMock(return_value=(0, {}))
    client.app.state.config = settings().model_copy(update={"smtp_host": "smtp.invalid"})
    monkeypatch.setattr(email_service.secrets, "randbelow", lambda _: 123456)
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(email_service, "send_email", send)
    _, auth = account(client, "email-owner")
    root = "/api/v1/auth"
    email = "shared-living-test@gmail.com"
    assert client.post(root + "/request-email-otp", headers=auth, json={"email": email}).json() == {"ok": True}
    assert client.post(root + "/verify-email", headers=auth, json={"email": email, "code": "123456"}).json()["verified"]
    unknown = client.post(root + "/forgot-password", json={"username": "no-such-user"})
    known = client.post(root + "/forgot-password", json={"email": email})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json() == {"ok": True}
    assert send.await_count == 2
    assert send.await_args.args[1:3] == (email, "Mã đặt lại mật khẩu Shared Living")
    assert "123456" in send.await_args.args[-1]
    assert "123456" not in client.app.state.cache.values.values()
    reset = {"username": "email-owner", "code": "123456", "password": "updated-test-password"}
    hash_password = Mock(wraps=passwords.hash)
    monkeypatch.setattr(passwords, "hash", hash_password)
    for _ in range(5):
        assert client.post(root + "/reset-password", json={**reset, "code": "000000"}).status_code == 400
    assert client.post(root + "/reset-password", json=reset).status_code == 400
    values = client.app.state.cache.values
    cooldown = next(key for key in values if ":otp:reset:" in key and key.endswith(":send"))
    del values[cooldown]
    monkeypatch.setattr(email_service.secrets, "randbelow", lambda _: 654321)
    assert client.post(root + "/forgot-password", json={"username": "email-owner"}).json() == {"ok": True}
    assert client.post(root + "/reset-password", json=reset).status_code == 400
    hash_password.assert_not_called()
    reset["code"] = "654321"
    assert client.post(root + "/reset-password", json=reset).status_code == 200
    assert client.post(root + "/reset-password", json=reset).status_code == 400
    hash_password.assert_called_once()
    assert client.get(root + "/me", headers=auth).status_code == 401
    assert client.post(root + "/login", json={"username": "email-owner", "password": reset["password"]}).status_code == 200


def test_email_verification_reports_delivery_failure(client, monkeypatch):
    client.app.state.cache = RedisFixture()
    client.app.state.config = settings().model_copy(update={"smtp_host": "smtp.invalid"})
    monkeypatch.setattr(email_service, "send_email", AsyncMock(return_value=False))
    _, auth = account(client, "email-delivery")
    response = client.post("/api/v1/auth/request-email-otp", headers=auth, json={"email": "test@example.invalid"})
    assert response.status_code == 503


def test_invite_join_and_rotate(client):
    _, owner = account(client, "invite-owner")
    _, member = account(client, "invite-member")
    _, other = account(client, "invite-other")
    root = "/api/v1/groups"
    group = client.post(root, headers=owner, json={"name": "A room"}).json()
    endpoint = f"{root}/{group['id']}/invite"
    old = client.get(endpoint, headers=owner).json()["invite_code"]
    join = f"{root}/join/{old}"
    assert set(client.get(join).json()) == {"name", "creator_name", "member_count"}
    assert client.post(join, headers=member).json()["status"] == "PENDING"
    new = client.post(endpoint + "/rotate", headers=owner, json={"auto_approve": True}).json()["invite_code"]
    assert old != new
    assert client.get(join).status_code == 404
    assert client.post(f"{root}/join/{new}", headers=other).json()["status"] == "APPROVED"
    assert client.post(endpoint + "/rotate", headers=other).status_code == 403


def test_health_distinguishes_optional_and_primary_failures(client):
    client.app.state.resources.mongo.command = AsyncMock(return_value={"ok": 1})
    client.app.state.cache = SimpleNamespace(call=AsyncMock(return_value=True), rate=AsyncMock(return_value=None))
    healthy = client.get("/health")
    assert healthy.status_code == 200 and healthy.json()["status"] == "ok"
    client.app.state.cache.call.return_value = None
    optional_failure = client.get("/api/v1/health")
    assert optional_failure.status_code == 200 and optional_failure.json()["services"]["redis"]["status"] == "down"
    client.app.state.resources.mongo.command.side_effect = OSError("offline")
    assert client.get("/health").status_code == 503


def test_daily_ai_limit_for_both_chat_transports(client):
    _, auth = account(client, "quota-owner")
    _, other = account(client, "quota-other")
    client.app.state.config = settings().model_copy(update={"ai_daily_quota_per_user": 2})
    root = "/api/v1/ai-chat"
    assert client.get(root + "/quota", headers=auth).json()["remaining_quota"] == 2
    first = client.post(root + "/message", headers=auth, json={"text": "Chi tieu"})
    assert first.json()["remaining_quota"] == 1
    second = client.post(root + "/stream", headers=auth, json={"text": "Chi tieu"})
    assert second.headers["x-ai-remaining-quota"] == "0"
    response = client.post(root + "/message", headers=auth, json={"text": "Chi tieu"})
    assert response.status_code == 429 and response.headers["x-ai-daily-limit"] == "2"
    assert client.get(root + "/quota", headers=other).json()["remaining_quota"] == 2


def test_daily_ai_limit_survives_redis_outage_after_rejection(client):
    _, auth = account(client, "quota-fallback")
    client.app.state.cache = SimpleNamespace(call=AsyncMock(side_effect=[-1, None, None]),
                                             rate=AsyncMock(return_value=None))
    root = "/api/v1/ai-chat"
    assert client.post(root + "/message", headers=auth, json={"text": "Chi tieu"}).status_code == 429
    assert client.get(root + "/quota", headers=auth).json()["remaining_quota"] == 0
    assert client.post(root + "/message", headers=auth, json={"text": "Chi tieu"}).status_code == 429


def test_monthly_reminders_skip_settled_debts_and_retry_only_failed_channels(client, monkeypatch):
    uid, auth = account(client, "monthly-retry")
    group = client.post("/api/v1/groups", headers=auth, json={"name": "Monthly reminders"}).json()
    resources = client.app.state.resources
    period = datetime.now(reminder_service.LOCAL).strftime("%Y-%m")

    async def setup():
        async with resources.sql.begin() as sql:
            await sql.execute(update(User).where(User.id == uid).values(
                email="test@example.invalid", email_verified=True, telegram_chat_id="123"))
            sql.add(MonthlyReminder(group_id=group["id"], period=period, sender_id=uid,
                                    transfers=[{"debtor_id": uid}]))

    client.portal.call(setup)
    balances = AsyncMock(return_value={"transfers": []})
    email = AsyncMock(side_effect=[False, True])
    telegram = AsyncMock(return_value=True)
    monkeypatch.setattr(reminder_service, "simplify_group", balances)
    monkeypatch.setattr(reminder_service, "send_email", email)
    monkeypatch.setattr(reminder_service, "telegram", telegram)
    cfg = settings().model_copy(update={"smtp_host": "smtp.invalid", "telegram_bot_token": SecretStr("123:abc")})

    def dispatch():
        return client.portal.call(reminder_service.dispatch, resources, Mock(), cfg, Mock())

    assert dispatch() == 0
    email.assert_not_awaited()
    telegram.assert_not_awaited()
    balances.return_value = {"transfers": [{"debtor_id": uid}]}
    assert dispatch() == 1
    assert dispatch() == 1
    assert dispatch() == 0
    assert email.await_count == 2
    telegram.assert_awaited_once()


def test_offsite_backup_prunes_only_older_matching_keys(tmp_path):
    path = tmp_path / "shared_living_20261128_020000.zip"
    path.write_bytes(gzip.compress(b"mock backup data"))
    store = Mock()
    old = datetime.now(timezone.utc) - timedelta(days=40)
    store.get_paginator.return_value.paginate.return_value = [{"Contents": [
        {"Key": "private/shared_living_20260101_020000.zip", "LastModified": old},
        {"Key": "private/shared_living_other.zip", "LastModified": old},
    ]}]
    assert upload_offsite(path, {"BACKUP_S3_BUCKET": "test", "BACKUP_S3_PREFIX": "private",
                                 "BACKUP_S3_RETENTION_DAYS": "30"}, client=store)
    store.upload_file.assert_called_once_with(str(path), "test", f"private/{path.name}")
    store.delete_object.assert_called_once_with(Bucket="test", Key="private/shared_living_20260101_020000.zip")
    assert not upload_offsite(path, {}, client=store)
