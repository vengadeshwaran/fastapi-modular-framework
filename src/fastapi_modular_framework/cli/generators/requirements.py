"""Runtime requirements of a generated project, derived from its selected modules.

The module manifest (``ModuleSpec.extra_dependencies``) lists every third-party *distribution* a module can
use, but it has no version constraints and does not say which of them the default configuration really needs.
This file classifies them from an audit of the actual imports (see ``docs/architecture/project-generator.md``):

* ``MODULE_RUNTIME``: distributions the module needs with its default configuration (they are imported when
  the module is active). Only these are written to ``requirements.txt``.
* everything else in ``extra_dependencies`` is an *optional integration* (a non-default driver such as Redis
  or S3). It is never installed implicitly; ``requirements.txt`` only mentions it in a comment.

Import names differ from distribution names (``jwt`` -> ``PyJWT``, ``argon2`` -> ``argon2-cffi``,
``firebase_admin`` -> ``firebase-admin``, ``psycopg`` -> ``psycopg[binary]``): ``DISTRIBUTIONS`` is keyed by
the *distribution* name used in the manifest. Nothing here imports a third-party package or a provider.
"""

from collections.abc import Iterable, Mapping
import re

from fastapi_modular_framework._version import __version__
from fastapi_modular_framework.cli.utils.errors import ProjectGenerationError
from fastapi_modular_framework.framework.modules.drivers import PACKAGE_RULES
from fastapi_modular_framework.framework.modules.manifest import MANIFEST

CORE_MODULE = "core"


def canonical(name: str) -> str:
    """PEP 503 normalised distribution name (``PyJWT`` == ``pyjwt``, ``argon2_cffi`` == ``argon2-cffi``)."""
    return re.sub(r"[-_.]+", "-", name).lower()


#: Requirement line for each distribution (canonical name -> pinned range). Existing constraints of the
#: framework's own requirements.txt are preserved; the rest are bounded to the next major version.
DISTRIBUTIONS: Mapping[str, str] = {
    "sqlalchemy": "SQLAlchemy>=2.0.30,<2.1.0",
    "alembic": "alembic>=1.13.0,<2.0.0",
    "psycopg": "psycopg[binary]>=3.1.0,<4.0.0",
    "argon2-cffi": "argon2-cffi>=23.1.0,<26.0.0",
    "pyjwt": "PyJWT>=2.15.0,<3.0.0",
    "email-validator": "email-validator>=2.1.0,<3.0.0",
    "cronsim": "cronsim>=2.5,<3.0",
    "redis": "redis>=5.0.0,<8.0.0",
    "boto3": "boto3>=1.34.0,<2.0.0",
    "jinja2": "Jinja2>=3.1.6,<4.0.0",
    "firebase-admin": "firebase-admin>=6.5.0,<8.0.0",
}

#: Always installed: what the framework core needs (no optional integrations).
CORE_REQUIREMENTS: tuple[str, ...] = (
    "fastapi>=0.115.0,<1.0.0",
    "uvicorn[standard]>=0.30.0,<1.0.0",
    "pydantic>=2.7.0,<3.0.0",
    "pydantic-settings>=2.2.0,<3.0.0",
    "typer>=0.12.0,<1.0.0",
    "rich>=13.0.0,<16.0.0",
    "python-dotenv>=1.0.0,<2.0.0",
)

#: Test tooling. Kept apart from the runtime requirements (own section of requirements.txt).
DEVELOPMENT_REQUIREMENTS: tuple[str, ...] = (
    "pytest>=8.0.0,<10.0.0",
    "httpx2>=2.18.0,<3.0.0",
    "httpx>=0.27.0,<1.0.0",
)

#: Distributions imported by each module with its default configuration (audited; see the module docstring).
#: ``database``: ``psycopg`` is the default PostgreSQL driver (the default ``DATABASE_URL`` is ``postgresql+psycopg``).
#: ``auth``: ``email-validator`` backs pydantic's ``EmailStr``. ``rate_limiting``: JWT claims are read for keys.
MODULE_RUNTIME: Mapping[str, tuple[str, ...]] = {
    "core": (),
    "database": ("SQLAlchemy", "alembic", "psycopg"),
    "auth": ("argon2-cffi", "PyJWT", "email-validator"),
    "cache": (),  # memory driver
    "queue": (),  # database driver (needs the database module) - redis is added when it is used instead
    "scheduler": ("cronsim",),  # database lock driver (the module requires database)
    "notifications": ("email-validator",),  # database channel; mail/SMS/push integrations are optional
    "storage": (),  # local disk
    "rate_limiting": ("PyJWT",),  # memory driver
    "events": (),
}

#: Distributions of a module that only the *effective configuration* needs: (module, distribution) -> predicate on the
#: effective ``DATABASE_URL``. The default configuration (no URL) is PostgreSQL with psycopg, so they are listed in
#: ``MODULE_RUNTIME`` and removed again by :func:`module_runtime` for a URL that does not use that driver.
CONDITIONAL_RUNTIME: Mapping[tuple[str, str], str] = {("database", "psycopg"): "postgresql+psycopg"}


def database_driver(url: str | None) -> str:
    """The SQLAlchemy ``dialect+driver`` of ``url`` (lower case); the default PostgreSQL/psycopg when there is none.

    Only the scheme is read: the URL (which may hold a password) is neither parsed further, stored nor shown.
    """
    scheme = (url or "").strip().split("://", 1)[0].lower() if url and "://" in url else ""
    return scheme or "postgresql+psycopg"


def module_runtime(module: str, database_url: str | None = None) -> tuple[str, ...]:
    """``MODULE_RUNTIME`` of ``module`` for the effective configuration (psycopg only for ``postgresql+psycopg``)."""
    driver = database_driver(database_url)
    return tuple(
        d for d in MODULE_RUNTIME.get(module, ())
        if (module, canonical(d)) not in CONDITIONAL_RUNTIME or CONDITIONAL_RUNTIME[(module, canonical(d))] == driver
    )


#: Why an optional distribution is mentioned for a module that is *not* a driver rule (see ``PACKAGE_RULES``).
EXTRA_NOTES: Mapping[str, tuple[tuple[str, str], ...]] = {
    "notifications": (("Jinja2", "notification templates"),),
}


#: Optional integration distributions that the project generator's *starter files* need although the framework itself treats
#: them as optional: ``notifications`` scaffolds ``welcome.html``/``welcome.txt`` and presets ``NOTIFICATION_TEMPLATE_DIR`` to
#: them, so a generated project needs Jinja2 (the ``templates`` extra). Not part of ``MODULE_RUNTIME``: the module extras
#: stay free of optional integrations.
STARTER_INTEGRATIONS: Mapping[str, tuple[str, ...]] = {
    "notifications": ("Jinja2",),
}


def implied_settings(modules: Iterable[str]) -> dict[str, str]:
    """Settings the generated project must override so the selected modules start with their defaults.

    ``QUEUE_DRIVER`` defaults to ``database``, which needs the ``database`` module (the registry only lists it
    as an optional integration of ``queue``). A queue without the database module therefore uses Redis.
    """
    active = set(modules)
    overrides: dict[str, str] = {}
    if "queue" in active and "database" not in active:
        overrides["QUEUE_DRIVER"] = "redis"
    return overrides


def _distribution_line(name: str) -> str:
    try:
        return DISTRIBUTIONS[canonical(name)]
    except KeyError:
        raise ProjectGenerationError(
            f"No requirement is defined for the distribution '{name}'. Add it to DISTRIBUTIONS."
        ) from None


def runtime_requirements(modules: Iterable[str], overrides: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Core requirements followed by the extra distributions of ``modules`` (registry order, no duplicates)."""
    active = tuple(modules)
    settings = dict(implied_settings(active) if overrides is None else overrides)
    lines: list[str] = list(CORE_REQUIREMENTS)
    seen = {canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in lines}

    def add(distribution: str) -> None:
        key = canonical(distribution)
        if key not in seen:
            seen.add(key)
            lines.append(_distribution_line(distribution))

    for name in active:
        for distribution in module_runtime(name, settings.get("DATABASE_URL")):
            add(distribution)
    for module, setting, value, _import_name, pip_name in PACKAGE_RULES:  # driver-specific packages
        if module in active and settings.get(setting) == value:
            add(pip_name)
    return tuple(lines)


def optional_integrations(modules: Iterable[str], overrides: Mapping[str, str] | None = None) -> tuple[tuple[str, str], ...]:
    """(distribution, what needs it) for each optional package of the selected modules that is NOT installed."""
    active = tuple(modules)
    installed = {canonical(re.split(r"[\[<>=!~ ]", line, maxsplit=1)[0]) for line in runtime_requirements(active, overrides)}
    installed |= {canonical(d) for module in active for d in STARTER_INTEGRATIONS.get(module, ())}
    found: dict[str, str] = {}
    for module, setting, value, _import_name, pip_name in PACKAGE_RULES:
        if module in active and canonical(pip_name) not in installed:
            found.setdefault(canonical(pip_name), f"{setting}={value}")
    for module in active:
        for distribution, reason in EXTRA_NOTES.get(module, ()):
            if canonical(distribution) not in installed:
                found.setdefault(canonical(distribution), reason)
    return tuple((DISTRIBUTIONS[key].split(">")[0].split("[")[0], reason) for key, reason in sorted(found.items()))


#: Top-level import name of each distribution (distribution names are not import names: ``PyJWT`` -> ``jwt``).
IMPORT_NAMES: Mapping[str, str] = {
    "sqlalchemy": "sqlalchemy", "alembic": "alembic", "psycopg": "psycopg", "argon2-cffi": "argon2", "pyjwt": "jwt",
    "email-validator": "email_validator", "cronsim": "cronsim", "redis": "redis", "boto3": "boto3", "jinja2": "jinja2",
    "firebase-admin": "firebase_admin",
}

#: The distribution published by this framework and the version range generated projects depend on.
FRAMEWORK_DISTRIBUTION = "fastapi-modular-framework"

#: Module -> the extra of the framework distribution that installs its runtime packages (``core`` has none).
MODULE_EXTRAS: Mapping[str, str] = {
    "database": "database",
    "auth": "auth",
    "cache": "cache",
    "queue": "queue",
    "scheduler": "scheduler",
    "notifications": "notifications",
    "storage": "storage",
    "rate_limiting": "rate-limiting",
    "events": "events",
}

#: Optional integration distribution -> the framework extra that installs it.
INTEGRATION_EXTRAS: Mapping[str, str] = {"redis": "redis", "boto3": "s3", "jinja2": "templates", "firebase-admin": "fcm"}


def framework_extras(modules: Iterable[str], overrides: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Extras of the framework distribution for ``modules`` (sorted): module extras plus the driver packages
    the project's own settings select (e.g. ``redis`` for ``QUEUE_DRIVER=redis``)."""
    active = tuple(modules)
    settings = dict(implied_settings(active) if overrides is None else overrides)
    extras = {MODULE_EXTRAS[m] for m in active if m in MODULE_EXTRAS}
    extras |= {INTEGRATION_EXTRAS[canonical(d)] for m in active for d in STARTER_INTEGRATIONS.get(m, ())}
    for module, setting, value, _import_name, pip_name in PACKAGE_RULES:
        if module in active and settings.get(setting) == value and canonical(pip_name) in INTEGRATION_EXTRAS:
            extras.add(INTEGRATION_EXTRAS[canonical(pip_name)])
    return tuple(sorted(extras))


def framework_requirement(version: str, modules: Iterable[str], overrides: Mapping[str, str] | None = None) -> str:
    """``fastapi-modular-framework[auth,database]>=1.2.0,<2.0.0``: compatible releases of the running version.

    From 1.0.0 on that is the running major version; while the framework is 0.x (no stability promise between minors) it is
    the running minor series (``>=0.1.0,<0.2.0``).
    """
    major, minor = (int(part) for part in version.split(".")[:2])
    upper = f"0.{minor + 1}.0" if major == 0 else f"{major + 1}.0.0"
    extras = framework_extras(modules, overrides)
    suffix = f"[{','.join(extras)}]" if extras else ""
    return f"{FRAMEWORK_DISTRIBUTION}{suffix}>={version},<{upper}"


def render_requirements(
    title: str, modules: Iterable[str], overrides: Mapping[str, str] | None = None, *, framework_version: str = __version__
) -> str:
    """The complete requirements.txt: the framework requirement, optional-integration notes, development section.

    The packages of the selected modules are installed through the framework's extras, so this file never
    duplicates (and cannot drift from) the framework's own dependency metadata.
    """
    active = tuple(modules)
    lines = [
        f"# {title} - the installed framework and the packages of the modules: {', '.join(active)}.",
        framework_requirement(framework_version, active, overrides),
        "",
    ]
    optional = optional_integrations(active, overrides)
    if optional:
        lines.append("# Optional packages, NOT installed by default. Install one only when you select its driver:")
        lines.extend(f"#   pip install {name:<16} # {reason}" for name, reason in optional)
        lines.append("")
    lines += ["# Development and tests", *DEVELOPMENT_REQUIREMENTS]
    return "\n".join(lines) + "\n"


def manifest_distributions(module: str) -> tuple[str, ...]:
    """Every distribution the manifest declares for ``module`` (runtime and optional), canonical names."""
    for spec in MANIFEST:
        if spec.name == module:
            return tuple(canonical(d) for d in spec.extra_dependencies)
    raise ProjectGenerationError(f"Unknown module '{module}'.")
