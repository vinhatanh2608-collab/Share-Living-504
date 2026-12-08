import asyncio
import hashlib
import hmac
import logging
import secrets
import smtplib
import ssl
from email.message import EmailMessage

from fastapi import HTTPException

logger = logging.getLogger(__name__)
STORE_CODE = """
redis.call('SETEX', KEYS[1], 600, ARGV[1])
redis.call('DEL', KEYS[2])
return 1
"""
VERIFY = """
local stored = redis.call('GET', KEYS[1])
if not stored then return 0 end
local attempts = redis.call('INCR', KEYS[2])
if attempts == 1 then redis.call('EXPIRE', KEYS[2], 600) end
if attempts > 5 then return 0 end
if stored == ARGV[1] then redis.call('DEL', KEYS[1], KEYS[2]); return 1 end
return 0
"""


def otp_key(cfg, scope, value):
    digest = hmac.digest(cfg.jwt_secret.get_secret_value().encode(), value.encode(), hashlib.sha256).hex()
    return f"{cfg.redis_namespace}:otp:{scope}:{digest}"


async def redis(request, command, *args):
    cache = getattr(request.app.state, "cache", None)
    result = await cache.call(command, *args) if cache else None
    if result is None and command not in {"get"}:
        raise HTTPException(503, "Dịch vụ mã xác minh đang bận. Vui lòng thử lại.")
    return result


def send(cfg, address, subject, body):
    message = EmailMessage()
    message["From"] = cfg.smtp_from or cfg.smtp_user
    message["To"] = address
    message["Subject"] = subject
    message.set_content(body)
    context = ssl.create_default_context()
    implicit_tls = cfg.smtp_use_tls and cfg.smtp_port == 465
    connection = (smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=5, context=context)
                  if implicit_tls else smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=5))
    with connection as smtp:
        if cfg.smtp_use_tls and not implicit_tls:
            smtp.starttls(context=context)
        if cfg.smtp_user:
            password = cfg.smtp_password.get_secret_value() if cfg.smtp_password else ""
            if cfg.smtp_host.rstrip(".").lower() == "smtp.gmail.com":
                password = "".join(password.split())
            smtp.login(cfg.smtp_user, password)
        smtp.send_message(message)


async def send_email(cfg, address, subject, body):
    if not cfg.smtp_host:
        return False
    if cfg.environment == "production" and not cfg.smtp_use_tls:
        logger.warning("SMTP delivery disabled: production requires SMTP TLS")
        return False
    try:
        await asyncio.to_thread(send, cfg, address, subject, body)
        return True
    except smtplib.SMTPAuthenticationError:
        logger.warning("SMTP authentication rejected. Check the sender credentials.")
        return False
    except (OSError, ValueError, smtplib.SMTPException):
        logger.warning("SMTP delivery failed")
        return False


async def issue_otp(request, purpose, identity, address, *, show_hint=False):
    if not address:
        return None
    cfg = request.app.state.config
    if not cfg.smtp_host and cfg.environment != "development":
        raise HTTPException(503, "Dịch vụ email chưa sẵn sàng.")
    key = otp_key(cfg, purpose, identity)
    allowed = await redis(request, "eval", "return redis.call('SET',KEYS[1],'1','EX',60,'NX') and 1 or 0", 1, key + ":send")
    if not allowed:
        raise HTTPException(429, "Vui lòng đợi trước khi yêu cầu mã mới.", headers={"Retry-After": "60"})
    code = f"{secrets.randbelow(1000000):06d}"
    if cfg.smtp_host:
        subject = "Mã đặt lại mật khẩu Shared Living" if purpose == "reset" else "Mã xác minh Shared Living"
        body = f"Mã của bạn là {code}. Mã hết hạn sau 10 phút. Nếu bạn không yêu cầu mã, hãy bỏ qua email này."
        delivered = await send_email(cfg, address, subject, body)
        if not delivered:
            raise HTTPException(503, "Chưa thể gửi mã qua email. Vui lòng thử lại.")
    await redis(request, "eval", STORE_CODE, 2, key, key + ":attempts", otp_key(cfg, "code", key + code))
    if not cfg.smtp_host:
        logger.warning("Development OTP [%s]: %s", purpose, code)
        if show_hint:
            return code
    return None


async def verify_otp(request, purpose, identity, code):
    cfg = request.app.state.config
    key = otp_key(cfg, purpose, identity)
    ip = request.client.host if request.client else "unknown"
    ip_limit = await redis(request, "eval",
        "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],600) end; return n",
        1, otp_key(cfg, "ip", ip))
    if ip_limit > 60 or not await redis(request, "eval", VERIFY, 2, key, key + ":attempts",
                                      otp_key(cfg, "code", key + code)):
        raise HTTPException(400, "Mã xác minh sai hoặc đã hết hạn.")
