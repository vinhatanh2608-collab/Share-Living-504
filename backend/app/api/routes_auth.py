import asyncio
from asyncio import sleep
from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, Field, field_validator
from ..services.email_service import issue_otp, verify_otp
from ..schemas.living import Register
from ..core.security import issue, passwords
from ..models.mysql_models import User
from ..schemas.auth import Login, Token, Profile, VietQR
from ..services.cache_service import cached, login_failures
from .deps import Actor, is_owner

router = APIRouter(prefix="/auth", tags=["auth"])
legacy_router = APIRouter(prefix="/auth", tags=["legacy room"])


@router.post("/login", response_model=Token)
async def login(data: Login, request: Request, response: Response):
    state = request.app.state
    username = data.username if state.legacy_room else data.username.lower()
    cache = getattr(state, "cache", None)
    budget = state.config.auth_requests_per_minute

    async def track(action):
        return await login_failures(cache, state.config.redis_namespace, username, action, budget)

    failures = await track("count")
    if failures >= budget:
        await sleep(0.25 * 2 ** min(3, failures - budget))
    async with state.resources.sql() as sql:
        user = await sql.scalar(select(User).where(User.username == username))
    candidate = user.password_hash if user else state.dummy_password
    async with state.login_slots:
        valid = await asyncio.to_thread(passwords.verify, data.password, candidate)
    if not user or not user.active or not valid:
        await track("record")
        raise HTTPException(401, "Invalid credentials")
    await track("reset")
    response.headers["Cache-Control"] = "no-store"
    return Token(access_token=issue(user.id, user.session_version))


@router.post("/renew", response_model=Token)
async def renew(actor: Actor, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return Token(access_token=issue(actor.id, actor.session_version))


@router.get("/me")
async def me(request: Request, actor: Actor):
    owner = request.app.state.legacy_room and is_owner(actor)

    async def load():
        return {**Profile.model_validate(actor).model_dump(), "is_owner": owner}

    return await cached(request, ["profile", actor.id, actor.name, actor.username, owner], load)


@legacy_router.put("/me/vietqr")
async def update_bank(data: VietQR, request: Request, actor: Actor):
    async with request.app.state.resources.sql.begin() as sql:
        user = await sql.get(User, actor.id)
        for key, value in data.model_dump().items():
            setattr(user, key, value)
    return data


@legacy_router.get("/roommates")
async def roommates(request: Request, actor: Actor, limit: int = Query(500, ge=1, le=500),
                    after: int = Query(0, ge=0)):
    async with request.app.state.resources.sql() as sql:
        users = await sql.scalars(select(User).where(User.active.is_(True), User.id > after).order_by(User.id).limit(limit))
        return [{**Profile.model_validate(user).model_dump(),
                 "vietqr": (VietQR.model_validate(user, from_attributes=True)
                            if user.bank_bin else None)} for user in users]


class EmailInput(BaseModel):
    email: str = Field(max_length=255, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

    @field_validator("email")
    @classmethod
    def normalize(cls, value):
        return value.lower()


class EmailVerify(EmailInput):
    code: str = Field(pattern=r"^[0-9]{6}$")


class Recovery(BaseModel):
    identifier: str | None = Field(default=None, max_length=255)
    username: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=255)

    def lookup(self):
        value = (self.identifier or self.username or self.email or "").strip().lower()
        if not value:
            raise HTTPException(422, "Nhập tên đăng nhập hoặc email.")
        return value


class Reset(Recovery):
    code: str = Field(pattern=r"^[0-9]{6}$")
    password: str = Field(min_length=12, max_length=72)

    @field_validator("password")
    @classmethod
    def valid_password(cls, value):
        return Register.model_validate({"username": "reset-check", "full_name": "Password Reset",
                                        "password": value}).password


def recovery_query(identifier):
    return select(User).where(User.active.is_(True), User.email_verified.is_(True),
                              or_(User.username == identifier, User.email == identifier))


@router.get("/email")
async def profile_email(actor: Actor):
    return {"email": actor.email, "verified": actor.email_verified}


@router.post("/request-email-otp")
async def request_email_otp(data: EmailInput, request: Request, actor: Actor):
    hint = await issue_otp(request, "email", f"{actor.id}:{data.email}", data.email,
                           show_hint=request.url.hostname in {"127.0.0.1", "localhost"}
                           and not any(name in request.headers for name in ("cf-connecting-ip", "x-forwarded-for")))
    return {"ok": True, **({"dev_hint": hint} if hint else {})}


@router.post("/verify-email")
async def verify_email(data: EmailVerify, request: Request, actor: Actor):
    await verify_otp(request, "email", f"{actor.id}:{data.email}", data.code)
    try:
        async with request.app.state.resources.sql.begin() as sql:
            row = await sql.get(User, actor.id, with_for_update=True)
            row.email = data.email
            row.email_verified = True
    except IntegrityError as exc:
        raise HTTPException(409, "Email này không thể sử dụng.") from exc
    return {"email": data.email, "verified": True}


async def deliver_reset_otp(request, subject, address):
    try:
        await issue_otp(request, "reset", subject, address)
    except HTTPException:
        return


@router.post("/forgot-password")
async def forgot_password(data: Recovery, request: Request):
    identifier = data.lookup()
    async with request.app.state.resources.sql() as sql:
        user = await sql.scalar(recovery_query(identifier))
    # Delivery is deferred until after the generic response, including when no account exists.
    from starlette.background import BackgroundTask
    from fastapi.responses import JSONResponse

    subject = f"{user.email}:{user.password_hash}" if user else f"unknown:{identifier}"
    return JSONResponse({"ok": True}, background=BackgroundTask(
        deliver_reset_otp, request, subject, user.email if user else None))


@router.post("/reset-password")
async def reset_password(data: Reset, request: Request):
    identifier = data.lookup()
    resources = request.app.state.resources
    async with resources.sql() as sql:
        user = await sql.scalar(recovery_query(identifier))
        subject = f"{user.email}:{user.password_hash}" if user else f"unknown:{identifier}"
    await verify_otp(request, "reset", subject, data.code)
    if user is None:
        raise HTTPException(400, "Mã xác minh sai hoặc đã hết hạn.")

    async with request.app.state.login_slots:
        encoded = await asyncio.to_thread(passwords.hash, data.password)
    async with resources.sql.begin() as sql:
        updated = await sql.get(User, user.id, with_for_update=True)
        if (not updated or not updated.active or not updated.email_verified
                or updated.email != user.email or updated.password_hash != user.password_hash
                or updated.session_version != user.session_version):
            raise HTTPException(400, "Mã xác minh sai hoặc đã hết hạn.")
        updated.password_hash = encoded
        updated.session_version += 1
    manager = getattr(request.app.state, "ws", None)
    if manager:
        manager.revoke(user.id)
    return {"ok": True}


class TelegramSettings(BaseModel):
    telegram_chat_id: str | None = Field(default=None, pattern=r"^[1-9][0-9]{0,19}$")


async def limit_integration(request, actor, kind):
    cache = getattr(request.app.state, "cache", None)
    decision = await cache.rate("integration:" + kind, actor.id, 3, 600) if cache else None
    if decision is None:
        raise HTTPException(503, "Chưa thể kiểm tra dịch vụ. Hãy thử lại sau.")
    if decision[0]:
        raise HTTPException(429, "Bạn đã thử quá nhiều lần.", headers={"Retry-After": str(decision[0])})


@router.get("/me/telegram")
async def get_telegram(actor: Actor):
    return {"telegram_chat_id": actor.telegram_chat_id}


@router.put("/me/telegram")
async def set_telegram(data: TelegramSettings, request: Request, actor: Actor):
    await limit_integration(request, actor, "telegram-settings")
    async with request.app.state.resources.sql.begin() as sql:
        user = await sql.get(User, actor.id, with_for_update=True)
        user.telegram_chat_id = data.telegram_chat_id
    return data


@router.post("/me/telegram/test")
async def test_telegram(request: Request, actor: Actor):
    from ..services.integration_checks import VerificationError, telegram_check

    await limit_integration(request, actor, "telegram-test")
    if not actor.telegram_chat_id:
        raise HTTPException(422, "Hãy lưu mã Telegram của bạn trước.")
    try:
        await telegram_check(request.app.state.config, actor.telegram_chat_id)
    except VerificationError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"ok": True}


@router.post("/me/test-email")
async def test_email(request: Request, actor: Actor):
    from ..services.integration_checks import VerificationError, smtp_check

    await limit_integration(request, actor, "email-test")
    if not actor.email or not actor.email_verified:
        raise HTTPException(422, "Hãy xác minh địa chỉ email trước.")
    try:
        await smtp_check(request.app.state.config, actor.email)
    except VerificationError as exc:
        raise HTTPException(502, str(exc)) from None
    return {"ok": True}
