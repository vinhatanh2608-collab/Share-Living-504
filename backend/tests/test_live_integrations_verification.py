from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

from pydantic import SecretStr

from sqlalchemy import update

from app.models.mysql_models import User
from app.core.config import settings
from app.services import email_service, integration_checks
from scripts import verify_integrations as cli
from test_living import account, client  # noqa: F401


def test_gmail_uses_tls_and_accepts_app_password_copied_in_groups(monkeypatch):
    smtp = MagicMock()
    smtp.__enter__.return_value = smtp
    open_connection = Mock(return_value=smtp)
    monkeypatch.setattr(email_service.smtplib, "SMTP", open_connection)
    cfg = settings().model_copy(update={
        "smtp_host": "smtp.gmail.com", "smtp_port": 587, "smtp_use_tls": True,
        "smtp_user": "sender@example.invalid", "smtp_from": "sender@example.invalid",
        "smtp_password": SecretStr("aaaa bbbb cccc dddd"),
    })
    email_service.send(cfg, "recipient@gmail.com", "Mã đặt lại mật khẩu", "Mã thử nghiệm")
    open_connection.assert_called_once_with("smtp.gmail.com", 587, timeout=5)
    smtp.starttls.assert_called_once()
    smtp.login.assert_called_once_with("sender@example.invalid", "aaaabbbbccccdddd")
    assert smtp.send_message.call_args.args[0]["To"] == "recipient@gmail.com"


def test_self_service(client, monkeypatch):
    uid, auth = account(client, "integration-user")
    _, other = account(client, "integration-other")
    resources = client.app.state.resources

    async def verify_email():
        async with resources.sql.begin() as sql:
            await sql.execute(update(User).where(User.id == uid).values(email="test@example.invalid", email_verified=True))

    client.portal.call(verify_email)
    rate = AsyncMock(return_value=(0, {}))
    client.app.state.cache = SimpleNamespace(rate=rate, invalidate=AsyncMock())
    telegram, smtp = AsyncMock(), AsyncMock()
    monkeypatch.setattr(integration_checks, "telegram_check", telegram)
    monkeypatch.setattr(integration_checks, "smtp_check", smtp)
    root = "/api/v1/auth/me"
    assert client.put(root + "/telegram", json={"telegram_chat_id": "1234"}).status_code == 401
    assert client.put(root + "/telegram", headers=auth, json={"telegram_chat_id": "1234"}).status_code == 200
    assert client.get(root + "/telegram", headers=other).json()["telegram_chat_id"] is None
    assert client.post(root + "/telegram/test", headers=auth).status_code == 200
    assert telegram.await_args.args[1] == "1234"
    assert client.post(root + "/test-email", headers=auth).status_code == 200
    assert smtp.await_args.args[1] == "test@example.invalid"
    rate.return_value = (42, {})
    limited = client.post(root + "/test-email", headers=auth)
    assert limited.status_code == 429 and limited.headers["retry-after"] == "42"
    smtp.assert_awaited_once()


def test_cli_diagnostics(monkeypatch, capsys):
    monkeypatch.setattr(cli, "Settings", lambda **_: object())
    smtp = AsyncMock()
    telegram = AsyncMock(side_effect=integration_checks.VerificationError("Send /start first."))
    r2 = Mock()
    monkeypatch.setattr(cli, "smtp_check", smtp)
    monkeypatch.setattr(cli, "telegram_check", telegram)
    monkeypatch.setattr(cli, "r2_check", r2)
    assert cli.main(["--all", "--smtp", "test@example.invalid", "--telegram", "1234"]) == 1
    out = capsys.readouterr().out
    assert "PASS SMTP" in out and "FAIL Telegram: Send /start first." in out and "PASS R2" in out
    assert telegram.await_args.kwargs == {"identify": True}
    assert cli.main(["--r2"]) == 0


def test_r2_round_trip_is_isolated():
    client = Mock()
    client.head_object.return_value = {"ContentLength": len(b"Shared Living R2 check")}
    integration_checks.r2_check({"BACKUP_S3_BUCKET": "private", "BACKUP_S3_ENDPOINT": "https://r2.example.invalid"}, client)
    args = client.put_object.call_args.kwargs
    assert args["Key"].startswith("_healthcheck/")
    client.head_object.assert_called_once_with(Bucket=args["Bucket"], Key=args["Key"])
    client.delete_object.assert_called_once_with(Bucket=args["Bucket"], Key=args["Key"])
