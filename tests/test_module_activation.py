"""STEP 8 Phase 3: FRAMEWORK_MODULES, activation, lazy providers, module-aware routes and CLI."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import textwrap
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.registry import COMMAND_ORDER, get_command_specs
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.core.config import Settings, get_settings
from fastapi_modular_framework.framework.modules import (
    EXPLICIT,
    LEGACY,
    MANIFEST,
    CircularModuleDependencyError,
    InvalidModuleConfigurationError,
    ModuleRegistry,
    ModuleSpec,
    UnknownModuleError,
    resolve_activation,
    validate_driver_packages,
)
from tests.helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
ALL_RUNTIME = ("core", "database", "auth", "cache", "queue", "scheduler", "notifications", "storage", "rate_limiting", "events")
API = "/api/v1"


def plan_for(**overrides: object):
    return resolve_activation(make_settings(**overrides), ModuleRegistry(MANIFEST))


def provider_names(app) -> list[str]:
    return [type(p).__name__ for p in app.state.providers.providers]


def api_paths(app) -> set[str]:
    return set(app.openapi()["paths"])


def route_methods(app) -> list[tuple[str, str]]:
    return [(method, path) for path, ops in app.openapi()["paths"].items() for method in ops]


# ------------------------------------------------------------ FRAMEWORK_MODULES setting
def test_setting_defaults_to_none() -> None:
    assert make_settings().FRAMEWORK_MODULES is None


def test_none_and_empty_list_are_different() -> None:
    assert make_settings(FRAMEWORK_MODULES=[]).FRAMEWORK_MODULES == []
    assert make_settings(FRAMEWORK_MODULES=None).FRAMEWORK_MODULES is None


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('["database","auth"]', ["database", "auth"]),
        ("database, auth ,cache", ["database", "auth", "cache"]),
        ("[]", []),
        ("", None),  # a blank line in .env is "not configured", never "core only"
        ("   ", None),
        ("cache", ["cache"]),
    ],
)
def test_environment_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: object) -> None:
    monkeypatch.setenv("FRAMEWORK_MODULES", raw)
    assert make_settings().FRAMEWORK_MODULES == expected


@pytest.mark.parametrize("raw", ["[not json", '[1, 2]', '{"a": 1}'])
def test_invalid_environment_value_is_rejected(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    monkeypatch.setenv("FRAMEWORK_MODULES", raw)
    with pytest.raises(ValueError):
        make_settings()


def test_unset_environment_is_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FRAMEWORK_MODULES", raising=False)
    assert make_settings().FRAMEWORK_MODULES is None


# ----------------------------------------------------------------------- resolution
def test_legacy_mode_matches_phase2_behaviour() -> None:
    settings = make_settings(QUEUE_ENABLED=True)
    plan = resolve_activation(settings, ModuleRegistry(MANIFEST))
    assert plan.mode == LEGACY and not plan.explicit
    assert plan.active == ("core", "database", "auth", "cache", "queue", "events")
    assert plan.loaded == ALL_RUNTIME  # legacy registers every provider (inert ones no-op), exactly as before
    assert plan.settings is settings


def test_core_only() -> None:
    plan = plan_for(FRAMEWORK_MODULES=[])
    assert plan.mode == EXPLICIT and plan.active == ("core",) == plan.loaded


def test_core_is_implicit_and_may_be_listed() -> None:
    assert plan_for(FRAMEWORK_MODULES=["core", "cache"]).active == ("core", "cache")


def test_required_dependencies_are_added() -> None:
    assert plan_for(FRAMEWORK_MODULES=["auth"]).active == ("core", "database", "auth")
    assert plan_for(FRAMEWORK_MODULES=["scheduler"]).active == ("core", "database", "queue", "scheduler")


def test_explicit_example_from_the_spec() -> None:
    assert plan_for(FRAMEWORK_MODULES=["database", "auth", "cache"]).active == ("core", "database", "auth", "cache")


def test_optional_integrations_are_not_activated() -> None:
    plan = plan_for(FRAMEWORK_MODULES=["queue", "database"])
    assert plan.active == ("core", "database", "queue")
    assert not plan.is_active("events")
    plan = plan_for(FRAMEWORK_MODULES=["storage"])
    assert plan.active == ("core", "storage")  # queue is an optional integration of storage


def test_order_and_duplicates_in_the_list_do_not_matter() -> None:
    a = plan_for(FRAMEWORK_MODULES=["cache", "auth", "database", "cache"])
    b = plan_for(FRAMEWORK_MODULES=["database", "cache", "auth"])
    assert a.active == b.active == ("core", "database", "auth", "cache")


def test_unknown_module_has_a_clear_message() -> None:
    with pytest.raises(UnknownModuleError, match=r"Unknown module 'qeue'.*Did you mean 'queue'"):
        plan_for(FRAMEWORK_MODULES=["qeue"])


def test_circular_dependency_is_reported() -> None:
    registry = ModuleRegistry((ModuleSpec("core"), ModuleSpec("a", requires=("b",)), ModuleSpec("b", requires=("a",))))
    with pytest.raises(CircularModuleDependencyError, match="a -> b -> a"):
        resolve_activation(make_settings(FRAMEWORK_MODULES=["a"]), registry)


def test_unknown_dependency_in_a_spec_is_reported() -> None:
    registry = ModuleRegistry((ModuleSpec("core"), ModuleSpec("a", requires=("ghost",))))
    with pytest.raises(UnknownModuleError, match="ghost"):
        resolve_activation(make_settings(FRAMEWORK_MODULES=["a"]), registry)


def test_development_module_rejected_in_production_allowed_otherwise() -> None:
    production = make_settings(ENVIRONMENT="production", DATABASE_PASSWORD="x" * 12, FRAMEWORK_MODULES=["testing"])
    with pytest.raises(InvalidModuleConfigurationError, match="development-only"):
        resolve_activation(production, ModuleRegistry(MANIFEST))
    plan = plan_for(FRAMEWORK_MODULES=["testing"])  # ENVIRONMENT=testing
    assert plan.active == ("core", "testing") and plan.loaded == ("core",)


def test_non_list_value_is_rejected() -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        resolve_activation(SimpleNamespace(FRAMEWORK_MODULES="auth"), ModuleRegistry(MANIFEST))


def test_error_surfaces_from_create_application_before_anything_is_built() -> None:
    with pytest.raises(UnknownModuleError):
        create_application(make_settings(FRAMEWORK_MODULES=["nope"]))


# ------------------------------------------------------------------ driver validation
def test_queue_database_driver_requires_database_module() -> None:
    with pytest.raises(InvalidModuleConfigurationError, match="QUEUE_DRIVER=database requires module 'database'"):
        plan_for(FRAMEWORK_MODULES=["queue"])


def test_queue_redis_driver_does_not_require_database() -> None:
    plan = resolve_activation(
        make_settings(FRAMEWORK_MODULES=["queue"], QUEUE_DRIVER="redis"), ModuleRegistry(MANIFEST), package_available=lambda n: True
    )
    assert plan.active == ("core", "queue")


@pytest.mark.parametrize(
    "modules,overrides,package",
    [
        (["cache"], {"CACHE_DRIVER": "redis"}, "redis"),
        (["queue"], {"QUEUE_DRIVER": "redis"}, "redis"),
        (["rate_limiting"], {"RATE_LIMIT_DRIVER": "redis"}, "redis"),
        (["database", "queue", "scheduler"], {"SCHEDULER_LOCK_DRIVER": "redis"}, "redis"),
        (["storage"], {"STORAGE_DEFAULT_DISK": "s3", "STORAGE_S3_BUCKET": "my-bucket"}, "boto3"),
        (["database", "notifications"], {"PUSH_DRIVER": "fcm"}, "firebase-admin"),
    ],
)
def test_driver_needing_a_missing_package_fails_with_install_hint(modules, overrides, package) -> None:
    settings = make_settings(FRAMEWORK_MODULES=modules, **overrides)
    with pytest.raises(InvalidModuleConfigurationError, match=f"pip install {package}"):
        resolve_activation(settings, ModuleRegistry(MANIFEST), package_available=lambda n: False)
    resolve_activation(settings, ModuleRegistry(MANIFEST), package_available=lambda n: True)  # and passes when present


@pytest.mark.parametrize(
    "modules,overrides",
    [
        (["cache"], {}),  # memory cache
        (["database", "queue", "scheduler"], {"SCHEDULER_LOCK_DRIVER": "memory"}),
        (["rate_limiting"], {}),  # memory limiter
        (["storage"], {}),  # local disk: no boto3
        (["database", "notifications"], {}),  # database channel, no push/sms/mail driver
    ],
)
def test_default_drivers_need_no_optional_package(modules, overrides) -> None:
    settings = make_settings(FRAMEWORK_MODULES=modules, **overrides)
    resolve_activation(settings, ModuleRegistry(MANIFEST), package_available=lambda n: False)


def test_smtp_needs_its_configuration_not_a_package() -> None:
    with pytest.raises(ValueError, match="MAIL_HOST"):
        make_settings(MAIL_DRIVER="smtp")  # existing Settings validation, unchanged


def test_package_lookup_never_imports_the_package() -> None:
    code = """
        import sys
        from fastapi_modular_framework.framework.modules import package_installed
        package_installed("redis"); package_installed("boto3"); package_installed("does_not_exist")
        print([m for m in sys.modules if m.split('.')[0] in ('redis', 'boto3')])
    """
    assert _run(code) == "[]"


def test_notification_queue_delivery_needs_the_queue_module() -> None:
    settings = SimpleNamespace(NOTIFICATION_QUEUE_ENABLED=True)
    with pytest.raises(InvalidModuleConfigurationError, match="requires module 'queue'"):
        validate_driver_packages(["core", "database", "notifications"], settings)


def test_driver_packages_are_not_enforced_in_legacy_mode() -> None:
    settings = make_settings(CACHE_DRIVER="redis")
    plan = resolve_activation(settings, ModuleRegistry(MANIFEST), package_available=lambda n: False)
    assert plan.mode == LEGACY  # unchanged behaviour: failures surface on first use, as before


# ---------------------------------------------------- explicit vs legacy flags (precedence)
def test_explicit_mode_ignores_default_flag_values() -> None:
    plan = plan_for(FRAMEWORK_MODULES=["cache"])  # EVENTS_ENABLED defaults to true but was not set
    assert plan.active == ("core", "cache")
    assert plan.settings.EVENTS_ENABLED is False


def test_explicitly_set_flag_contradicting_the_list_is_an_error() -> None:
    with pytest.raises(InvalidModuleConfigurationError, match="QUEUE_ENABLED=true conflicts"):
        plan_for(FRAMEWORK_MODULES=["cache"], QUEUE_ENABLED=True)
    with pytest.raises(InvalidModuleConfigurationError, match="QUEUE_ENABLED=false conflicts"):
        plan_for(FRAMEWORK_MODULES=["database", "queue"], QUEUE_ENABLED=False)
    with pytest.raises(InvalidModuleConfigurationError, match="required by another listed module"):
        plan_for(FRAMEWORK_MODULES=["scheduler"], QUEUE_ENABLED=False)


def test_agreeing_flags_are_accepted() -> None:
    plan = plan_for(FRAMEWORK_MODULES=["database", "queue"], QUEUE_ENABLED=True, EVENTS_ENABLED=False)
    assert plan.active == ("core", "database", "queue")


def test_effective_settings_mirror_the_module_set_without_mutating_the_original() -> None:
    original = make_settings(FRAMEWORK_MODULES=["database", "queue"])
    before = original.model_dump()
    plan = resolve_activation(original, ModuleRegistry(MANIFEST))
    assert original.model_dump() == before
    assert original.QUEUE_ENABLED is False and plan.settings.QUEUE_ENABLED is True
    assert plan.settings.EVENTS_ENABLED is False
    assert plan.settings is not original
    assert plan.settings.FRAMEWORK_MODULES == ["database", "queue"]


def test_legacy_returns_the_very_same_settings_object() -> None:
    settings = make_settings()
    assert resolve_activation(settings, ModuleRegistry(MANIFEST)).settings is settings


# ------------------------------------------------------------------------- lazy providers
def test_core_only_application() -> None:
    app = create_application(make_settings(FRAMEWORK_MODULES=[]))
    assert provider_names(app) == ["CoreServiceProvider"]
    paths = api_paths(app)
    assert f"{API}/health" in paths and "/" in paths
    assert not any(p.startswith((f"{API}/auth", f"{API}/users", f"{API}/roles")) for p in paths)
    with TestClient(app) as client:  # startup and shutdown lifecycle
        assert client.get(f"{API}/health").status_code == 200
        assert client.get(f"{API}/users").status_code == 404
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200


def test_database_and_auth_application() -> None:
    app = create_application(make_settings(FRAMEWORK_MODULES=["database", "auth"]))
    assert provider_names(app) == ["CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider"]
    paths = api_paths(app)
    assert any(p.startswith(f"{API}/auth") for p in paths)
    assert any(p.startswith(f"{API}/users") for p in paths)
    assert any(p.startswith(f"{API}/roles") for p in paths)
    with TestClient(app) as client:
        assert client.get(f"{API}/users").status_code in (401, 403)  # exists, needs authentication


def test_provider_order_follows_the_module_order_not_the_list_order() -> None:
    app = create_application(make_settings(FRAMEWORK_MODULES=["cache", "database", "auth"]))
    assert provider_names(app) == [
        "CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider", "CacheServiceProvider",
    ]


def test_explicit_cache_application_binds_only_what_it_enabled() -> None:
    from fastapi_modular_framework.cache.manager import CacheManager
    from sqlalchemy.orm import Session

    app = create_application(make_settings(FRAMEWORK_MODULES=["cache"]))
    assert app.state.container.has(CacheManager)
    assert not app.state.container.has(Session)


def test_legacy_application_is_unchanged() -> None:
    from fastapi_modular_framework.providers import PROVIDERS

    app = create_application(make_settings())
    assert [type(p) for p in app.state.providers.providers] == list(PROVIDERS)
    assert app.state.active_modules.mode == LEGACY
    assert app.state.settings is not None
    paths = api_paths(app)
    assert {f"{API}/health", f"{API}/auth/login"} <= paths or any(p.startswith(f"{API}/auth") for p in paths)
    assert any(p.startswith(f"{API}/users") for p in paths) and any(p.startswith(f"{API}/roles") for p in paths)


def test_legacy_routes_equal_full_explicit_routes() -> None:
    legacy = create_application(make_settings())
    explicit = create_application(make_settings(FRAMEWORK_MODULES=["database", "auth"]))
    assert route_methods(legacy) == route_methods(explicit)


def test_no_duplicate_routes() -> None:
    for kwargs in ({}, {"FRAMEWORK_MODULES": ["database", "auth"]}, {"FRAMEWORK_MODULES": []}):
        routes = route_methods(create_application(make_settings(**kwargs)))
        assert len(routes) == len(set(routes))


def test_explicit_provider_classes_still_win() -> None:
    from fastapi_modular_framework.framework.provider import ServiceProvider

    class Only(ServiceProvider):
        def register(self) -> None:
            pass

    app = create_application(make_settings(FRAMEWORK_MODULES=["cache"]), provider_classes=(Only,))
    assert provider_names(app) == ["Only"]


def test_providers_package_is_a_lazy_compatibility_adapter() -> None:
    import fastapi_modular_framework.providers as providers

    assert [p.__name__ for p in providers.PROVIDERS] == [
        "CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider", "CacheServiceProvider",
        "QueueServiceProvider", "SchedulerServiceProvider", "NotificationServiceProvider", "StorageServiceProvider",
        "RateLimitServiceProvider", "EventServiceProvider",
    ]
    assert providers.QueueServiceProvider is providers.PROVIDERS[4]
    with pytest.raises(AttributeError):
        providers.NoSuchProvider  # noqa: B018
    assert "PROVIDERS" in providers.__all__


def test_provider_load_failure_is_a_module_error() -> None:
    from fastapi_modular_framework.framework.modules import ModuleLoadError

    registry = ModuleRegistry((ModuleSpec("core", provider="fastapi_modular_framework.providers.core:Nope"),))
    plan = resolve_activation(SimpleNamespace(FRAMEWORK_MODULES=[]), registry)
    with pytest.raises(ModuleLoadError, match="Nope"):
        plan.provider_classes()
    registry = ModuleRegistry((ModuleSpec("core", provider="fastapi_modular_framework.core.config:Settings"),))
    plan = resolve_activation(SimpleNamespace(FRAMEWORK_MODULES=[]), registry)
    with pytest.raises(ModuleLoadError, match="ServiceProvider"):
        plan.provider_classes()


# ------------------------------------------------------------------------------ isolation
def test_two_applications_activate_different_modules() -> None:
    a = create_application(make_settings(FRAMEWORK_MODULES=["database", "auth"]))
    b = create_application(make_settings(FRAMEWORK_MODULES=["cache"]))
    assert a.state.active_modules.active == ("core", "database", "auth")
    assert b.state.active_modules.active == ("core", "cache")
    assert provider_names(a) == ["CoreServiceProvider", "DatabaseServiceProvider", "AuthenticationServiceProvider"]
    assert provider_names(b) == ["CoreServiceProvider", "CacheServiceProvider"]
    assert a.state.modules is not b.state.modules
    assert a.state.active_modules is not b.state.active_modules
    assert a.state.container is not b.state.container
    assert a.state.settings is not b.state.settings
    assert {id(p) for p in a.state.providers.providers}.isdisjoint({id(p) for p in b.state.providers.providers})
    assert any(p.startswith(f"{API}/users") for p in api_paths(a)) and not any(p.startswith(f"{API}/users") for p in api_paths(b))
    a.state.modules.register(ModuleSpec("only_a"))
    assert not b.state.modules.has("only_a")


def test_one_applications_settings_do_not_affect_another() -> None:
    a = create_application(make_settings(FRAMEWORK_MODULES=["database", "queue"]))
    b = create_application(make_settings(FRAMEWORK_MODULES=["cache"]))
    assert a.state.settings.QUEUE_ENABLED is True and b.state.settings.QUEUE_ENABLED is False
    assert get_settings.__wrapped__ is not None  # the process-wide cached settings are not involved


def test_concurrent_creation_is_safe() -> None:
    selections = [[], ["cache"], ["database", "auth"], ["database", "auth", "cache"]]

    def build(i: int):
        modules = selections[i % len(selections)]
        app = create_application(make_settings(FRAMEWORK_MODULES=modules))
        return modules, app.state.active_modules.active, provider_names(app)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(build, range(24)))
    for modules, active, providers in results:
        expected = ModuleRegistry(MANIFEST).resolve(modules, include_dependencies=True)
        assert active == expected
        assert len(providers) == len(expected)


# ------------------------------------------------------------------------------------ CLI
def command_names(**overrides: object) -> set[str]:
    return {s.display_name for s in get_command_specs(make_settings(**overrides))}


def test_legacy_cli_has_every_command_in_the_historic_order() -> None:
    names = [s.display_name for s in get_command_specs(make_settings())]
    assert len(names) == len(set(names)) == len(COMMAND_ORDER) == 46
    assert names[:3] == ["list", "version", "make:controller"] and names[-1] == "rate-limit:check"


def test_command_order_and_manifest_agree() -> None:
    declared = [path for spec in MANIFEST for path in spec.commands]
    assert sorted(declared) == sorted(COMMAND_ORDER)
    assert len(declared) == len(set(declared))


def test_core_only_cli_has_only_foundation_and_generators() -> None:
    names = command_names(FRAMEWORK_MODULES=[])
    assert {"list", "version", "make:controller", "make:model", "make:service", "make:repository", "make:crud",
            "make:resource", "make", "health"} <= names
    for gone in ("migrate", "migrate:status", "migrate:history", "rollback", "db:check", "cache:check", "queue:work",
                 "schedule:run", "storage:check", "rate-limit:check", "notification:check", "event:list", "make:migration"):
        assert gone not in names


def test_optional_commands_follow_their_modules() -> None:
    names = command_names(FRAMEWORK_MODULES=["database", "cache"])
    assert {"migrate", "migrate:status", "migrate:history", "rollback", "db:check", "make:migration", "cache:check"} <= names
    assert not names & {"queue:work", "schedule:run", "storage:check", "rate-limit:check"}
    names = command_names(FRAMEWORK_MODULES=["database", "queue", "scheduler", "storage", "rate_limiting"])
    assert {"queue:work", "queue:failed", "schedule:run", "schedule:work", "schedule:list", "storage:check", "rate-limit:check"} <= names


def test_cli_registers_exactly_the_selected_commands() -> None:
    cli = create_cli(make_settings(FRAMEWORK_MODULES=["cache"]))
    out = CliRunner().invoke(cli, ["--help"]).output
    assert "cache:check" in out and "make:controller" in out and "queue:work" not in out and "migrate" not in out


def test_cli_rejects_invalid_module_configuration() -> None:
    with pytest.raises(UnknownModuleError):
        create_cli(make_settings(FRAMEWORK_MODULES=["nope"]))


def test_list_command_reflects_active_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRAMEWORK_MODULES", "cache")
    get_settings.cache_clear()
    try:
        out = CliRunner().invoke(create_cli(), ["list"]).output
    finally:
        monkeypatch.delenv("FRAMEWORK_MODULES")
        get_settings.cache_clear()
    assert "cache:check" in out and "queue:work" not in out and "make:crud" in out


def test_cli_falls_back_to_every_command_when_settings_cannot_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "not-an-environment")
    get_settings.cache_clear()
    try:
        names = {s.display_name for s in get_command_specs()}
    finally:
        monkeypatch.delenv("ENVIRONMENT")
        get_settings.cache_clear()
    assert len(names) == 46


# -------------------------------------------------------------------------- import safety
def _run(*parts: str) -> str:
    code = "\n".join(textwrap.dedent(p) for p in parts)
    result = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + code],
        cwd=ROOT, capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""


PROVIDER_MODULES = ("database", "authentication", "cache", "queue", "scheduler", "notifications", "storage", "rate_limit", "events")
FEATURES = ("fastapi_modular_framework.models", "fastapi_modular_framework.repositories", "fastapi_modular_framework.services", "fastapi_modular_framework.queue", "fastapi_modular_framework.cache", "fastapi_modular_framework.events", "fastapi_modular_framework.storage",
            "fastapi_modular_framework.rate_limiting", "fastapi_modular_framework.scheduler", "fastapi_modular_framework.notifications", "fastapi_modular_framework.database")
THIRD_PARTY = ("sqlalchemy", "alembic", "psycopg", "redis", "boto3", "botocore", "firebase_admin", "jinja2", "cronsim",
               "phonenumbers", "jwt", "argon2")


def _loaded(modules: list[str], extra: str = "", kind: str = "app") -> list[str]:
    code = f"""
        from tests.helpers import make_settings
        from fastapi_modular_framework.core.application import create_application
        app = create_application(make_settings(FRAMEWORK_MODULES={modules!r}))
        {extra}
        names = sorted(m for m in sys.modules if m.startswith({(tuple(f"fastapi_modular_framework.providers.{p}" for p in PROVIDER_MODULES) + FEATURES + THIRD_PARTY)!r}))
        print(names)
    """
    import ast

    return ast.literal_eval(_run(code))


def test_core_only_imports_no_optional_provider_feature_or_library() -> None:
    assert _loaded([]) == []


def test_database_and_auth_load_only_their_providers() -> None:
    loaded = _loaded(["database", "auth"])
    assert "fastapi_modular_framework.providers.database" in loaded and "fastapi_modular_framework.providers.authentication" in loaded
    for other in ("cache", "queue", "scheduler", "notifications", "storage", "rate_limit", "events"):
        assert f"fastapi_modular_framework.providers.{other}" not in loaded
    for feature in ("fastapi_modular_framework.cache", "fastapi_modular_framework.queue", "fastapi_modular_framework.events", "fastapi_modular_framework.storage", "fastapi_modular_framework.rate_limiting", "fastapi_modular_framework.scheduler", "fastapi_modular_framework.notifications"):
        assert not any(m == feature or m.startswith(feature + ".") for m in loaded), feature
    for lib in ("redis", "boto3", "firebase_admin", "jinja2", "cronsim", "phonenumbers"):
        assert lib not in loaded


def test_memory_cache_does_not_import_redis() -> None:
    loaded = _loaded(["cache"])
    assert "fastapi_modular_framework.providers.cache" in loaded and not any(m.split(".")[0] == "redis" for m in loaded)


def test_local_storage_does_not_import_boto3() -> None:
    loaded = _loaded(["storage"], extra="app.state.container.resolve(__import__('fastapi_modular_framework.storage.manager', fromlist=['x']).StorageManager)")
    assert "fastapi_modular_framework.providers.storage" in loaded
    assert not any(m.split(".")[0] in ("boto3", "botocore") for m in loaded)


def test_redis_is_imported_only_when_the_redis_driver_is_used() -> None:
    code = """
        from tests.helpers import make_settings
        from fastapi_modular_framework.core.application import create_application
        create_application(make_settings(FRAMEWORK_MODULES=['rate_limiting'], RATE_LIMIT_ENABLED=True, RATE_LIMIT_DRIVER='memory'))
        print('redis' in sys.modules)
    """
    assert _run(code) == "False"


def test_importing_the_providers_package_loads_no_provider() -> None:
    code = """
        import fastapi_modular_framework.providers
        print(sorted(m for m in sys.modules if m.startswith('fastapi_modular_framework.providers.')))
    """
    assert _run(code) == "[]"


def test_core_only_cli_imports_no_optional_command_module() -> None:
    code = """
        from tests.helpers import make_settings
        from fastapi_modular_framework.cli.main import create_cli
        create_cli(make_settings(FRAMEWORK_MODULES=[]))
        bad = [m for m in sys.modules if m.startswith(('fastapi_modular_framework.queue', 'fastapi_modular_framework.cache', 'fastapi_modular_framework.scheduler', 'fastapi_modular_framework.storage', 'fastapi_modular_framework.rate_limiting',
               'fastapi_modular_framework.notifications', 'fastapi_modular_framework.events', 'fastapi_modular_framework.cli.commands.queue', 'fastapi_modular_framework.cli.commands.cache', 'fastapi_modular_framework.cli.commands.migrate',
               'fastapi_modular_framework.cli.commands.schedule', 'fastapi_modular_framework.cli.commands.storage', 'fastapi_modular_framework.cli.commands.rate', 'fastapi_modular_framework.cli.commands.database',
               'fastapi_modular_framework.cli.commands.event_list', 'fastapi_modular_framework.cli.commands.notification'))]
        print(bad)
    """
    assert _run(code) == "[]"


def test_legacy_application_still_works_when_nothing_is_configured() -> None:
    code = """
        from tests.helpers import make_settings
        from fastapi_modular_framework.core.application import create_application
        app = create_application(make_settings())
        print(len(app.state.providers.providers), app.state.active_modules.mode)
    """
    assert _run(code) == "10 legacy"


def test_settings_class_declares_the_new_field_once() -> None:
    assert "FRAMEWORK_MODULES" in Settings.model_fields
    assert Settings.model_fields["FRAMEWORK_MODULES"].default is None
