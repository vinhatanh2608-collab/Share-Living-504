import asyncio
import re
import smtplib
import ssl
from uuid import uuid4

import httpx

from .email_service import send


class VerificationError(Exception):
    pass


async def smtp_check(cfg, address):
    if not cfg.smtp_host or not (cfg.smtp_from or cfg.smtp_user):
        raise VerificationError("Set SMTP_HOST and SMTP_FROM or SMTP_USER.")
    if not cfg.smtp_use_tls:
        raise VerificationError("Enable SMTP_USE_TLS. Gmail uses port 587 (STARTTLS) or 465 (SSL).")
    try:
        await asyncio.to_thread(send, cfg, address, "Shared Living test", "Shared Living: SMTP test message.")
    except smtplib.SMTPAuthenticationError:
        raise VerificationError("SMTP authentication rejected. Check Gmail address and App Password.") from None
    except (ssl.SSLError, smtplib.SMTPNotSupportedError):
        raise VerificationError("SMTP TLS failed. Check certificate and use port 587 or 465.") from None
    except (OSError, smtplib.SMTPException, ValueError):
        raise VerificationError("SMTP delivery failed. Check host, port, sender, and recipient.") from None


async def telegram_check(cfg, chat_id, *, identify=False):
    token = cfg.telegram_bot_token.get_secret_value() if cfg.telegram_bot_token else ""
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise VerificationError("Set a valid TELEGRAM_BOT_TOKEN.")
    if not re.fullmatch(r"-?[0-9]{1,20}", chat_id):
        raise VerificationError("Enter a numeric Telegram chat ID.")
    calls = [("getMe", {})] if identify else []
    calls.append(("sendMessage", {"chat_id": chat_id, "text": "Shared Living: test notification."}))
    async with httpx.AsyncClient(timeout=6, trust_env=False) as http:
        for method, payload in calls:
            try:
                response = await http.post(f"https://api.telegram.org/bot{token}/{method}", json=payload)
                if response.status_code in (401, 404):
                    raise VerificationError("Telegram rejected the bot token. Check BotFather.")
                if response.status_code in (400, 403):
                    raise VerificationError("Check the chat ID and send /start to the bot before retrying.")
                result = response.json() if response.is_success else None
                if not isinstance(result, dict) or result.get("ok") is not True:
                    raise VerificationError("Telegram did not accept the request. Try again later.")
            except (httpx.HTTPError, ValueError):
                raise VerificationError("Could not contact Telegram. Check network access.") from None


def r2_check(config, client=None):
    bucket, endpoint = config.get("BACKUP_S3_BUCKET"), config.get("BACKUP_S3_ENDPOINT")
    if not bucket or not endpoint or not endpoint.startswith("https://"):
        raise VerificationError("Set BACKUP_S3_BUCKET and an HTTPS BACKUP_S3_ENDPOINT.")
    if client is None:
        import boto3
        from botocore.config import Config
        client = boto3.client("s3", endpoint_url=endpoint, region_name=config.get("S3_REGION") or "auto",
            aws_access_key_id=config.get("BACKUP_S3_ACCESS_KEY") or config.get("S3_ACCESS_KEY"),
            aws_secret_access_key=config.get("BACKUP_S3_SECRET_KEY") or config.get("S3_SECRET_KEY"),
            config=Config(connect_timeout=4, read_timeout=8, retries={"total_max_attempts": 2}))
    key = f"_healthcheck/{uuid4().hex}"
    body = b"Shared Living R2 check"
    try:
        client.put_object(Bucket=bucket, Key=key, Body=body)
        if client.head_object(Bucket=bucket, Key=key)["ContentLength"] != len(body):
            raise VerificationError("R2 object size did not match.")
    finally:
        client.delete_object(Bucket=bucket, Key=key)
