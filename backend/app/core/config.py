from functools import lru_cache
import re
from typing import Literal
from urllib.parse import unquote, urlsplit
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def strong_secret(value, minimum=24):
    return bool(value and len(value.encode()) >= minimum and len(set(value)) >= 12
                and value == value.strip() and not re.fullmatch(r"(.{1,24})\1+", value)
                and not re.search(r"replace|change.?me|development|example|password|placeholder", value, re.I))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True, populate_by_name=True)
    environment: Literal["development", "production"] = Field(default="development", validation_alias=AliasChoices("APP_ENV", "ENVIRONMENT"))
    app_domain: str | None = None
    debug: bool = False
    mysql_root_password: SecretStr | None = None
    mongo_initdb_root_password: SecretStr | None = None
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: SecretStr | None = None
    smtp_from: str = ""
    smtp_use_tls: bool = True
    telegram_bot_token: SecretStr | None = None
    reminder_cron_secret: SecretStr | None = None
    sentry_dsn: str = ""
    sentry_environment: str = ""
    sentry_traces_sample_rate: float = Field(default=0, ge=0, le=1)
    ai_daily_quota_per_user: int = Field(default=30, ge=1, le=10000)
    backup_s3_bucket: str = ""
    backup_s3_prefix: str = "backups"
    backup_s3_retention_days: int = Field(default=30, ge=1)
    trust_proxy: bool | None = None
    trusted_proxy_ips: list[str] = ["127.0.0.1", "::1"]
    rate_limit_max_keys: int = Field(default=50000, ge=1, le=50000)
    force_https: bool = False
    max_inflight_requests: int = Field(default=100, ge=1, le=200)
    max_header_bytes: int = Field(default=16384, ge=1024, le=65536)
    api_requests_per_minute: int = Field(default=120, ge=1, le=10000)
    auth_requests_per_minute: int = Field(default=5, ge=1, le=10000)
    ai_requests_per_minute: int = Field(default=10, ge=1, le=10000)
    ai_requests_per_hour: int = Field(default=60, ge=1, le=10000)
    receipt_requests_per_minute: int = Field(default=10, ge=1, le=10000)
    mysql_url: str = Field(validation_alias=AliasChoices("DATABASE_URL", "MYSQL_URL"))
    database_read_url: str | None = None
    redis_url: str | None = "redis://127.0.0.1:6379/0"
    redis_namespace: str = "shared-living:v1"
    write_requests_per_minute: int = Field(default=60, ge=1, le=10000)
    db_query_timeout_ms: int = Field(default=5000, ge=100, le=60000)
    request_timeout_seconds: int = Field(default=45, ge=1, le=300)
    mysql_pool_size: int = Field(default=6, ge=1, le=30)
    mysql_max_overflow: int = Field(default=6, ge=0, le=30)
    mongo_pool_size: int = Field(default=15, ge=2, le=50)
    mongo_url: str
    mongo_database: str = "dorm"
    jwt_secret: SecretStr = Field(validation_alias=AliasChoices("JWT_SECRET", "SECRET_KEY"))
    owner_username: str
    cors_origins: list[str] = []
    s3_endpoint: str
    s3_public_endpoint: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str = "dorm"
    s3_access_key: SecretStr
    s3_secret_key: SecretStr
    legacy_room: bool = False
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None

    @field_validator("jwt_secret")
    @classmethod
    def strong_signing_key(cls, value):
        key = value.get_secret_value()
        if (len(key.encode()) < 32 or len(set(key)) < 12 or key != key.strip()
                or re.fullmatch(r"(.{1,24})\1+", key)
                or any(marker in key.lower() for marker in ("replace-me", "changeme", "change-me", "development-only"))):
            raise ValueError("Set a unique random JWT signing key of at least 32 bytes")
        return value

    @field_validator("cors_origins")
    @classmethod
    def explicit_origins(cls, origins):
        for origin in origins:
            url = urlsplit(origin)
            if (url.scheme not in {"http", "https", "tauri"} or not url.hostname or url.username
                    or url.password or url.path or url.query or url.fragment or "*" in origin):
                raise ValueError("CORS origins must be explicit origins")
        return origins

    @field_validator("s3_endpoint", "s3_public_endpoint")
    @classmethod
    def storage_endpoint(cls, value):
        if value is None:
            return None
        url = urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.path.rstrip("/") not in {"", "/storage/v1/s3"}):
            raise ValueError("Use an HTTP(S) storage endpoint or the Supabase S3 path")
        return value.rstrip("/")

    @model_validator(mode="after")
    def production_guard(self):
        if self.trust_proxy is None:
            self.trust_proxy = self.environment == "production"
        if self.environment == "development":
            self.cors_origins = list(dict.fromkeys([*self.cors_origins,
                "http://127.0.0.1:1420", "http://localhost:1420"]))
            return self
        if self.debug:
            raise ValueError("DEBUG must be off in production")
        if not self.app_domain or not re.fullmatch(
                r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*", self.app_domain):
            raise ValueError("Set APP_DOMAIN to a DNS hostname")
        if self.cors_origins != [f"https://{self.app_domain}"]:
            raise ValueError("Production CORS must be limited to https://APP_DOMAIN")
        self.force_https = True
        try:
            mysql = make_url(self.mysql_url)
            mongo = urlsplit(self.mongo_url)
            redis = urlsplit(self.redis_url or "")
            db_passwords = [mysql.password, unquote(mongo.password or ""), unquote(redis.password or "")]
        except (ArgumentError, ValueError, TypeError):
            raise ValueError("Invalid production database connection settings") from None
        if (mysql.drivername != "mysql+aiomysql" or not mysql.host or not mysql.database or not mysql.username
                or mysql.username.lower() == "root" or mongo.scheme not in {"mongodb", "mongodb+srv"}
                or not mongo.hostname or not mongo.username or redis.scheme not in {"redis", "rediss"} or not redis.hostname):
            raise ValueError("Configure authenticated MySQL, MongoDB and Redis connections")
        roots = [secret.get_secret_value() for secret in (self.mysql_root_password, self.mongo_initdb_root_password)
                 if secret is not None]
        passwords = db_passwords + roots
        if not all(strong_secret(value) for value in passwords) or len(set(passwords)) != len(passwords):
            raise ValueError("Use distinct random database and Redis passwords of at least 24 bytes")
        if (not strong_secret(self.s3_access_key.get_secret_value(), 16)
                or not strong_secret(self.s3_secret_key.get_secret_value())):
            raise ValueError("Set dedicated production S3 credentials")
        public_endpoint = self.s3_public_endpoint or self.s3_endpoint
        if (
            not (self.s3_endpoint.startswith("https://") or self.s3_endpoint == "http://minio:9000")
            or not public_endpoint.startswith("https://")
            or not self.s3_bucket.strip()
        ):
            raise ValueError("Production needs a private bucket and HTTPS storage")
        if self.smtp_host and (not self.smtp_use_tls or not self.smtp_user or not self.smtp_from
                               or not self.smtp_password or not self.smtp_password.get_secret_value().strip()):
            raise ValueError("Configured production SMTP requires TLS and sender credentials")
        return self


settings = lru_cache(Settings)
