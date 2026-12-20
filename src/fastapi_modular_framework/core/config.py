"""Application configuration management using Pydantic Settings."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re
from urllib.parse import quote_plus

from pydantic import (
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from typing import Annotated

from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

SETTINGS_FACTORY_ENV = "FRAMEWORK_SETTINGS_FACTORY"  # read from the process environment only
ALLOWED_ENVIRONMENTS = {"development", "testing", "staging", "production"}
ALLOWED_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
ALLOWED_LOG_FORMATS = {"auto", "console", "json"}
ALLOWED_CACHE_DRIVERS = {"memory", "redis"}
ALLOWED_EVENT_FAILURE_POLICIES = {"continue", "fail_fast"}
ALLOWED_QUEUE_DRIVERS = {"database", "redis"}
ALLOWED_SCHEDULER_LOCK_DRIVERS = {"database", "redis", "memory"}
ALLOWED_SCHEDULER_FAILURE_POLICIES = {"continue", "fail_fast"}
ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}
def jwt_secret_help(environment: str) -> str:
    """The configuration error for a placeholder JWT secret (never contains the secret itself)."""
    return (
        f"Insecure default JWT_SECRET_KEY is not allowed in {environment}: the published placeholder secret is only "
        "accepted when ENVIRONMENT is 'development' or 'testing'. Generate a private secret, for example "
        "python -c \"import secrets; print(secrets.token_urlsafe(48))\", and set it as JWT_SECRET_KEY in the "
        "environment or a secrets manager (never in version control)."
    )
INSECURE_JWT_SECRET_MARKERS = (
    "dev-only",
    "local-dev",
    "change-this",
    "changeme",
    "secret-key",
)


class Settings(BaseSettings):
    """Centralized application settings loaded from environment variables."""

    ENVIRONMENT: str = Field(default="development")
    APP_NAME: str = "FastAPI Learning"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    API_PREFIX: str = "/api/v1"
    # None = automatic: Swagger UI / ReDoc / OpenAPI are on everywhere except production. An explicit value always wins.
    ENABLE_DOCS: bool | None = None

    # Modular configuration. None (unset) = legacy mode: the *_ENABLED flags decide.
    # A list = explicit mode: exactly these modules (plus core and their required
    # dependencies). [] = core only. Env: JSON ('["database","auth"]', '[]') or CSV ('database,auth').
    FRAMEWORK_MODULES: Annotated[list[str] | None, NoDecode] = None
    # Project integration: "package.module:callable" returning the provider classes to use (see
    # app/framework/modules/project.py). None = the framework's own providers.
    FRAMEWORK_PROVIDER_FACTORY: str | None = None

    LOG_LEVEL: str = Field(default="INFO")
    # "auto" -> readable console logs in development/testing, JSON otherwise.
    LOG_FORMAT: str = Field(default="auto")

    # Comma-separated list of allowed CORS origins. Empty disables CORS.
    CORS_ORIGINS: str = ""
    CORS_ALLOW_CREDENTIALS: bool = False

    DATABASE_HOST: str = Field(default="localhost", min_length=1)
    DATABASE_PORT: int = Field(default=5432, ge=1, le=65535)
    DATABASE_NAME: str = Field(default="fastapi_learning", min_length=1)
    DATABASE_USER: str = Field(default="postgres", min_length=1)
    DATABASE_PASSWORD: SecretStr = Field(default=SecretStr(""))
    # Migrations: seconds to wait for the cross-instance migration lock, then the per-statement DDL lock wait (PostgreSQL only).
    MIGRATION_LOCK_TIMEOUT: int = Field(default=60, ge=1, le=3600)
    MIGRATION_DDL_LOCK_TIMEOUT: int = Field(default=10, ge=1, le=3600)
    DATABASE_URL: SecretStr | None = None

    # Cache. Redis settings are only used when CACHE_DRIVER=redis.
    CACHE_DRIVER: str = Field(default="memory")
    CACHE_PREFIX: str = Field(default="fastapi_learning")
    CACHE_DEFAULT_TTL: int = Field(default=300, ge=1, le=31_536_000)
    CACHE_MEMORY_MAX_ITEMS: int = Field(default=10_000, ge=1, le=10_000_000)
    REDIS_HOST: str = Field(default="localhost", min_length=1)
    REDIS_PORT: int = Field(default=6379, ge=1, le=65535)
    REDIS_DB: int = Field(default=0, ge=0, le=1023)
    REDIS_PASSWORD: SecretStr = Field(default=SecretStr(""))
    REDIS_SOCKET_TIMEOUT: float = Field(default=5.0, gt=0, le=300)

    # Events. See app/events/dispatcher.py for the dispatch policy.
    EVENTS_ENABLED: bool = True
    EVENT_AUTO_DISCOVERY: bool = False
    EVENT_LISTENER_FAILURE_POLICY: str = Field(default="continue")

    # Queue. Disabled by default; the redis driver reuses the REDIS_* settings.
    QUEUE_ENABLED: bool = False
    QUEUE_DRIVER: str = Field(default="database")
    QUEUE_DEFAULT: str = Field(default="default")
    QUEUE_RETRY_AFTER: int = Field(default=90, ge=0, le=86_400)
    QUEUE_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=100)
    QUEUE_WORKER_SLEEP: float = Field(default=3.0, gt=0, le=3600)
    QUEUE_JOB_TIMEOUT: int = Field(default=60, ge=1, le=86_400)

    # Scheduler. Disabled by default; the redis lock driver reuses the REDIS_* settings.
    SCHEDULER_ENABLED: bool = False
    SCHEDULER_TIMEZONE: str = Field(default="UTC")
    SCHEDULER_POLL_INTERVAL: float = Field(default=15.0, gt=0, le=3600)
    SCHEDULER_LOCK_DRIVER: str = Field(default="database")
    SCHEDULER_LOCK_TTL: int = Field(default=300, ge=5, le=86_400)
    SCHEDULER_HISTORY_ENABLED: bool = True
    SCHEDULER_HISTORY_RETENTION_DAYS: int = Field(default=30, ge=1, le=3650)
    SCHEDULER_TASK_TIMEOUT: int = Field(default=3600, ge=1, le=86_400)
    SCHEDULER_MISFIRE_GRACE: int = Field(default=60, ge=5, le=3600)
    SCHEDULER_FAILURE_POLICY: str = Field(default="continue")

    # Notifications. Disabled by default; every channel driver is optional and empty = channel off.
    NOTIFICATIONS_ENABLED: bool = False
    NOTIFICATION_DEFAULT_CHANNEL: str = Field(default="database")
    NOTIFICATION_QUEUE_ENABLED: bool = False
    NOTIFICATION_MAX_PAYLOAD_SIZE: int = Field(default=65_536, ge=1024, le=10_485_760)
    NOTIFICATION_DELIVERY_TIMEOUT: int = Field(default=15, ge=1, le=300)
    NOTIFICATION_TEMPLATE_DIR: str = Field(default="templates/notifications")
    MAIL_DRIVER: str = Field(default="")
    MAIL_HOST: str = Field(default="")
    MAIL_PORT: int = Field(default=587, ge=1, le=65535)
    MAIL_USERNAME: str = Field(default="")
    MAIL_PASSWORD: SecretStr = Field(default=SecretStr(""))
    MAIL_FROM_ADDRESS: str = Field(default="")
    MAIL_FROM_NAME: str = Field(default="")
    MAIL_USE_TLS: bool = True
    MAIL_USE_SSL: bool = False
    MAIL_TIMEOUT: int = Field(default=10, ge=1, le=300)
    MAIL_MAX_ATTACHMENT_SIZE: int = Field(default=5_242_880, ge=0, le=26_214_400)
    SMS_DRIVER: str = Field(default="")
    SMS_MAX_LENGTH: int = Field(default=1600, ge=1, le=10_000)
    PUSH_DRIVER: str = Field(default="")
    PUSH_FCM_CREDENTIALS_FILE: str = Field(default="")

    STORAGE_ENABLED: bool = False
    STORAGE_DEFAULT_DISK: str = Field(default="local")
    STORAGE_LOCAL_ROOT: str = Field(default="storage/app")
    STORAGE_PUBLIC_ROOT: str = Field(default="storage/app/public")
    STORAGE_PUBLIC_URL: str = Field(default="/storage")
    STORAGE_PUBLIC_LINK: str = Field(default="public/storage")
    STORAGE_TEMPORARY_URL_BASE: str = Field(default="/storage/temporary")
    STORAGE_SIGNING_KEY: SecretStr = Field(default=SecretStr(""))
    STORAGE_MAX_FILE_SIZE: int = Field(default=10_485_760, ge=1, le=5_368_709_120)
    STORAGE_ALLOWED_EXTENSIONS: str = Field(default="")
    STORAGE_ALLOWED_MIME_TYPES: str = Field(default="")
    STORAGE_S3_BUCKET: str = Field(default="")
    STORAGE_S3_REGION: str = Field(default="")
    STORAGE_S3_ENDPOINT: str = Field(default="")
    STORAGE_S3_ACCESS_KEY: SecretStr = Field(default=SecretStr(""))
    STORAGE_S3_SECRET_KEY: SecretStr = Field(default=SecretStr(""))
    STORAGE_S3_SESSION_TOKEN: SecretStr = Field(default=SecretStr(""))
    STORAGE_S3_PUBLIC_URL: str = Field(default="")
    STORAGE_S3_TIMEOUT: int = Field(default=15, ge=1, le=300)

    RATE_LIMIT_ENABLED: bool = False
    RATE_LIMIT_DRIVER: str = Field(default="memory")
    RATE_LIMIT_PREFIX: str = Field(default="fastapi_learning")
    RATE_LIMIT_DEFAULT_LIMIT: int = Field(default=100, ge=1, le=1_000_000)
    RATE_LIMIT_DEFAULT_PERIOD: int = Field(default=60, ge=1, le=604_800)
    RATE_LIMIT_FAIL_OPEN: bool = True
    RATE_LIMIT_EXCLUDED_PATHS: str = Field(default="")
    RATE_LIMIT_TRUSTED_PROXIES: str = Field(default="")
    RATE_LIMIT_HASH_IDENTIFIERS: bool = False
    RATE_LIMIT_MEMORY_MAX_KEYS: int = Field(default=100_000, ge=100, le=10_000_000)
    RATE_LIMIT_CLEANUP_INTERVAL: int = Field(default=60, ge=1, le=86_400)
    REDIS_RATE_LIMIT_TIMEOUT: float = Field(default=5.0, gt=0, le=60)

    JWT_SECRET_KEY: SecretStr = Field(
        default=SecretStr("dev-only-change-this-secret-key-at-least-32-chars")
    )
    JWT_ALGORITHM: str = Field(default="HS256")
    # Argon2id cost. Defaults are the argon2-cffi/RFC 9106 "low memory" profile. Existing hashes keep working and are
    # upgraded to these parameters the next time their owner signs in.
    ARGON2_TIME_COST: int = Field(default=3, ge=1, le=20)
    ARGON2_MEMORY_COST: int = Field(default=65_536, ge=8_192, le=4_194_304)  # KiB
    ARGON2_PARALLELISM: int = Field(default=4, ge=1, le=64)
    # Upper bound on simultaneous Argon2 operations per process (each uses ARGON2_MEMORY_COST KiB).
    PASSWORD_HASH_MAX_CONCURRENCY: int = Field(default=4, ge=1, le=256)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=15, ge=1, le=1440)
    REFRESH_TOKEN_EXPIRE_DAYS: int = Field(default=7, ge=1, le=365)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # a validation error must never echo a submitted (secret) value
    )

    @field_validator("FRAMEWORK_MODULES", mode="before")
    @classmethod
    def parse_framework_modules(cls, value: object) -> object:
        """Accept a list, a JSON array or a CSV string. Unset/blank -> None (legacy); '[]' -> []."""
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if text.startswith("["):
                try:
                    value = json.loads(text)
                except ValueError:
                    raise ValueError("FRAMEWORK_MODULES must be a JSON array of module names or a comma-separated list.") from None
            else:
                value = [part.strip() for part in text.split(",") if part.strip()]
        if isinstance(value, (list, tuple)):
            if not all(isinstance(v, str) for v in value):
                raise ValueError("FRAMEWORK_MODULES must contain module names (strings) only.")
            names = [v.strip() for v in value]
            bad = [n for n in names if not re.fullmatch(r"[a-z][a-z0-9_]*", n)]
            if bad:
                raise ValueError(f"FRAMEWORK_MODULES contains invalid module names: {bad}.")
            return names
        return value

    @field_validator("ENVIRONMENT")
    @classmethod
    def validate_environment(cls, value: str) -> str:
        """Ensure ENVIRONMENT is a recognized deployment stage."""
        env = value.strip().lower()
        if env not in ALLOWED_ENVIRONMENTS:
            raise ValueError(
                f"ENVIRONMENT must be one of {sorted(ALLOWED_ENVIRONMENTS)}."
            )
        return env

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Ensure LOG_LEVEL is a standard logging level name."""
        level = value.strip().upper()
        if level not in ALLOWED_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(ALLOWED_LOG_LEVELS)}.")
        return level

    @field_validator("LOG_FORMAT")
    @classmethod
    def validate_log_format(cls, value: str) -> str:
        """Ensure LOG_FORMAT is a supported formatter name."""
        fmt = value.strip().lower()
        if fmt not in ALLOWED_LOG_FORMATS:
            raise ValueError(f"LOG_FORMAT must be one of {sorted(ALLOWED_LOG_FORMATS)}.")
        return fmt

    @field_validator("DATABASE_HOST", "DATABASE_NAME", "DATABASE_USER")
    @classmethod
    def validate_non_blank(cls, value: str) -> str:
        """Ensure required database string settings are not blank."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Database configuration value cannot be blank.")
        return stripped

    @field_validator("FRAMEWORK_PROVIDER_FACTORY")
    @classmethod
    def validate_provider_factory(cls, value: str | None) -> str | None:
        """None/blank = framework providers; otherwise a ``package.module:callable`` path."""
        if value is None or not value.strip():
            return None
        from fastapi_modular_framework.framework.modules.project import DOTTED_PATH

        if not DOTTED_PATH.fullmatch(value.strip()):
            raise ValueError("FRAMEWORK_PROVIDER_FACTORY must look like 'package.module:callable'.")
        return value.strip()

    @field_validator("CACHE_DRIVER")
    @classmethod
    def validate_cache_driver(cls, value: str) -> str:
        """Ensure CACHE_DRIVER names a supported driver."""
        driver = value.strip().lower()
        if driver not in ALLOWED_CACHE_DRIVERS:
            raise ValueError(f"CACHE_DRIVER must be one of {sorted(ALLOWED_CACHE_DRIVERS)}.")
        return driver

    @field_validator("CACHE_PREFIX")
    @classmethod
    def validate_cache_prefix(cls, value: str) -> str:
        """Ensure the prefix is safe to embed in every cache key."""
        prefix = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", prefix):
            raise ValueError(
                "CACHE_PREFIX must be 1-64 characters of letters, digits, '_', '-' or '.'."
            )
        return prefix

    @field_validator("EVENT_LISTENER_FAILURE_POLICY")
    @classmethod
    def validate_event_failure_policy(cls, value: str) -> str:
        """Ensure the listener failure policy is supported."""
        policy = value.strip().lower()
        if policy not in ALLOWED_EVENT_FAILURE_POLICIES:
            raise ValueError(
                f"EVENT_LISTENER_FAILURE_POLICY must be one of {sorted(ALLOWED_EVENT_FAILURE_POLICIES)}."
            )
        return policy

    @field_validator("QUEUE_DRIVER")
    @classmethod
    def validate_queue_driver(cls, value: str) -> str:
        """Ensure QUEUE_DRIVER names a supported driver."""
        driver = value.strip().lower()
        if driver not in ALLOWED_QUEUE_DRIVERS:
            raise ValueError(f"QUEUE_DRIVER must be one of {sorted(ALLOWED_QUEUE_DRIVERS)}.")
        return driver

    @field_validator("QUEUE_DEFAULT")
    @classmethod
    def validate_queue_default(cls, value: str) -> str:
        """Ensure the default queue name is safe."""
        name = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", name):
            raise ValueError(
                "QUEUE_DEFAULT must be 1-64 characters of letters, digits, '_', '-' or '.'."
            )
        return name

    @field_validator("SCHEDULER_TIMEZONE")
    @classmethod
    def validate_scheduler_timezone(cls, value: str) -> str:
        """Ensure SCHEDULER_TIMEZONE is a known IANA timezone name."""
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        name = value.strip()
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ValueError(
                "SCHEDULER_TIMEZONE must be an IANA timezone name such as 'UTC' or 'Europe/Berlin' "
                "(on Windows, `pip install tzdata`)."
            ) from None
        return name

    @field_validator("SCHEDULER_LOCK_DRIVER")
    @classmethod
    def validate_scheduler_lock_driver(cls, value: str) -> str:
        """Ensure SCHEDULER_LOCK_DRIVER names a supported lock backend."""
        driver = value.strip().lower()
        if driver not in ALLOWED_SCHEDULER_LOCK_DRIVERS:
            raise ValueError(
                f"SCHEDULER_LOCK_DRIVER must be one of {sorted(ALLOWED_SCHEDULER_LOCK_DRIVERS)}."
            )
        return driver

    @field_validator("SCHEDULER_FAILURE_POLICY")
    @classmethod
    def validate_scheduler_failure_policy(cls, value: str) -> str:
        """Ensure SCHEDULER_FAILURE_POLICY is a known policy."""
        policy = value.strip().lower()
        if policy not in ALLOWED_SCHEDULER_FAILURE_POLICIES:
            raise ValueError(
                f"SCHEDULER_FAILURE_POLICY must be one of {sorted(ALLOWED_SCHEDULER_FAILURE_POLICIES)}."
            )
        return policy

    @model_validator(mode="after")
    def validate_scheduler_timing(self) -> "Settings":
        """Polling must be at least as frequent as the misfire grace, or occurrences are missed."""
        if self.SCHEDULER_POLL_INTERVAL > self.SCHEDULER_MISFIRE_GRACE:
            raise ValueError(
                "SCHEDULER_POLL_INTERVAL must not exceed SCHEDULER_MISFIRE_GRACE "
                "(a due task could be missed between two polls)."
            )
        return self

    @field_validator("NOTIFICATION_DEFAULT_CHANNEL")
    @classmethod
    def validate_notification_default_channel(cls, value: str) -> str:
        """Ensure the default channel is a safe channel name."""
        name = value.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
            raise ValueError("NOTIFICATION_DEFAULT_CHANNEL must be a channel name such as 'database' or 'mail'.")
        return name

    @field_validator("MAIL_DRIVER", "SMS_DRIVER", "PUSH_DRIVER")
    @classmethod
    def validate_notification_driver_name(cls, value: str) -> str:
        """Empty disables the channel; otherwise a simple lowercase driver name."""
        name = value.strip().lower()
        if name and not re.fullmatch(r"[a-z][a-z0-9_\-]{0,31}", name):
            raise ValueError("Driver names must be 1-32 characters of lowercase letters, digits, '_' or '-'.")
        return name

    @model_validator(mode="after")
    def validate_notifications(self) -> "Settings":
        """Cross-field checks for the notification and mail settings."""
        if self.NOTIFICATION_QUEUE_ENABLED and not self.QUEUE_ENABLED:
            raise ValueError("NOTIFICATION_QUEUE_ENABLED requires QUEUE_ENABLED=true.")
        if self.MAIL_USE_TLS and self.MAIL_USE_SSL:
            raise ValueError("MAIL_USE_TLS (STARTTLS) and MAIL_USE_SSL (implicit TLS) cannot both be enabled.")
        if self.MAIL_DRIVER == "smtp":
            if not self.MAIL_HOST.strip():
                raise ValueError("MAIL_HOST is required when MAIL_DRIVER=smtp.")
            if not self.MAIL_FROM_ADDRESS.strip():
                raise ValueError("MAIL_FROM_ADDRESS is required when MAIL_DRIVER=smtp.")
            if bool(self.MAIL_USERNAME) != bool(self.MAIL_PASSWORD.get_secret_value()):
                raise ValueError("MAIL_USERNAME and MAIL_PASSWORD must be set together.")
        if self.MAIL_FROM_ADDRESS.strip():
            from email_validator import EmailNotValidError, validate_email

            try:
                validate_email(self.MAIL_FROM_ADDRESS.strip(), check_deliverability=False)
            except EmailNotValidError:
                raise ValueError("MAIL_FROM_ADDRESS is not a valid email address.") from None
        if "\r" in self.MAIL_FROM_NAME or "\n" in self.MAIL_FROM_NAME:
            raise ValueError("MAIL_FROM_NAME must not contain line breaks.")
        return self

    @field_validator("STORAGE_DEFAULT_DISK")
    @classmethod
    def validate_storage_default_disk(cls, value: str) -> str:
        name = value.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_\-]{0,31}", name):
            raise ValueError("STORAGE_DEFAULT_DISK must be 1-32 characters of lowercase letters, digits, '_' or '-'.")
        return name

    @model_validator(mode="after")
    def validate_storage(self) -> "Settings":
        """Cross-field checks for the storage settings (never echoes secret values)."""
        for name in ("STORAGE_LOCAL_ROOT", "STORAGE_PUBLIC_ROOT", "STORAGE_PUBLIC_LINK"):
            value = getattr(self, name)
            if not value.strip() or "\x00" in value:
                raise ValueError(f"{name} must be a non-empty path without NUL characters.")
        if Path(self.STORAGE_LOCAL_ROOT).resolve() == Path(self.STORAGE_PUBLIC_ROOT).resolve():
            raise ValueError("STORAGE_LOCAL_ROOT and STORAGE_PUBLIC_ROOT must be different directories.")
        for name in ("STORAGE_PUBLIC_URL", "STORAGE_TEMPORARY_URL_BASE"):
            value = getattr(self, name)
            if not value.startswith("/") and not re.match(r"https?://[^/@\s]+(/|$)", value):
                raise ValueError(f"{name} must be an absolute path (/storage) or an http(s) URL without credentials.")
        signing = self.STORAGE_SIGNING_KEY.get_secret_value()
        if signing and len(signing) < 32:
            raise ValueError("STORAGE_SIGNING_KEY must be at least 32 characters (or leave it empty to derive one from JWT_SECRET_KEY).")
        for name in ("STORAGE_ALLOWED_EXTENSIONS", "STORAGE_ALLOWED_MIME_TYPES"):
            for item in self._csv(getattr(self, name)):
                if not re.fullmatch(r"\.?[a-z0-9][a-z0-9.+/\-]{0,99}", item):
                    raise ValueError(f"{name} contains an invalid entry; use comma-separated lowercase values.")
        if self.STORAGE_S3_BUCKET and not re.fullmatch(r"[a-z0-9][a-z0-9.\-]{1,61}[a-z0-9]", self.STORAGE_S3_BUCKET):
            raise ValueError("STORAGE_S3_BUCKET is not a valid bucket name.")
        for name in ("STORAGE_S3_ENDPOINT", "STORAGE_S3_PUBLIC_URL"):
            value = getattr(self, name)
            if value and not re.fullmatch(r"https?://[^/@\s]+(:\d+)?(/\S*)?", value):
                raise ValueError(f"{name} must be an http(s) URL without embedded credentials.")
        if bool(self.STORAGE_S3_ACCESS_KEY.get_secret_value()) != bool(self.STORAGE_S3_SECRET_KEY.get_secret_value()):
            raise ValueError("STORAGE_S3_ACCESS_KEY and STORAGE_S3_SECRET_KEY must be set together.")
        if self.STORAGE_S3_SESSION_TOKEN.get_secret_value() and not self.STORAGE_S3_ACCESS_KEY.get_secret_value():
            raise ValueError("STORAGE_S3_SESSION_TOKEN requires STORAGE_S3_ACCESS_KEY and STORAGE_S3_SECRET_KEY.")
        if self.STORAGE_DEFAULT_DISK == "s3" and not self.STORAGE_S3_BUCKET:
            raise ValueError("STORAGE_DEFAULT_DISK=s3 requires STORAGE_S3_BUCKET.")
        return self

    @staticmethod
    def _csv(value: str) -> list[str]:
        return [v.strip().lower() for v in value.split(",") if v.strip()]

    @property
    def storage_allowed_extensions(self) -> list[str]:
        """STORAGE_ALLOWED_EXTENSIONS as a cleaned list (leading dots removed)."""
        return [v.lstrip(".") for v in self._csv(self.STORAGE_ALLOWED_EXTENSIONS)]

    @property
    def storage_allowed_mime_types(self) -> list[str]:
        return self._csv(self.STORAGE_ALLOWED_MIME_TYPES)

    @field_validator("RATE_LIMIT_DRIVER")
    @classmethod
    def validate_rate_limit_driver(cls, value: str) -> str:
        driver = value.strip().lower()
        if driver not in {"memory", "redis"}:
            raise ValueError("RATE_LIMIT_DRIVER must be one of ['memory', 'redis'].")
        return driver

    @field_validator("RATE_LIMIT_PREFIX")
    @classmethod
    def validate_rate_limit_prefix(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,64}", value):
            raise ValueError("RATE_LIMIT_PREFIX must be 1-64 characters of letters, digits, '_', '-' or '.'.")
        return value

    @model_validator(mode="after")
    def validate_rate_limit(self) -> "Settings":
        """Excluded paths must be absolute paths; trusted proxies must be explicit addresses/networks."""
        import ipaddress

        for path in self._csv_raw(self.RATE_LIMIT_EXCLUDED_PATHS):
            if not path.startswith("/") or "\x00" in path or "?" in path or len(path) > 200:
                raise ValueError("RATE_LIMIT_EXCLUDED_PATHS entries must be absolute URL paths such as /status.")
        for item in self._csv_raw(self.RATE_LIMIT_TRUSTED_PROXIES):
            try:
                network = ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ValueError("RATE_LIMIT_TRUSTED_PROXIES must be comma-separated IP addresses or CIDR networks.") from None
            if network.prefixlen == 0:
                raise ValueError("RATE_LIMIT_TRUSTED_PROXIES must not trust every address (a /0 network would let anyone spoof client IPs).")
        return self

    @staticmethod
    def _csv_raw(value: str) -> list[str]:
        return [v.strip() for v in value.split(",") if v.strip()]

    @property
    def rate_limit_excluded_paths(self) -> list[str]:
        """Health and documentation endpoints plus RATE_LIMIT_EXCLUDED_PATHS (trailing slashes removed)."""
        built_in = [f"{self.API_PREFIX.rstrip('/')}/health", "/docs", "/redoc", "/openapi.json"]
        extra = [p.rstrip("/") or "/" for p in self._csv_raw(self.RATE_LIMIT_EXCLUDED_PATHS)]
        return list(dict.fromkeys(built_in + extra))

    @property
    def rate_limit_trusted_proxies(self) -> list[str]:
        return self._csv_raw(self.RATE_LIMIT_TRUSTED_PROXIES)

    @field_validator("REDIS_HOST")
    @classmethod
    def validate_redis_host(cls, value: str) -> str:
        """Ensure REDIS_HOST is not blank."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("REDIS_HOST cannot be blank.")
        return stripped

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def validate_jwt_secret_key(cls, value: SecretStr) -> SecretStr:
        """Ensure JWT secret key is non-empty and at least 32 characters."""
        secret = value.get_secret_value().strip()
        if len(secret) < 32:
            raise ValueError(
                "JWT_SECRET_KEY must be at least 32 characters long."
            )
        return SecretStr(secret)

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_jwt_algorithm(cls, value: str) -> str:
        """Ensure JWT signing algorithm is explicitly allowlisted."""
        alg = value.strip().upper()
        if alg not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError(
                f"JWT_ALGORITHM must be one of {sorted(ALLOWED_JWT_ALGORITHMS)}."
            )
        return alg

    def _modules_requiring_secrets(self) -> tuple[bool, bool]:
        """(needs database credentials, needs a secure JWT secret) for production validation.

        Legacy mode (``FRAMEWORK_MODULES`` unset) keeps the historic behaviour: both are always required.
        Explicit mode asks the module registry which modules run: ``database`` needs credentials, ``auth``
        needs the JWT secret (and, through its dependencies, the database). If the module list cannot be
        resolved the strict answer is returned; the activation step then reports the real error.
        Nothing is imported except the metadata-only registry; no provider is loaded.
        """
        if self.FRAMEWORK_MODULES is None:
            return True, True
        try:
            from fastapi_modular_framework.framework.modules import MANIFEST, ModuleError, ModuleRegistry

            try:
                active = ModuleRegistry(MANIFEST).resolve(
                    self.FRAMEWORK_MODULES, include_dependencies=True, include_development=True
                )
            except ModuleError:
                return True, True
        except ImportError:  # pragma: no cover - defensive: never weaken validation
            return True, True
        return "database" in active, "auth" in active

    @property
    def jwt_secret_is_placeholder(self) -> bool:
        """True when the secret is the published default or contains an obvious placeholder marker."""
        secret = self.JWT_SECRET_KEY.get_secret_value().lower()
        return any(marker in secret for marker in INSECURE_JWT_SECRET_MARKERS)

    @model_validator(mode="after")
    def validate_staging_secret(self) -> "Settings":
        """The published placeholder secret is only acceptable in development and testing."""
        if self.ENVIRONMENT == "staging" and self._modules_requiring_secrets()[1] and self.jwt_secret_is_placeholder:
            raise ValueError(jwt_secret_help("staging"))
        return self

    @model_validator(mode="after")
    def validate_production_security(self) -> "Settings":
        """Reject insecure or incomplete configuration in production.

        Always enforced: DEBUG off, no wildcard CORS. Module-dependent: database credentials (when the
        database module runs) and a secure JWT secret (when auth runs); see ``_modules_requiring_secrets``.
        """
        if self.ENVIRONMENT != "production":
            return self

        needs_database, needs_jwt = self._modules_requiring_secrets()
        if needs_jwt and self.jwt_secret_is_placeholder:
            raise ValueError(jwt_secret_help("production"))
        if self.DEBUG:
            raise ValueError("DEBUG must be disabled in production.")
        if needs_database:
            has_database_url = bool(
                self.DATABASE_URL and self.DATABASE_URL.get_secret_value().strip()
            )
            if not has_database_url and not self.DATABASE_PASSWORD.get_secret_value():
                raise ValueError(
                    "DATABASE_PASSWORD (or DATABASE_URL) is required in production."
                )
        if "*" in self.cors_origins:
            raise ValueError("Wildcard CORS_ORIGINS is not allowed in production.")
        return self

    @model_validator(mode="after")
    def validate_cors(self) -> "Settings":
        """Reject credentialed CORS with a wildcard origin (browsers forbid it)."""
        if self.CORS_ALLOW_CREDENTIALS and "*" in self.cors_origins:
            raise ValueError(
                "CORS_ALLOW_CREDENTIALS cannot be combined with wildcard CORS_ORIGINS."
            )
        return self

    @property
    def cors_origins(self) -> list[str]:
        """Return CORS_ORIGINS as a cleaned list."""
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def docs_enabled(self) -> bool:
        """Whether Swagger UI, ReDoc and the OpenAPI document are served (off in production unless ENABLE_DOCS=true)."""
        if self.ENABLE_DOCS is not None:
            return self.ENABLE_DOCS
        return not self.is_production

    @property
    def is_production(self) -> bool:
        """Return True when running in the production environment."""
        return self.ENVIRONMENT == "production"

    @property
    def is_testing(self) -> bool:
        """Return True when running in the testing environment."""
        return self.ENVIRONMENT == "testing"

    @property
    def resolved_log_format(self) -> str:
        """Resolve LOG_FORMAT=auto to a concrete formatter name."""
        if self.LOG_FORMAT != "auto":
            return self.LOG_FORMAT
        return "console" if self.ENVIRONMENT in {"development", "testing"} else "json"

    # A plain property (not a pydantic computed_field) so the password-bearing
    # URL never appears in repr(), model_dump() or logs.
    @property
    def sqlalchemy_database_url(self) -> str:
        """Build the PostgreSQL SQLAlchemy connection URL safely."""
        if self.DATABASE_URL is not None:
            explicit_url = self.DATABASE_URL.get_secret_value().strip()
            if explicit_url:
                return explicit_url

        user = quote_plus(self.DATABASE_USER)
        password = quote_plus(self.DATABASE_PASSWORD.get_secret_value())
        auth = f"{user}:{password}" if password else user
        return (
            f"postgresql+psycopg://{auth}@"
            f"{self.DATABASE_HOST}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"
        )

    def safe_summary(self) -> dict[str, str | int | bool]:
        """Return non-sensitive settings suitable for startup logging."""
        return {
            "environment": self.ENVIRONMENT,
            "app_name": self.APP_NAME,
            "app_version": self.APP_VERSION,
            "debug": self.DEBUG,
            "log_level": self.LOG_LEVEL,
            "log_format": self.resolved_log_format,
            "database_host": self.DATABASE_HOST,
            "database_name": self.DATABASE_NAME,
            "cors_origins": len(self.cors_origins),
        }


def resolve_env_files() -> tuple[Path, ...]:
    """Return ``.env`` plus the optional ``.env.<ENVIRONMENT>`` override file.

    Later files override earlier ones; real environment variables always win.
    """
    environment = os.environ.get("ENVIRONMENT", "development").strip().lower()
    return (Path(".env"), Path(f".env.{environment}"))


@lru_cache
def get_settings() -> Settings:
    """Return a cached settings instance."""
    factory = os.environ.get(SETTINGS_FACTORY_ENV)
    if factory:  # a project supplies its own (sub)class of Settings: same object for the web app and the CLI
        from fastapi_modular_framework.framework.modules.project import load_factory

        result = load_factory(factory, "settings factory")()
        if not isinstance(result, Settings):
            from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError

            raise InvalidModuleConfigurationError(f"Settings factory '{factory}' must return a Settings instance.")
        # CLI commands read the *_ENABLED flags directly; in explicit module mode they must reflect the module set,
        # exactly as they do for the application (a copy: the project's own object is not modified).
        from fastapi_modular_framework.framework.modules import MANIFEST, ModuleRegistry, resolve_activation

        return resolve_activation(result, ModuleRegistry(MANIFEST)).settings  # type: ignore[no-any-return]
    return Settings(_env_file=resolve_env_files())


settings = get_settings()
