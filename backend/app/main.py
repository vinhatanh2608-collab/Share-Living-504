import asyncio
import httpx
from .core.circuit_breaker import CircuitBreaker
from .services.storage_service import client as storage_client, storage_call
from functools import lru_cache
from pathlib import Path
from alembic.config import Config
from alembic.script import ScriptDirectory
from contextlib import asynccontextmanager, suppress
from secrets import token_hex
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
import logging
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pymongo import TEXT
from pymongo.errors import PyMongoError
from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError, TimeoutError as PoolTimeout
from .api import (routes_advisor, routes_auth, routes_chat, routes_finance, routes_group_chat,
                  routes_group_finance, routes_living, routes_monthly, routes_study, routes_ws)
from .core.flood_guard import FloodGuard
from .core.config import settings
from .core.database import Resources, retry_startup
from .core.request_security import RequestSecurity, is_receipt_path
from .core.security import passwords
from .services.cache_service import CacheService
from .services.ai_quota import initialize as initialize_quota
from .services.finance_service import deliver_forever
from .services.monthly_reminders import monthly_forever
from .services.personal_idempotency import cleanup_forever
from .services.reminder_service import run_forever as reminder_forever
from .services.ws_manager import Manager

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def migration_heads():
    config = Config(Path(__file__).resolve().parents[1] / "alembic.ini")
    return set(ScriptDirectory.from_config(config).get_heads())


def scrub_monitoring(event):
    for key in ("request", "user", "breadcrumbs", "extra", "message", "logentry", "transaction"):
        event.pop(key, None)
    for value in event.get("exception", {}).get("values", []):
        value.pop("value", None)
        for frame in value.get("stacktrace", {}).get("frames", []):
            frame.pop("vars", None)
    return event


@asynccontextmanager
async def lifespan(app):
    cfg = app.state.config
    if cfg.sentry_dsn.strip():
        import sentry_sdk

        sentry_sdk.init(dsn=cfg.sentry_dsn, environment=cfg.sentry_environment or cfg.environment,
                        traces_sample_rate=cfg.sentry_traces_sample_rate, send_default_pii=False, include_local_variables=False,
                        max_request_body_size="never",
                        before_send=lambda event, hint: scrub_monitoring(event),
                        before_send_transaction=lambda event, hint: scrub_monitoring(event))
    resources = Resources()
    task = None
    monthly_task = None
    reminder_task = None
    cleanup_task = None
    cache = CacheService(cfg.redis_url, cfg.redis_namespace)
    app.state.cache = cache
    try:
        await retry_startup(resources.ping_sql, "MySQL")
        if cache.client is not None:
            await cache.call("ping")
        await retry_startup(lambda: resources.mongo.command("ping"), "MongoDB")
        if app.state.legacy_room:
            await resources.mongo.messages.create_index("sort_key", unique=True)
            await resources.mongo.messages.create_index([("kind", 1), ("sort_key", -1)])
            await resources.mongo.messages.create_index([("audience", 1), ("sort_key", -1)])
            await resources.mongo.materials.create_index([("title", TEXT), ("description", TEXT)],
                                                         default_language="none")
        else:
            await resources.mongo.group_messages.create_index([("group_id", 1), ("created_at", -1), ("_id", -1)])
            await resources.mongo.ai_chat_history.create_index([("user_id", 1), ("_id", -1)])
            await resources.mongo.ai_chat_history.create_index([("user_id", 1), ("session_id", 1), ("_id", -1)])
            await resources.mongo.ai_chat_history.create_index([("user_id", 1), ("created_at", -1)])
            await resources.mongo.group_messages.create_index("created_at")
            await resources.mongo.ai_chat_history.create_index("created_at")
            await resources.mongo.group_messages.create_index(
                [("group_id", 1), ("text", TEXT)], default_language="none")
            await resources.mongo.ai_chat_history.create_index(
                [("user_id", 1), ("prompt", TEXT), ("reply", TEXT)], default_language="none")
        app.state.resources = resources
        app.state.ws = Manager()
        app.state.login_slots = asyncio.Semaphore(4)
        app.state.dummy_password = await asyncio.to_thread(passwords.hash, token_hex(32))
        task = asyncio.create_task(deliver_forever(resources, app.state.ws, cfg.owner_username)
                                   if app.state.legacy_room else routes_group_chat.project_forever(resources, app.state.ws))
        if not app.state.legacy_room:
            monthly_task = asyncio.create_task(monthly_forever(resources, app.state.ws))
            cleanup_task = asyncio.create_task(cleanup_forever(resources))
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3, write=5, pool=3),
                                     limits=httpx.Limits(max_connections=10), trust_env=False) as http:
            app.state.http = http
            app.state.advisor_breaker = CircuitBreaker()
            storage_client(False)
            storage_client(True)
            if not app.state.legacy_room:
                reminder_task = asyncio.create_task(reminder_forever(resources, app.state.ws, cfg, http))
            try:
                yield
            finally:
                if reminder_task:
                    reminder_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await reminder_task
    finally:
        if cleanup_task:
            cleanup_task.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup_task
        if monthly_task:
            monthly_task.cancel()
            with suppress(asyncio.CancelledError):
                await monthly_task
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        try:
            if storage_client.cache_info().currsize:
                for public in (False, True):
                    storage_client(public).close()
                storage_client.cache_clear()
        finally:
            await cache.close()
            await resources.close()


def create_app(legacy_room=None, config=None):
    cfg = config or settings()
    public_docs = cfg.environment != "production"
    app = FastAPI(title="Shared Living API", version="2.0.0", lifespan=lifespan, debug=cfg.debug,
                  docs_url="/docs" if public_docs else None, redoc_url="/redoc" if public_docs else None,
                  openapi_url="/openapi.json" if public_docs else None)
    app.state.config = cfg
    initialize_quota(app.state)
    app.state.legacy_room = cfg.legacy_room if legacy_room is None else legacy_room
    app.state.cors_origins = cfg.cors_origins
    app.include_router(routes_ws.router)
    app.include_router(routes_auth.router, prefix="/api/v1")
    if app.state.legacy_room:
        app.include_router(routes_auth.router)
        for api in (routes_finance, routes_chat, routes_study):
            app.include_router(api.router)
            app.include_router(api.router, prefix="/api/v1", include_in_schema=False)
        app.include_router(routes_auth.legacy_router)
        app.include_router(routes_auth.legacy_router, prefix="/api/v1", include_in_schema=False)
    else:
        for api in (routes_living, routes_group_finance, routes_group_chat, routes_advisor, routes_monthly):
            app.include_router(api.router, prefix="/api/v1")

    @app.middleware("http")
    async def secure_response(request, call_next):
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled backend error for %s %s", request.method, request.url.path)
            response = JSONResponse({"detail": "Internal server error"}, status_code=500)
        cache = getattr(app.state, "cache", None)
        if cache and response.status_code < 400 and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            path = request.url.path.removeprefix("/api/v1")
            if path.startswith(("/groups", "/personal-expenses", "/budgets", "/users", "/finance", "/auth/me/vietqr")):
                await cache.invalidate()
        return response

    app.add_middleware(CORSMiddleware, allow_origins=cfg.cors_origins,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key"], expose_headers=["Retry-After", "X-AI-Remaining-Quota", "X-AI-Daily-Limit"])
    app.add_middleware(RequestSecurity, config=cfg)
    app.add_middleware(FloodGuard, capacity=cfg.max_inflight_requests, header_limit=cfg.max_header_bytes,
                       cors_origins=cfg.cors_origins)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request, error):
        if is_receipt_path(request.url.path):
            for item in error.errors():
                if item["loc"] == ("body", "content_type"):
                    return JSONResponse({"detail": "Only JPEG, PNG and WebP receipts are allowed"}, status_code=400)
                if item["loc"] == ("body", "size") and item["type"] == "less_than_equal":
                    return JSONResponse({"detail": "Receipt exceeds the upload limit"}, status_code=413)
        fields = ("loc", "msg", "type")
        return JSONResponse({"detail": [{field: item[field] for field in fields} for item in error.errors()]},
                            status_code=422)

    @app.exception_handler(PyMongoError)
    async def handle_mongo(request, error):
        logger.error("Document storage unavailable for %s %s", request.method, request.url.path, exc_info=error)
        return JSONResponse({"detail": "Document storage unavailable"}, status_code=504 if error.timeout else 503)

    @app.exception_handler(SQLAlchemyError)
    async def handle_sql(request, error):
        logger.error("Database request failed for %s %s", request.method, request.url.path, exc_info=error)
        if (getattr(getattr(error, "orig", None), "args", ()) or (None,))[0] in {1205, 3024}:
            return JSONResponse({"detail": "Database query timed out"}, status_code=504)
        if isinstance(error, (OperationalError, InterfaceError, PoolTimeout)) or getattr(error, "connection_invalidated", False):
            return JSONResponse({"detail": "Database temporarily unavailable. Try again shortly."}, status_code=503)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    @app.get("/health/live", include_in_schema=False)
    async def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    @app.get("/health", include_in_schema=False)
    @app.get("/api/v1/health", include_in_schema=False)
    async def ready():
        async def check(operation):
            if operation is None:
                return {"status": "disabled"}
            try:
                async with asyncio.timeout(2):
                    ok = await operation()
                return {"status": "ok" if ok else "down"}
            except TimeoutError:
                return {"status": "timeout"}
            except Exception:
                return {"status": "down"}

        async def mysql():
            async with app.state.resources.sql() as sql:
                return await sql.scalar(text("SELECT 1")) == 1

        async def alembic():
            async with app.state.resources.sql() as sql:
                revisions = await sql.scalars(text("SELECT version_num FROM alembic_version"))
                return set(revisions) == migration_heads()

        async def redis():
            return await app.state.cache.call("ping") is True

        async def mongo():
            response = await app.state.resources.mongo.command("ping")
            return response.get("ok") == 1

        async def s3():
            await storage_call(lambda: storage_client(False).head_bucket(Bucket=cfg.s3_bucket))
            return True

        probes = {"mysql": mysql, "alembic": alembic, "redis": redis,
                  "s3": s3, "mongo": mongo if cfg.mongo_url.strip() else None}
        services = dict(zip(probes, await asyncio.gather(*(check(probe) for probe in probes.values()))))
        healthy = all(result["status"] in {"ok", "disabled"} for result in services.values())
        return JSONResponse({"status": "ok" if healthy else "unavailable", "services": services},
                            status_code=200 if healthy else 503)

    return app


app = create_app()
