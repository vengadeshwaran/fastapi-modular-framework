"""Deployment readiness checks (``fastapi-modular check --deploy``).

Read-only: nothing is written, no database or Redis connection is opened. Messages only ever contain fixed wording,
setting *names* and booleans/counts: never a secret, a connection URL or raw exception text.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from fastapi_modular_framework.core.config import Settings, get_settings, resolve_env_files
from fastapi_modular_framework.framework.modules import MANIFEST, ModuleError, ModuleRegistry, resolve_activation

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

CHECK_IDS = (
    "environment",
    "jwt_secret",
    "debug",
    "docs",
    "auth_rate_limit",
    "memory_drivers",
    "cors",
    "production_consistency",
)
MIN_SECRET_LENGTH = 32


@dataclass(frozen=True, slots=True)
class DeployCheck:
    id: str
    title: str
    status: str
    message: str
    hint: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "status": self.status, "message": self.message, "hint": self.hint}


@dataclass(frozen=True, slots=True)
class DeployReport:
    environment: str
    checks: tuple[DeployCheck, ...] = field(default_factory=tuple)

    @property
    def summary(self) -> dict[str, int]:
        return {key.lower(): sum(1 for c in self.checks if c.status == key) for key in (PASS, WARN, FAIL)}

    @property
    def ok(self) -> bool:
        return self.summary["fail"] == 0

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "environment": self.environment,
            "ok": self.ok,
            "summary": self.summary,
            "checks": [c.as_dict() for c in self.checks],
        }


class _EnvironmentOnly(BaseSettings):
    """Reads just ENVIRONMENT (same sources as Settings) when the full configuration is invalid."""

    model_config = SettingsConfigDict(env_file_encoding="utf-8", case_sensitive=False, extra="ignore")
    ENVIRONMENT: str = "development"


def _fields(exc: ValidationError) -> str:
    names = sorted({str(err["loc"][0]) if err["loc"] else "settings" for err in exc.errors()})
    return ", ".join(names)


def load_settings() -> tuple[Settings | None, str, str | None]:
    """Return ``(settings, environment, load_problem)``.

    When the configuration is invalid (typically a production rule), a lenient copy is built with the environment
    forced to ``testing`` and the real environment restored, so each check can still report on its own.
    """
    try:
        settings = get_settings()
        return settings, settings.ENVIRONMENT, None
    except ValidationError as exc:
        problem = f"Configuration is invalid (setting names only): {_fields(exc)}."
        try:
            env = _EnvironmentOnly(_env_file=resolve_env_files()).ENVIRONMENT.strip().lower()
        except ValidationError:  # pragma: no cover - defensive
            env = "development"
        try:
            lenient = Settings(_env_file=resolve_env_files(), ENVIRONMENT="testing", DEBUG=False)  # DEBUG re-read below from the real sources
            lenient = _lenient_with_real_values(lenient, env)
        except ValidationError:
            return None, env, problem
        return lenient, env, problem


def _lenient_with_real_values(lenient: Settings, env: str) -> Settings:
    """Restore the real environment and the values the production validators would have rejected."""
    updates: dict[str, Any] = {"ENVIRONMENT": env}
    raw = _RawFlags(_env_file=resolve_env_files())
    updates["DEBUG"] = raw.DEBUG
    updates["CORS_ORIGINS"] = raw.CORS_ORIGINS
    return lenient.model_copy(update=updates)


class _RawFlags(BaseSettings):
    model_config = SettingsConfigDict(env_file_encoding="utf-8", case_sensitive=False, extra="ignore")
    DEBUG: bool = False
    CORS_ORIGINS: str = ""


class _Context:
    def __init__(self, settings: Settings, environment: str) -> None:
        self.settings = settings
        self.environment = environment
        self.production = environment == "production"
        self.nonprod_deployed = environment == "staging"
        self.plan: Any = None
        self.plan_problem: str | None = None
        try:
            self.plan = resolve_activation(settings, ModuleRegistry(MANIFEST))
        except ModuleError as exc:  # module errors name modules, settings and packages only
            self.plan_problem = f"Module activation failed: {exc}"

    def active(self, name: str) -> bool:
        return bool(self.plan and self.plan.is_active(name))

    def severity(self, strict: bool = True) -> str:
        """FAIL in production, WARN everywhere else."""
        return FAIL if (self.production and strict) else WARN


def _origins(settings: Settings) -> list[str]:
    return [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]


def _environment(ctx: _Context) -> DeployCheck:
    title = "Environment configuration"
    if ctx.plan_problem:
        return DeployCheck("environment", title, FAIL, ctx.plan_problem, "Run `python manage.py health` for details.")
    if ctx.environment in {"production", "staging"}:
        return DeployCheck("environment", title, PASS, f"ENVIRONMENT is '{ctx.environment}'.")
    return DeployCheck(
        "environment", title, WARN, f"ENVIRONMENT is '{ctx.environment}', which is not a deployment environment.",
        "Set ENVIRONMENT=production for production deployments.",
    )


def _jwt_secret(ctx: _Context) -> DeployCheck:
    title = "JWT secret"
    if not ctx.active("auth"):
        return DeployCheck("jwt_secret", title, PASS, "Not applicable: the auth module is not active.")
    s = ctx.settings
    if s.jwt_secret_is_placeholder:
        status = FAIL if ctx.environment in {"production", "staging"} else WARN
        return DeployCheck(
            "jwt_secret", title, status, "JWT_SECRET_KEY is a published placeholder value.",
            "Generate one: python -c \"import secrets; print(secrets.token_urlsafe(48))\"",
        )
    if len(s.JWT_SECRET_KEY.get_secret_value()) < MIN_SECRET_LENGTH:
        return DeployCheck(
            "jwt_secret", title, WARN, f"JWT_SECRET_KEY is shorter than {MIN_SECRET_LENGTH} characters.",
            "Use secrets.token_urlsafe(48).",
        )
    return DeployCheck("jwt_secret", title, PASS, "JWT_SECRET_KEY is a custom secret of sufficient length.")


def _debug(ctx: _Context) -> DeployCheck:
    title = "Debug mode"
    if ctx.settings.DEBUG:
        return DeployCheck("debug", title, ctx.severity(), "DEBUG is enabled.", "Set DEBUG=false.")
    return DeployCheck("debug", title, PASS, "DEBUG is disabled.")


def _docs(ctx: _Context) -> DeployCheck:
    title = "API documentation exposure"
    if ctx.production and ctx.settings.docs_enabled:
        return DeployCheck(
            "docs", title, WARN, "Swagger UI, ReDoc and /openapi.json are publicly served in production.",
            "Remove ENABLE_DOCS (or set it to false) unless this is intentional.",
        )
    return DeployCheck("docs", title, PASS, "Interactive API documentation is not exposed." if not ctx.settings.docs_enabled else "Documentation is enabled outside production.")


def _auth_rate_limit(ctx: _Context) -> DeployCheck:
    title = "Authentication rate limiting"
    if not ctx.active("auth"):
        return DeployCheck("auth_rate_limit", title, PASS, "Not applicable: the auth module is not active.")
    if ctx.settings.RATE_LIMIT_ENABLED and ctx.active("rate_limiting"):
        return DeployCheck("auth_rate_limit", title, PASS, "Rate limiting is enabled; login attempts are throttled per IP and per account.")
    return DeployCheck(
        "auth_rate_limit", title, ctx.severity(),
        "Authentication is active but rate limiting is not, so login can be brute-forced.",
        "Add 'rate_limiting' to FRAMEWORK_MODULES and set RATE_LIMIT_ENABLED=true (RATE_LIMIT_DRIVER=redis for several workers).",
    )


def _memory_drivers(ctx: _Context) -> DeployCheck:
    title = "Process-local (memory) drivers"
    s = ctx.settings
    memory: list[str] = []
    if ctx.active("cache") and s.CACHE_DRIVER == "memory":
        memory.append("CACHE_DRIVER=memory")
    if ctx.active("rate_limiting") and s.RATE_LIMIT_ENABLED and s.RATE_LIMIT_DRIVER == "memory":
        memory.append("RATE_LIMIT_DRIVER=memory")
    if ctx.active("scheduler") and s.SCHEDULER_ENABLED and s.SCHEDULER_LOCK_DRIVER == "memory":
        memory.append("SCHEDULER_LOCK_DRIVER=memory")
    if memory and ctx.production:
        return DeployCheck(
            "memory_drivers", title, WARN,
            f"{', '.join(memory)}: state is per process and not shared between workers or hosts.",
            "Use the redis (or database) driver when running more than one process.",
        )
    return DeployCheck("memory_drivers", title, PASS, "No process-local driver is a concern for this environment.")


def _cors(ctx: _Context) -> DeployCheck:
    title = "CORS"
    origins = _origins(ctx.settings)
    if "*" in origins:
        return DeployCheck("cors", title, ctx.severity(), "CORS_ORIGINS allows every origin.", "List the exact https origins.")
    if ctx.production and any(o.lower().startswith("http://") for o in origins):
        return DeployCheck("cors", title, WARN, "CORS_ORIGINS contains a non-https origin.", "Use https origins in production.")
    return DeployCheck("cors", title, PASS, f"{len(origins)} CORS origin(s) configured." if origins else "CORS is disabled.")


def _production_consistency(ctx: _Context) -> DeployCheck:
    title = "Production configuration consistency"
    if not ctx.production:
        return DeployCheck("production_consistency", title, PASS, "Not production: consistency rules apply to ENVIRONMENT=production.")
    s = ctx.settings
    problems: list[str] = []
    severity = WARN
    if ctx.active("database"):
        has_url = bool(s.DATABASE_URL and s.DATABASE_URL.get_secret_value().strip())
        if not has_url and not s.DATABASE_PASSWORD.get_secret_value():
            problems.append("no DATABASE_URL or DATABASE_PASSWORD is set")
            severity = FAIL
        elif has_url and s.DATABASE_URL.get_secret_value().strip().lower().startswith("sqlite"):  # only the scheme is read
            problems.append("the database is SQLite")
    if s.LOG_LEVEL == "DEBUG":
        problems.append("LOG_LEVEL is DEBUG")
    if problems:
        return DeployCheck(
            "production_consistency", title, severity, "Production uses an unsuitable configuration: " + "; ".join(problems) + ".",
            "Use a server database and LOG_LEVEL=INFO or higher.",
        )
    return DeployCheck("production_consistency", title, PASS, "Database and logging settings are consistent with production.")


_CHECKS: tuple[Callable[[_Context], DeployCheck], ...] = (
    _environment, _jwt_secret, _debug, _docs, _auth_rate_limit, _memory_drivers, _cors, _production_consistency,
)


def run_deploy_checks(settings: Settings | None = None, *, load_problem: str | None = None) -> DeployReport:
    """Evaluate every check. With ``settings=None`` the project configuration is loaded (leniently if invalid)."""
    environment: str
    if settings is None:
        settings, environment, load_problem = load_settings()
    else:
        environment = settings.ENVIRONMENT
    if settings is None:
        failed = tuple(
            DeployCheck(cid, cid, FAIL if cid == "environment" else WARN,
                        load_problem or "Configuration could not be loaded." if cid == "environment" else "Skipped: configuration is invalid.")
            for cid in CHECK_IDS
        )
        return DeployReport(environment, failed)
    ctx = _Context(settings, environment)
    checks = [check(ctx) for check in _CHECKS]
    if load_problem:
        first = checks[0]
        checks[0] = DeployCheck(first.id, first.title, FAIL, load_problem, "Fix the listed settings; run `python manage.py health`.")
    return DeployReport(environment, tuple(checks))
