"""STEP 8 Phase 2: module specs, manifest, registry, resolver, legacy derivation."""

import ast
import dataclasses
import importlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.framework.modules import (
    LEGACY_FLAGS,
    MANIFEST,
    CircularModuleDependencyError,
    DuplicateModuleError,
    InvalidModuleConfigurationError,
    MissingModuleDependencyError,
    ModuleError,
    ModuleRegistry,
    ModuleSpec,
    UnknownModuleError,
    resolve_legacy_modules,
    validate_driver_requirements,
)
from tests.helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
ALL_FLAGS = {flag: True for flag in LEGACY_FLAGS.values()}
RUNTIME_NAMES = [s.name for s in MANIFEST if not s.development_only]


def spec(name: str, *requires: str, optional: tuple[str, ...] = (), order: int = 100) -> ModuleSpec:
    return ModuleSpec(name=name, requires=requires, optional_requires=optional, order=order)


def registry(*specs: ModuleSpec) -> ModuleRegistry:
    return ModuleRegistry((ModuleSpec("core", order=0), *specs))


# ------------------------------------------------------------------ ModuleSpec
def test_valid_spec_defaults() -> None:
    s = ModuleSpec("cache")
    assert s.provider is None and s.requires == () and s.enabled_by_default is False


def test_spec_is_immutable() -> None:
    s = ModuleSpec("cache")
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.name = "other"  # type: ignore[misc]


@pytest.mark.parametrize("bad", ["", "Cache", "1cache", "my-module", "a b", "rate.limit"])
def test_invalid_module_name(bad: str) -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleSpec(bad)


def test_non_string_name_rejected() -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleSpec(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"provider": "no_colon_path"},
        {"provider": "pkg.mod:"},
        {"requires": "database"},
        {"requires": ("Bad Name",)},
        {"requires": ("x",), "optional_requires": ("x",)},
        {"routes": ("pkg.mod",)},
        {"commands": ("pkg.mod",)},
        {"models": ("pkg.mod:attr",)},
        {"order": "1"},
        {"extra_dependencies": ("",)},
    ],
)
def test_invalid_spec_fields(kwargs: dict) -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleSpec(name="mod", **kwargs)


def test_self_dependency_rejected() -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleSpec("a", requires=("a",))


def test_duplicate_dependencies_collapsed_in_order() -> None:
    assert ModuleSpec("a", requires=("b", "c", "b")).requires == ("b", "c")


# ------------------------------------------------------------------- Registry
def test_register_get_list() -> None:
    r = registry(spec("b", order=20), spec("a", order=10))
    assert r.get("a").name == "a"
    assert r.names() == ("core", "a", "b")
    assert [s.name for s in r.list_modules()] == ["core", "a", "b"]
    assert "a" in r and r.has("b") and len(r) == 3


def test_unknown_module_error_with_hint() -> None:
    r = registry(spec("queue"))
    with pytest.raises(UnknownModuleError) as exc:
        r.get("qeue")
    assert "Did you mean 'queue'" in str(exc.value)
    assert isinstance(exc.value, ModuleError)


def test_duplicate_registration() -> None:
    r = registry(spec("a"))
    with pytest.raises(DuplicateModuleError):
        r.register(spec("a"))
    with pytest.raises(DuplicateModuleError):
        ModuleRegistry((spec("x"), spec("x")))


def test_register_rejects_non_spec() -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleRegistry().register("queue")  # type: ignore[arg-type]


def test_metadata_view() -> None:
    meta = ModuleRegistry(MANIFEST).metadata("scheduler")
    assert meta["requires"] == ("core", "database", "queue")
    assert meta["provider"] == "fastapi_modular_framework.providers.scheduler:SchedulerServiceProvider"


def test_registries_are_independent() -> None:
    a, b = ModuleRegistry(MANIFEST), ModuleRegistry(MANIFEST)
    a.register(spec("extra"))
    assert a.has("extra") and not b.has("extra")
    assert a is not b


# ------------------------------------------------------------------- Resolver
def test_simple_dependency() -> None:
    r = registry(spec("database", order=10), spec("auth", "database", order=20))
    assert r.resolve(["database", "auth"]) == ("core", "database", "auth")


def test_core_is_implicit() -> None:
    assert registry(spec("a")).resolve([]) == ("core",)


def test_multiple_and_nested_dependencies() -> None:
    r = registry(spec("a", order=1), spec("b", "a", order=2), spec("c", "b", order=3), spec("d", "a", "c", order=4))
    assert r.resolve(["d", "c", "b", "a"]) == ("core", "a", "b", "c", "d")


def test_dependency_order_beats_priority_order() -> None:
    r = registry(spec("late", order=50), spec("early", "late", order=10))
    assert r.resolve(["early", "late"]) == ("core", "late", "early")


def test_missing_dependency_raises() -> None:
    r = registry(spec("database"), spec("auth", "database"))
    with pytest.raises(MissingModuleDependencyError) as exc:
        r.resolve(["auth"])
    assert exc.value.module == "auth" and exc.value.missing == ("database",)
    assert "requires 'database'" in str(exc.value)


def test_include_dependencies_adds_required_transitively() -> None:
    r = ModuleRegistry(MANIFEST)
    assert r.resolve(["auth"], include_dependencies=True) == ("core", "database", "auth")
    assert r.resolve(["scheduler"], include_dependencies=True) == ("core", "database", "queue", "scheduler")


def test_unknown_module_in_selection_and_unknown_dependency() -> None:
    r = registry(spec("a"))
    with pytest.raises(UnknownModuleError):
        r.resolve(["nope"])
    r.register(spec("broken", "ghost"))
    with pytest.raises(UnknownModuleError):
        r.resolve(["broken"])


def test_circular_dependency() -> None:
    r = registry(spec("a", "b"), spec("b", "c"), spec("c", "a"))
    with pytest.raises(CircularModuleDependencyError) as exc:
        r.resolve(["a", "b", "c"])
    assert exc.value.cycle[0] == exc.value.cycle[-1]
    assert "->" in str(exc.value)


def test_optional_dependency_is_not_mandatory_and_not_ordering() -> None:
    r = registry(spec("events", order=90), spec("queue", optional=("events",), order=40))
    assert r.resolve(["queue"]) == ("core", "queue")
    assert r.resolve(["queue"], include_dependencies=True) == ("core", "queue")
    assert r.resolve(["queue", "events"]) == ("core", "queue", "events")
    assert r.optional_integrations(["core", "queue", "events"])["queue"] == ("events",)
    assert r.optional_integrations(["core", "queue"])["queue"] == ()


def test_duplicate_selection_is_safe() -> None:
    assert registry(spec("a")).resolve(["a", "a", "core", "a"]) == ("core", "a")


def test_resolution_is_deterministic_regardless_of_input_order() -> None:
    r = ModuleRegistry(MANIFEST)
    names = ["events", "queue", "cache", "storage", "database", "auth"]
    expected = r.resolve(names)
    for rotation in range(len(names)):
        assert r.resolve(names[rotation:] + names[:rotation]) == expected
    assert r.resolve(list(reversed(names))) == expected


def test_resolve_does_not_mutate_registry_or_input() -> None:
    r = ModuleRegistry(MANIFEST)
    before, names = r.names(), ["database", "auth"]
    r.resolve(names)
    assert names == ["database", "auth"] and r.names() == before


def test_string_instead_of_list_rejected() -> None:
    with pytest.raises(InvalidModuleConfigurationError):
        ModuleRegistry(MANIFEST).resolve("auth")  # type: ignore[arg-type]


def test_development_module_not_a_runtime_module() -> None:
    r = ModuleRegistry(MANIFEST)
    with pytest.raises(InvalidModuleConfigurationError):
        r.resolve(["testing"])
    assert r.resolve(["testing"], include_development=True)[-1] == "testing"


def test_driver_specific_dependency_validated_separately() -> None:
    r = ModuleRegistry(MANIFEST)
    assert r.resolve(["queue"]) == ("core", "queue")  # static graph: database is not mandatory
    with pytest.raises(InvalidModuleConfigurationError, match="QUEUE_DRIVER=database"):
        validate_driver_requirements(["core", "queue"], make_settings(QUEUE_DRIVER="database"))
    validate_driver_requirements(["core", "queue"], make_settings(QUEUE_DRIVER="redis"))
    validate_driver_requirements(["core", "database", "queue"], make_settings(QUEUE_DRIVER="database"))


# ------------------------------------------------------------------- Manifest
def test_manifest_contents_and_unique_names() -> None:
    names = [s.name for s in MANIFEST]
    assert len(names) == len(set(names))
    assert set(names) == {"core", "database", "auth", "cache", "events", "queue", "scheduler",
                          "notifications", "storage", "rate_limiting", "testing"}


def test_manifest_matches_audited_dependency_graph() -> None:
    r = ModuleRegistry(MANIFEST)
    assert r.get("auth").requires == ("core", "database")
    assert set(r.get("scheduler").requires) == {"core", "database", "queue"}
    assert "database" in r.get("notifications").requires
    assert "queue" in r.get("notifications").optional_requires
    assert "queue" in r.get("storage").optional_requires and "queue" not in r.get("storage").requires
    assert "events" in r.get("queue").optional_requires and "events" not in r.get("queue").requires
    assert r.get("testing").development_only and r.get("testing").provider is None


def test_manifest_resolves_cleanly() -> None:
    ModuleRegistry(MANIFEST).resolve(RUNTIME_NAMES)


def test_manifest_paths_point_at_real_code() -> None:
    """Metadata must not rot: every dotted path resolves (checked here, never by the framework)."""
    for s in MANIFEST:
        paths = ([s.provider] if s.provider else []) + list(s.routes) + list(s.commands)
        for path in paths:
            module, attr = path.split(":")
            assert hasattr(importlib.import_module(module), attr), f"{s.name}: {path}"
        for model in s.models:
            assert importlib.util.find_spec(model) is not None, f"{s.name}: {model}"
        for directory in s.migrations:
            assert (ROOT / "src" / "fastapi_modular_framework" / directory).is_dir(), f"{s.name}: {directory}"


# ---------------------------------------------------------- Provider order (golden)
def test_resolved_order_equals_legacy_provider_order() -> None:
    from fastapi_modular_framework.providers import PROVIDERS

    r = ModuleRegistry(MANIFEST)
    resolved = r.resolve(RUNTIME_NAMES)
    assert [r.get(n).provider.split(":")[1] for n in resolved] == [p.__name__ for p in PROVIDERS]  # type: ignore[union-attr]
    assert resolved == ("core", "database", "auth", "cache", "queue", "scheduler",
                        "notifications", "storage", "rate_limiting", "events")


def test_manifest_providers_are_exactly_the_legacy_providers() -> None:
    from fastapi_modular_framework.providers import PROVIDERS

    found = []
    for s in MANIFEST:
        if s.provider:
            module, cls = s.provider.split(":")
            found.append(getattr(importlib.import_module(module), cls))
    assert sorted(found, key=lambda c: c.__name__) == sorted(PROVIDERS, key=lambda c: c.__name__)


# ------------------------------------------------------------ Legacy derivation
def test_legacy_defaults() -> None:
    assert resolve_legacy_modules(make_settings()) == ("core", "database", "auth", "cache", "events")


def test_legacy_flags_enable_modules() -> None:
    assert resolve_legacy_modules(make_settings(**ALL_FLAGS)) == (
        "core", "database", "auth", "cache", "queue", "scheduler",
        "notifications", "storage", "rate_limiting", "events",
    )


@pytest.mark.parametrize("module,flag", list(LEGACY_FLAGS.items()))
def test_each_flag_controls_only_its_module(module: str, flag: str) -> None:
    on = set(resolve_legacy_modules(make_settings(**{flag: True})))
    off = set(resolve_legacy_modules(make_settings(**{flag: False})))
    assert module in on and module not in off
    assert on ^ off == {module}


def test_legacy_result_is_a_valid_module_set() -> None:
    r = ModuleRegistry(MANIFEST)
    for flags in ({}, ALL_FLAGS, {"QUEUE_ENABLED": True}, {"EVENTS_ENABLED": False, "STORAGE_ENABLED": True}):
        settings = make_settings(**flags)
        names = resolve_legacy_modules(settings)
        assert r.resolve(names) == names
        validate_driver_requirements(names, settings)


def test_legacy_derivation_does_not_mutate_settings() -> None:
    settings = make_settings(**ALL_FLAGS)
    before = settings.model_dump()
    names = resolve_legacy_modules(settings)
    validate_driver_requirements(names, settings)
    assert settings.model_dump() == before


def test_legacy_ignores_development_modules_and_missing_flags() -> None:
    names = resolve_legacy_modules(object())  # no flags at all -> manifest defaults
    assert names == ("core", "database", "auth", "cache", "events")
    assert "testing" not in names


def test_legacy_flag_names_exist_in_settings_with_unchanged_defaults() -> None:
    from fastapi_modular_framework.core.config import Settings

    for module, flag in LEGACY_FLAGS.items():
        spec_default = next(s for s in MANIFEST if s.name == module).enabled_by_default
        assert Settings.model_fields[flag].default is spec_default, flag


# ----------------------------------------------------------- Application isolation
def test_each_application_owns_its_registry() -> None:
    a = create_application(make_settings())
    b = create_application(make_settings())
    assert isinstance(a.state.modules, ModuleRegistry)
    assert a.state.modules is not b.state.modules
    a.state.modules.register(spec("only_in_a"))
    a.state.modules.resolve(["only_in_a"])
    assert a.state.modules.has("only_in_a") and not b.state.modules.has("only_in_a")
    assert b.state.modules.names() == ModuleRegistry(MANIFEST).names()


def test_application_provider_behaviour_unchanged() -> None:
    from fastapi_modular_framework.providers import PROVIDERS

    app = create_application(make_settings())
    assert [type(p) for p in app.state.providers.providers] == list(PROVIDERS)


def test_registry_is_metadata_not_the_active_provider_set() -> None:
    from fastapi_modular_framework.framework.provider import ServiceProvider

    class Only(ServiceProvider):
        def register(self) -> None:
            pass

    app = create_application(make_settings(), provider_classes=(Only,))
    assert [type(p) for p in app.state.providers.providers] == [Only]
    assert app.state.modules.has("queue")


def test_no_module_level_mutable_registry_state() -> None:
    import fastapi_modular_framework.framework.modules as pkg

    for name in ("registry", "manifest", "spec", "legacy", "errors"):
        tree = ast.parse((Path(pkg.__file__).parent / f"{name}.py").read_text())
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and name != "legacy":
                assert not isinstance(node.value, (ast.List, ast.Set, ast.Dict)), f"{name}.py: mutable module-level literal"
    assert isinstance(MANIFEST, tuple)


# ------------------------------------------------------------------ Import safety
def _run(*parts: str) -> str:
    code = "\n".join(textwrap.dedent(part) for part in parts)
    result = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + code],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


_LOADED = """
    import sys
    PREFIXES = ("fastapi_modular_framework.providers", "fastapi_modular_framework.queue", "fastapi_modular_framework.scheduler", "fastapi_modular_framework.notifications", "fastapi_modular_framework.storage",
                "fastapi_modular_framework.rate_limiting", "fastapi_modular_framework.cache", "fastapi_modular_framework.events", "fastapi_modular_framework.models", "fastapi_modular_framework.database",
                "fastapi_modular_framework.core", "fastapi_modular_framework.api", "sqlalchemy", "redis", "boto3", "jwt", "argon2")
    print(sorted(m for m in sys.modules if m.startswith(PREFIXES)))
"""


def test_importing_manifest_loads_no_provider_or_optional_module() -> None:
    assert _run("import fastapi_modular_framework.framework.modules.manifest", _LOADED) == "[]"


def test_registry_creation_and_resolution_load_no_provider() -> None:
    code = """
        from fastapi_modular_framework.framework.modules import ModuleRegistry, MANIFEST, resolve_legacy_modules
        r = ModuleRegistry(MANIFEST)
        r.resolve([s.name for s in MANIFEST if not s.development_only])
        resolve_legacy_modules(object())
    """
    assert _run(code, _LOADED) == "[]"


def test_framework_package_stays_a_leaf() -> None:
    for path in (ROOT / "src" / "fastapi_modular_framework" / "framework").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            targets = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                targets = [node.module]
            for target in targets:
                if target == "app" or (target.startswith("app.") and not target.startswith("fastapi_modular_framework.framework")):
                    pytest.fail(f"{path.relative_to(ROOT)} imports {target}")


def test_core_never_statically_imports_optional_modules() -> None:
    optional = ("cache", "events", "queue", "scheduler", "notifications", "storage", "rate_limiting")
    for path in (ROOT / "src" / "fastapi_modular_framework" / "core").glob("*.py"):
        for node in ast.parse(path.read_text()).body:  # top level only: lazy imports are allowed
            targets = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                targets = [node.module]
            for target in targets:
                assert not any(target == f"app.{m}" or target.startswith(f"app.{m}.") for m in optional), (path.name, target)


def test_registry_creation_by_the_factory_adds_no_provider_imports() -> None:
    """Phase 2 keeps the legacy provider path; the registry must add nothing on top of it."""
    watch = "[['app','scheduler'],['app','notifications'],['app','storage'],['app','rate_limiting'],['app','queue']]"
    with_registry = _run(f"""
        import sys
        from fastapi_modular_framework.framework.modules import ModuleRegistry, MANIFEST
        import fastapi_modular_framework.providers
        ModuleRegistry(MANIFEST)
        print(sorted(m for m in sys.modules if m.split('.')[:2] in {watch}))
    """)
    without = _run(f"""
        import sys
        import fastapi_modular_framework.providers
        print(sorted(m for m in sys.modules if m.split('.')[:2] in {watch}))
    """)
    assert with_registry == without
