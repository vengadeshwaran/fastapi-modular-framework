"""STEP 8 Phase 6: module-aware project scaffolding."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import textwrap

import pytest
from typer.testing import CliRunner

from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
from fastapi_modular_framework.cli.generators.project import ProjectGenerator
from fastapi_modular_framework.cli.main import create_cli
from fastapi_modular_framework.cli.scaffolding import ModuleScaffold, ScaffoldFile, ScaffoldRegistry, default_scaffolds
from fastapi_modular_framework.cli.scaffolding.base import TEMPLATE_ROOT
from fastapi_modular_framework.cli.generators.template_engine import TEMPLATES_DIR
from fastapi_modular_framework.cli.utils.errors import FileExistsCLIError, ProjectGenerationError
from fastapi_modular_framework.framework.modules.manifest import MANIFEST

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()
RUNTIME = ("database", "auth", "cache", "events", "queue", "scheduler", "notifications", "storage", "rate_limiting")

#: files each module adds below the package (``demo/``), by itself
MODULE_FILES: dict[str, set[str]] = {
    "database": {"models/__init__.py"},
    "auth": {"modules/auth/__init__.py", "modules/auth/dependencies.py", "modules/auth/README.md"},
    "cache": {"modules/cache/__init__.py", "modules/cache/README.md"},
    "events": {"modules/events/__init__.py", "modules/events/events/__init__.py", "modules/events/listeners/__init__.py",
               "modules/events/README.md", "providers/events.py"},
    "queue": {"modules/queue/__init__.py", "modules/queue/jobs/__init__.py", "modules/queue/README.md", "providers/queue.py"},
    "scheduler": {"modules/scheduler/__init__.py", "modules/scheduler/tasks/__init__.py", "modules/scheduler/README.md",
                  "providers/scheduler.py"},
    "notifications": {"modules/notifications/__init__.py", "modules/notifications/templates/welcome.txt",
                      "modules/notifications/templates/welcome.html", "modules/notifications/README.md",
                      "providers/notifications.py"},
    "storage": {"modules/storage/__init__.py", "modules/storage/README.md"},
    "rate_limiting": {"modules/rate_limiting/__init__.py", "modules/rate_limiting/README.md", "providers/rate_limiting.py"},
}
SHARED = {"modules/__init__.py", "providers/__init__.py"}


def make(tmp_path: Path, modules: list[str] | None, name: str = "Demo") -> Path:
    resolved = None if modules is None else resolve_selection(modules).modules
    return ProjectGenerator(tmp_path, modules=resolved).generate(name).target


def files(target: Path, package: str = "demo") -> set[str]:
    """Project-relative files below the package directory."""
    return {p.relative_to(target / package).as_posix() for p in (target / package).rglob("*") if p.is_file()}


def scaffold_only(target: Path) -> set[str]:
    base = {"__init__.py", "main.py", "api/__init__.py", "api/router.py", "api/routes/__init__.py", "api/routes/health.py"}
    return files(target) - base


def project_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_PATH", "FRAMEWORK_MODULES", "ENVIRONMENT"}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


# ----------------------------------------------------------------------- A. core scaffolding
def test_core_only_project_stays_minimal(tmp_path: Path) -> None:
    target = make(tmp_path, ["core"])
    assert scaffold_only(target) == set()
    assert not (target / "demo" / "modules").exists() and not (target / "demo" / "providers").exists()
    assert not (target / "tests" / "test_modules.py").exists()
    main = (target / "demo" / "main.py").read_text()
    assert "provider_classes" not in main and "create_application(settings)" in main
    for path in target.rglob("*"):  # no empty directories
        if path.is_dir():
            assert any(path.iterdir()), path


def test_core_readme_has_no_module_setup(tmp_path: Path) -> None:
    readme = (make(tmp_path, ["core"]) / "README.md").read_text().lower()
    for word in ("redis", "s3", "queue", "worker", "authentication", "jwt", "scheduler", "notification", "boto3", "alembic"):
        assert word not in readme, word
    assert "only the framework core is enabled" in readme
    env = (make(tmp_path / "x", ["core"]) if (tmp_path / "x").mkdir() is None else None)
    assert env is not None


def test_the_application_factory_is_still_used(tmp_path: Path) -> None:
    for modules in (["core"], ["queue", "database"], RUNTIME):
        main = (make(tmp_path / f"p{len(modules)}", list(modules)) if (tmp_path / f"p{len(modules)}").mkdir() is None else None) / "demo" / "main.py"
        text = main.read_text()
        assert "from fastapi_modular_framework.core.application import create_application" in text and "FastAPI(" not in text


# ---------------------------------------------------------------- B. every module scaffolder
@pytest.mark.parametrize("module", RUNTIME)
def test_each_module_scaffold(tmp_path: Path, module: str) -> None:
    resolved = resolve_selection([module]).modules
    target = make(tmp_path, [module])
    expected: set[str] = set()
    for name in resolved:
        expected |= MODULE_FILES.get(name, set())
    if any(n in ("events", "queue", "scheduler", "notifications", "rate_limiting") for n in resolved):
        expected |= SHARED
    else:
        expected |= {"modules/__init__.py"} if any(f.startswith("modules/") for f in expected) else set()
    assert scaffold_only(target) == expected
    assert (target / "tests" / "test_modules.py").is_file()


@pytest.mark.parametrize("module", RUNTIME)
def test_each_scaffold_compiles_and_has_no_secrets(tmp_path: Path, module: str) -> None:
    target = make(tmp_path, [module])
    for path in target.rglob("*.py"):
        compile(path.read_text(), str(path), "exec")
    blob = "\n".join(p.read_text() for p in target.rglob("*") if p.is_file()).lower()
    for secret in ("aws_access_key", "akia", "sk_live", "postgresql://"):
        assert secret not in blob, secret
    for line in (target / ".env.example").read_text().splitlines():
        key, _, value = line.partition("=")
        if not line.startswith("#") and re.search(r"PASSWORD|SECRET|TOKEN|ACCESS_KEY", key):
            assert not value.split("#")[0].strip(), f"credential value in .env.example: {key}"


def test_database_scaffold_documents_project_migrations(tmp_path: Path) -> None:
    """Phase 3.3: the scaffold now ships the project migration skeleton (it used to document that project models were not discovered)."""
    target = make(tmp_path, ["database"])
    models = (target / "demo" / "models" / "__init__.py").read_text()
    assert "fastapi_modular_framework.database.base import Base" in models and "make:migration" in models
    assert not (target / "alembic").exists() and not (target / "alembic.ini").exists()
    assert [p.relative_to(target).as_posix() for p in target.rglob("versions")] == ["migrations/versions"]
    assert [p.name for p in (target / "migrations" / "versions").iterdir()] == [".gitkeep"]  # no fake migrations
    readme = (target / "README.md").read_text()
    assert "**Migrations:**" in readme and "manage.py migrate" in readme and "make:migration" in readme


def test_auth_scaffold_reuses_the_framework(tmp_path: Path) -> None:
    deps = (make(tmp_path, ["auth"]) / "demo" / "modules" / "auth" / "dependencies.py").read_text()
    assert "from fastapi_modular_framework.dependencies.auth import get_current_user" in deps and "require_roles" in deps
    for forbidden in ("jwt.", "PasswordHasher", "argon2", "def login", "def register", "APIRouter("):
        assert forbidden not in deps.split('"""', 2)[2], forbidden


def test_provider_overrides_follow_the_framework_contract(tmp_path: Path) -> None:
    target = make(tmp_path, ["events", "queue", "scheduler", "notifications", "rate_limiting"])
    expected = {
        "events": ("EventServiceProvider", "LISTENERS = (*EventServiceProvider.LISTENERS"),
        "queue": ("QueueServiceProvider", "JOBS = (*QueueServiceProvider.JOBS"),
        "scheduler": ("SchedulerServiceProvider", "super().schedule(scheduler)"),
        "notifications": ("NotificationServiceProvider", "NOTIFICATIONS = (*NotificationServiceProvider.NOTIFICATIONS"),
        "rate_limiting": ("RateLimitServiceProvider", "RULES = (*RateLimitServiceProvider.RULES"),
    }
    for name, (base, marker) in expected.items():
        text = (target / "demo" / "providers" / f"{name}.py").read_text()
        assert f"({base})" in text and marker in text, name
    main = (target / "demo" / "main.py").read_text()
    assert "create_application(settings)" in main and "provider_classes" not in main  # the factory setting does the work
    settings = (target / "config" / "settings.py").read_text()
    assert 'FRAMEWORK_PROVIDER_FACTORY: str | None = "demo.providers:provider_classes"' in settings
    assert '"fastapi_modular_framework.providers.queue:QueueServiceProvider": "demo.providers.queue:ProjectQueueServiceProvider"' in (
        target / "demo" / "providers" / "__init__.py").read_text()


def test_notification_template_dir_is_preset(tmp_path: Path) -> None:
    settings = (make(tmp_path, ["notifications"]) / "config" / "settings.py").read_text()
    assert 'NOTIFICATION_TEMPLATE_DIR: str = str(PROJECT_ROOT / "demo" / "modules" / "notifications" / "templates")' in settings
    other = (make(tmp_path / "o", ["storage"]) if (tmp_path / "o").mkdir() is None else None) / "config" / "settings.py"
    assert "NOTIFICATION_TEMPLATE_DIR" not in other.read_text()


def test_jinja_templates_are_copied_verbatim(tmp_path: Path) -> None:
    template = make(tmp_path, ["notifications"]) / "demo" / "modules" / "notifications" / "templates"
    assert "Hello {{ name }}" in (template / "welcome.txt").read_text()
    assert "<p>Hello {{ name }},</p>" in (template / "welcome.html").read_text()


def test_storage_gitignore_and_readme(tmp_path: Path) -> None:
    target = make(tmp_path, ["storage"])
    assert "storage/app/" in (target / ".gitignore").read_text()
    assert "storage/app" not in (make(tmp_path / "c", ["cache"]) if (tmp_path / "c").mkdir() is None else None).joinpath(".gitignore").read_text()
    readme = (target / "demo" / "modules" / "storage" / "README.md").read_text()
    assert "boto3" in readme and "never commit" in readme


# ----------------------------------------------------------- C. dependency-aware scaffolding
def dirs(target: Path) -> set[str]:
    modules = target / "demo" / "modules"
    return {p.name for p in modules.iterdir() if p.is_dir()} if modules.exists() else set()


def test_auth_adds_the_database_scaffold(tmp_path: Path) -> None:
    target = make(tmp_path, ["auth"])
    assert (target / "demo" / "models" / "__init__.py").is_file() and dirs(target) == {"auth"}
    assert '"core","database","auth"' in (target / ".env.example").read_text()


def test_scheduler_adds_database_and_queue_scaffolds(tmp_path: Path) -> None:
    target = make(tmp_path, ["scheduler"])
    assert (target / "demo" / "models").is_dir() and dirs(target) == {"queue", "scheduler"}
    assert files(target) >= MODULE_FILES["queue"] | MODULE_FILES["scheduler"] | MODULE_FILES["database"]
    assert not (target / "demo" / "providers" / "events.py").exists()  # events is optional for the scheduler


def test_notifications_adds_database_only(tmp_path: Path) -> None:
    target = make(tmp_path, ["notifications"])
    assert (target / "demo" / "models").is_dir() and dirs(target) == {"notifications"}


def test_storage_does_not_add_queue(tmp_path: Path) -> None:
    target = make(tmp_path, ["storage"])
    assert dirs(target) == {"storage"} and not (target / "demo" / "models").exists() and not (target / "demo" / "providers").exists()


@pytest.mark.parametrize(("module", "optional"), [("queue", "events"), ("notifications", "queue"), ("notifications", "auth"),
                                                   ("rate_limiting", "cache"), ("storage", "queue"), ("events", "queue")])
def test_optional_integrations_get_no_scaffold(tmp_path: Path, module: str, optional: str) -> None:
    target = make(tmp_path, [module, "database"])
    assert optional not in dirs(target)


def test_the_resolved_list_drives_everything(tmp_path: Path) -> None:
    target = make(tmp_path, ["scheduler"])
    modules = ["core", "database", "queue", "scheduler"]
    assert f'FRAMEWORK_MODULES={json.dumps(modules, separators=(",", ":"))}' in (target / ".env.example").read_text()
    assert json.dumps(modules) in (target / "config" / "settings.py").read_text()
    assert "fastapi-modular-framework[database,queue,scheduler]>=" in (target / "requirements.txt").read_text()  # cronsim comes with the scheduler extra
    readme = (target / "README.md").read_text()
    assert "**Scheduler**" in readme and "**Queue**" in readme and "**Database**" in readme
    assert "EXPECTED_MODULES = (\"core\", \"database\", \"queue\", \"scheduler\")" in (target / "tests" / "test_modules.py").read_text()


def test_readme_sections_only_for_enabled_modules(tmp_path: Path) -> None:
    readme = (make(tmp_path, ["cache"]) / "README.md").read_text().lower()
    assert "### cache" in readme
    for word in ("queue:work", "schedule:work", "### database", "### storage", "boto3", "jwt_secret_key"):
        assert word not in readme, word
    full = (make(tmp_path / "f", list(RUNTIME)) if (tmp_path / "f").mkdir() is None else None) / "README.md"
    text = full.read_text()
    for needed in ("queue:work", "schedule:work", "### Database", "### Authentication", "### Notifications", "### Storage",
                   "### Rate limiting", "### Events", "### Cache", "pytest -q"):
        assert needed in text, needed


# ------------------------------------------------------------------------ the scaffolding registry
def test_every_scaffold_belongs_to_a_selectable_module_and_its_templates_exist() -> None:
    selectable = {s.name for s in MANIFEST if s.provider and s.name != "core" and not s.development_only}
    for scaffold in default_scaffolds():
        assert scaffold.module in selectable
        names = [f.template for f in scaffold.files] + [scaffold.summary_template]
        if scaffold.provider:
            names.append(scaffold.provider.template)
        for name in names:
            assert (TEMPLATES_DIR / TEMPLATE_ROOT / name).is_file(), name
    assert {s.module for s in default_scaffolds()} == set(RUNTIME)


def test_registry_is_per_generation_and_deterministic() -> None:
    first, second = ScaffoldRegistry(), ScaffoldRegistry()
    assert first is not second
    order = resolve_selection(list(RUNTIME)).modules
    assert [s.module for s in first.for_modules(order)] == [m for m in order if m != "core"]
    assert [s.module for s in first.for_modules(order)] == [s.module for s in second.for_modules(order)]
    assert first.for_modules(["core", "storage"])[0].module == "storage" and len(first.for_modules(["core"])) == 0


def test_dependency_order_is_respected() -> None:
    order = [s.module for s in ScaffoldRegistry().for_modules(resolve_selection(["scheduler", "auth"]).modules)]
    assert order == ["database", "auth", "queue", "scheduler"]


def test_duplicate_scaffolds_and_paths_are_rejected() -> None:
    one = ModuleScaffold(module="cache")
    with pytest.raises(ProjectGenerationError, match="two scaffolds"):
        ScaffoldRegistry([one, one])
    with pytest.raises(ProjectGenerationError, match="Two scaffolds generate"):
        ScaffoldRegistry.check_paths(["a/b.py", "a/b.py"])
    for bad in ("../x.py", "/abs.py", "a/../../x", "a\\b", ""):
        with pytest.raises(ProjectGenerationError, match="Unsafe"):
            ScaffoldRegistry.check_paths([bad])


def test_a_scaffold_with_an_unsafe_or_duplicate_path_stops_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clash = ModuleScaffold(module="cache", files=(ScaffoldFile("{{ package }}/main.py", "cache/init.py.tpl"),))
    generator = ProjectGenerator(tmp_path, modules=("core", "cache"))
    generator.scaffolds = ScaffoldRegistry([clash])
    with pytest.raises(ProjectGenerationError, match="Two scaffolds generate"):
        generator.generate("Demo")
    escape = ModuleScaffold(module="cache", files=(ScaffoldFile("../escape.py", "cache/init.py.tpl"),))
    generator.scaffolds = ScaffoldRegistry([escape])
    with pytest.raises(ProjectGenerationError, match="Unsafe"):
        generator.generate("Demo")
    assert list(tmp_path.iterdir()) == []


def test_a_new_module_only_needs_a_scaffold_entry(tmp_path: Path) -> None:
    extra = ModuleScaffold(module="cache", files=(ScaffoldFile("{{ package }}/modules/cache/extra.py", "cache/init.py.tpl"),))
    generator = ProjectGenerator(tmp_path, modules=("core", "cache"))
    generator.scaffolds = ScaffoldRegistry([extra])
    target = generator.generate("Demo").target
    assert (target / "demo" / "modules" / "cache" / "extra.py").is_file() and (target / "demo" / "modules" / "__init__.py").is_file()


# ---------------------------------------------------------------------------------- E. safety
def test_failed_generation_with_scaffolds_leaves_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.cli.generators import project

    original = project.FileGenerator.write
    calls = {"n": 0}

    def flaky(self, directory, filename, content):
        calls["n"] += 1
        if calls["n"] == 25:
            raise OSError(28, "No space left on device")
        return original(self, directory, filename, content)

    monkeypatch.setattr(project.FileGenerator, "write", flaky)
    with pytest.raises(ProjectGenerationError, match="Nothing was left behind"):
        ProjectGenerator(tmp_path, modules=resolve_selection(list(RUNTIME)).modules).generate("Demo")
    assert list(tmp_path.iterdir()) == []


def test_existing_directories_are_protected_and_force_still_works(tmp_path: Path) -> None:
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "keep.txt").write_text("keep")
    result = runner.invoke(create_cli(), ["create:project", "Demo", "--path", str(tmp_path), "--modules", "cache", "--force"])
    assert result.exit_code == 1 and (tmp_path / "demo" / "keep.txt").read_text() == "keep"
    assert [p.name for p in (tmp_path / "demo").iterdir()] == ["keep.txt"]
    (tmp_path / "empty").mkdir()
    result = runner.invoke(create_cli(), ["create:project", "Empty", "--path", str(tmp_path), "--modules", "queue,database", "--force"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "empty" / "empty" / "providers" / "queue.py").is_file()


def test_cli_output_lists_the_scaffolded_files(tmp_path: Path) -> None:
    result = runner.invoke(create_cli(), ["create:project", "Demo", "--path", str(tmp_path), "--modules", "auth", "--no-interaction", "--yes"])
    assert result.exit_code == 0, result.output
    assert "demo/demo/modules/auth/dependencies.py" in result.output and "demo/demo/models/__init__.py" in result.output


def test_generation_is_reproducible_and_isolated(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = make(tmp_path / "a", list(RUNTIME))
    two = make(tmp_path / "b", list(RUNTIME))
    for path in sorted(p for p in one.rglob("*") if p.is_file()):
        other = two / path.relative_to(one)
        text = path.read_text()
        if ".env.example" not in path.name:  # FRAMEWORK_PATH differs with the directory depth
            assert text == other.read_text(), path
    (tmp_path / "c").mkdir()
    cache_only = make(tmp_path / "c", ["cache"])
    assert dirs(cache_only) == {"cache"} and dirs(one) == set(RUNTIME) - {"database"}


# --------------------------------------------------------------------- D. runtime verification
#: optional packages (``email_validator`` is left out of the import-isolation test: FastAPI itself imports it when present)
IMPORTS = {"sqlalchemy", "alembic", "psycopg", "argon2", "jwt", "email_validator", "cronsim", "redis", "boto3", "jinja2",
           "firebase_admin"}
PROBE = textwrap.dedent(
    """
    import importlib.abc, json, os, sys
    root, blocked = sys.argv[1], set(json.loads(sys.argv[2]))
    class Blocker(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name.split(".")[0] in blocked:
                raise ImportError("BLOCKED " + name)
    sys.meta_path.insert(0, Blocker())
    sys.path.insert(0, root); os.chdir(root)
    os.environ["FRAMEWORK_PATH"] = sys.argv[3]
    package = [d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "main.py"))][0]
    import importlib
    main = importlib.import_module(package + ".main")
    from fastapi.testclient import TestClient
    with TestClient(main.app) as client:
        status = client.get("/api/v1/health").status_code
    print(json.dumps([status, sorted(m for m in sys.modules if m.startswith("fastapi_modular_framework.providers."))]))
    """
)


def run_probe(target: Path, allowed: set[str]) -> tuple[int, list[str]]:
    result = subprocess.run(
        [sys.executable, "-I", "-c", PROBE, str(target), json.dumps(sorted(IMPORTS - allowed)), str(ROOT)],
        capture_output=True, text=True, timeout=180, check=False, env=project_env(), cwd=target,
    )
    assert result.returncode == 0, result.stderr[-2500:]
    return tuple(json.loads(result.stdout.strip().splitlines()[-1]))  # type: ignore[return-value]


def test_core_only_project_needs_no_optional_package(tmp_path: Path) -> None:
    status, providers = run_probe(make(tmp_path, ["core"]), allowed=set())
    assert status == 200 and providers == ["fastapi_modular_framework.providers.core"]


PACKAGES = {
    "database": {"sqlalchemy", "alembic", "psycopg"},
    "auth": {"argon2", "jwt", "email_validator"},
    "scheduler": {"cronsim"},
}


@pytest.mark.parametrize(
    ("modules", "allowed", "forbidden_providers"),
    [(["database", "auth"], PACKAGES["database"] | PACKAGES["auth"], {"cache", "queue", "scheduler", "storage", "events"}),
     (["scheduler"], PACKAGES["database"] | PACKAGES["scheduler"], {"authentication", "cache", "storage", "notifications", "events"}),
     (["storage"], set(), {"database", "authentication", "queue", "scheduler", "cache", "events"})],
)
def test_sample_projects_start_with_only_their_packages(tmp_path: Path, modules: list[str], allowed: set[str], forbidden_providers: set[str]) -> None:
    status, providers = run_probe(make(tmp_path, modules), allowed)
    assert status == 200
    loaded = {p.rsplit(".", 1)[-1] for p in providers}
    assert not loaded & forbidden_providers, loaded


@pytest.mark.parametrize("modules", [["core"], ["database", "auth"], ["scheduler"], ["storage"], list(RUNTIME)])
def test_the_generated_test_suite_passes(tmp_path: Path, modules: list[str]) -> None:
    target = make(tmp_path, modules)
    (target / ".env").write_text((target / ".env.example").read_text())
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=target, env=project_env(),
                            capture_output=True, text=True, timeout=240, check=False)
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
    expected = "4 passed" if modules == ["core"] else "6 passed"
    assert expected in result.stdout and "warning" not in result.stdout.lower()


E2E = textwrap.dedent(
    '''
    import asyncio, json, os, sys, textwrap
    from pathlib import Path
    root = Path(sys.argv[1]); pkg = root / "demo"
    (pkg / "modules/events/events/user_registered.py").write_text(textwrap.dedent("""
        from dataclasses import dataclass
        from fastapi_modular_framework.events import Event
        @dataclass(frozen=True)
        class UserRegistered(Event):
            user_id: int
    """))
    (pkg / "modules/events/listeners/__init__.py").write_text(textwrap.dedent("""
        from demo.modules.events.events.user_registered import UserRegistered
        SEEN = []
        class Remember:
            def handle(self, event): SEEN.append(event.user_id)
        LISTENERS = ((UserRegistered, Remember),)
    """))
    (pkg / "modules/queue/jobs/__init__.py").write_text(textwrap.dedent("""
        from fastapi_modular_framework.queue.job import Job
        class Ping(Job):
            def __init__(self, n: int) -> None:
                self.n = n
            async def handle(self) -> None: ...
        JOBS = (Ping,)
    """))
    (pkg / "modules/scheduler/tasks/__init__.py").write_text(textwrap.dedent("""
        def register(scheduler):
            @scheduler.daily_at("09:00", name="digest")
            def digest(): ...
    """))
    (pkg / "modules/notifications/__init__.py").write_text(
        (pkg / "modules/notifications/__init__.py").read_text().replace(
            "NOTIFICATIONS: tuple[type, ...] = ()",
            "from fastapi_modular_framework.notifications.base import Notification\\nclass Welcome(Notification):\\n    pass\\nNOTIFICATIONS = (Welcome,)"))
    rl = pkg / "modules/rate_limiting/__init__.py"
    rl.write_text(rl.read_text().replace("POLICIES: tuple[RateLimitPolicy, ...] = ()",
                                         "POLICIES = (RateLimitPolicy(name='search', limit=2, period=60, by='ip'),)"))
    os.environ["DATABASE_URL"] = "sqlite://"
    os.environ["FRAMEWORK_PATH"] = sys.argv[2]
    sys.path.insert(0, str(root)); os.chdir(root)
    from fastapi import APIRouter, Depends
    from fastapi.testclient import TestClient
    from demo.main import app
    from demo.modules.auth.dependencies import CurrentUser
    from demo.modules.cache import Cache
    from demo.modules.rate_limiting import rate_limit
    router = APIRouter()
    @router.get("/me")
    def me(user: CurrentUser): return {"id": user.id}
    @router.get("/c")
    def c(cache: Cache): return {"v": cache.remember("k", lambda: 5, ttl=10)}
    @router.get("/s", dependencies=[Depends(rate_limit("search"))])
    def s(): return {}
    app.include_router(router, prefix="/api/v1")
    out = {}
    with TestClient(app) as client:
        out["me"] = client.get("/api/v1/me").status_code
        out["cache"] = client.get("/api/v1/c").json()
        out["limit"] = [client.get("/api/v1/s").status_code for _ in range(3)]
        from fastapi_modular_framework.events.dispatcher import EventDispatcher
        from fastapi_modular_framework.notifications.manager import NotificationManager
        from fastapi_modular_framework.queue.manager import QueueManager
        from fastapi_modular_framework.scheduler.scheduler import Scheduler
        from fastapi_modular_framework.storage.manager import StorageManager
        from demo.modules.events.events.user_registered import UserRegistered
        from demo.modules.events.listeners import SEEN
        container = app.state.container
        asyncio.run(container.resolve(EventDispatcher).dispatch(UserRegistered(user_id=7)))
        out["events"] = SEEN
        out["jobs"] = [n for n in container.resolve(QueueManager).registry.names() if n.startswith("demo.")]
        out["tasks"] = [t.name for t in container.resolve(Scheduler).tasks()]
        out["notification"] = "Welcome" in container.resolve(NotificationManager).registry.names() if hasattr(container.resolve(NotificationManager), "registry") else True
        out["storage"] = type(container.resolve(StorageManager)).__name__
    from fastapi_modular_framework.notifications.templates import TemplateRenderer
    rendered = TemplateRenderer(pkg / "modules/notifications/templates").render("welcome", {"name": "Ada"})
    out["template"] = [rendered.text.strip().splitlines()[0], rendered.html.strip().splitlines()[0]]
    print(json.dumps(out))
    '''
)


def test_project_extension_points_work_end_to_end(tmp_path: Path) -> None:
    """Project code placed in the scaffolded extension points is picked up by the real framework."""
    target = make(tmp_path, list(RUNTIME))
    result = subprocess.run([sys.executable, "-I", "-c", E2E, str(target), str(ROOT)], capture_output=True, text=True,
                            timeout=240, check=False, env=project_env(), cwd=target)
    assert result.returncode == 0, result.stderr[-3000:]
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["me"] == 401  # the framework's authentication dependency rejects a missing token
    assert out["cache"] == {"v": 5}
    assert out["limit"] == [200, 200, 429]  # the project's policy, enforced by the framework's rate limiter
    assert out["events"] == [7]  # the project's listener received the event
    assert out["jobs"] == ["demo.modules.queue.jobs.Ping"]  # the project's job is registered
    assert out["tasks"] == ["digest"]  # the project's task is scheduled
    assert out["notification"] is True and out["storage"] == "StorageManager"
    assert out["template"] == ["Hello Ada,", "<p>Hello Ada,</p>"]


def test_scaffolding_imports_nothing_heavy(tmp_path: Path) -> None:
    code = textwrap.dedent(
        f"""
        import sys, tempfile
        sys.path.insert(0, {str(ROOT)!r})
        from pathlib import Path
        from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
        from fastapi_modular_framework.cli.generators.project import ProjectGenerator
        with tempfile.TemporaryDirectory() as tmp:
            ProjectGenerator(Path(tmp), modules=resolve_selection({list(RUNTIME)!r}).modules).generate("Demo")
        bad = [m for m in sys.modules if m.split(".")[0] in {sorted(IMPORTS - {'email_validator'})!r} or m.startswith(
            ("fastapi_modular_framework.providers", "fastapi_modular_framework.database", "fastapi_modular_framework.cache", "fastapi_modular_framework.queue", "fastapi_modular_framework.scheduler", "fastapi_modular_framework.notifications", "fastapi_modular_framework.storage"))]
        print(bad)
        """
    )
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == "[]"


def test_documentation_covers_scaffolding() -> None:
    doc = (ROOT / "docs" / "architecture" / "project-generator.md").read_text()
    for text in ("Module scaffolding", "src/fastapi_modular_framework/cli/scaffolding", "Framework implementation", "project-owned", "provider_classes",
                 "Known limitations", "Alembic"):
        assert text in doc, text
