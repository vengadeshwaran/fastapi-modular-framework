"""STEP 8 Phase 6 correction: project providers and settings in the CLI processes (queue/scheduler/events)."""

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest

from fastapi_modular_framework.core import config as config_module
from fastapi_modular_framework.core.application import create_application
from fastapi_modular_framework.framework.modules import InvalidModuleConfigurationError, ModuleLoadError
from fastapi_modular_framework.framework.modules.project import load_factory, load_provider_classes, validate_dotted_path
from fastapi_modular_framework.cli.generators.module_selection import resolve_selection
from fastapi_modular_framework.cli.generators.project import ProjectGenerator
from tests.helpers import make_settings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = "tests.project_integration_fixtures"


# --------------------------------------------------------------------- framework-level mechanism
def test_unset_factory_keeps_the_framework_providers() -> None:
    settings = make_settings(FRAMEWORK_MODULES=["core"])
    assert settings.FRAMEWORK_PROVIDER_FACTORY is None
    app = create_application(settings)
    assert not hasattr(app.state, "marker")
    assert [type(p).__name__ for p in app.state.providers.providers] == ["CoreServiceProvider"]


def test_the_factory_supplies_the_providers() -> None:
    settings = make_settings(FRAMEWORK_MODULES=["core"], FRAMEWORK_PROVIDER_FACTORY=f"{FIXTURES}:with_marker")
    app = create_application(settings)
    assert app.state.marker == "project-provider"
    assert [type(p).__name__ for p in app.state.providers.providers] == ["CoreServiceProvider", "MarkerProvider"]


def test_explicit_provider_classes_win_over_the_factory() -> None:
    from fastapi_modular_framework.providers.core import CoreServiceProvider

    settings = make_settings(FRAMEWORK_MODULES=["core"], FRAMEWORK_PROVIDER_FACTORY=f"{FIXTURES}:with_marker")
    app = create_application(settings, provider_classes=(CoreServiceProvider,))
    assert not hasattr(app.state, "marker")


def test_the_settings_object_is_not_mutated() -> None:
    settings = make_settings(FRAMEWORK_MODULES=["core", "cache"], FRAMEWORK_PROVIDER_FACTORY=f"{FIXTURES}:with_marker")
    before = settings.model_dump()
    app = create_application(settings)
    assert settings.model_dump() == before
    assert app.state.settings is not settings  # the application runs on its own effective copy


@pytest.mark.parametrize("value", ["nope", "a.b", "a:b:c", "a-b:c", "1a:b", ":x", "a.b:"])
def test_invalid_factory_paths_are_rejected(value: str) -> None:
    with pytest.raises(Exception, match="FRAMEWORK_PROVIDER_FACTORY"):
        make_settings(FRAMEWORK_PROVIDER_FACTORY=value)
    with pytest.raises(InvalidModuleConfigurationError):
        validate_dotted_path(value, "x")


def test_blank_factory_means_none() -> None:
    assert make_settings(FRAMEWORK_PROVIDER_FACTORY="  ").FRAMEWORK_PROVIDER_FACTORY is None


def test_factory_errors_are_useful_and_sanitized() -> None:
    settings = make_settings(FRAMEWORK_MODULES=["core"])
    with pytest.raises(ModuleLoadError) as missing:
        load_provider_classes("no_such_project_pkg.providers:provider_classes", settings)
    assert "no_such_project_pkg" in str(missing.value)
    with pytest.raises(ModuleLoadError, match="RuntimeError while building the provider list") as raised:
        load_provider_classes(f"{FIXTURES}:raises_with_secret", settings)
    assert "TOP-SECRET-VALUE" not in str(raised.value) and raised.value.__cause__ is None
    with pytest.raises(InvalidModuleConfigurationError, match="not a ServiceProvider"):
        load_provider_classes(f"{FIXTURES}:returns_garbage", settings)
    with pytest.raises(InvalidModuleConfigurationError, match="not callable"):
        load_factory(f"{FIXTURES}:NOT_CALLABLE", "provider factory")
    with pytest.raises(ModuleLoadError, match="attribute|nothing"):
        load_factory(f"{FIXTURES}:missing_function", "provider factory")


def test_create_application_reports_a_broken_factory() -> None:
    with pytest.raises(ModuleLoadError):
        create_application(make_settings(FRAMEWORK_MODULES=["core"], FRAMEWORK_PROVIDER_FACTORY="no_such_pkg:factory"))


def test_get_settings_uses_the_settings_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    config_module.get_settings.cache_clear()
    monkeypatch.setenv("FRAMEWORK_SETTINGS_FACTORY", f"{FIXTURES}:project_settings")
    try:
        settings = config_module.get_settings()
        assert settings.APP_NAME == "From Factory"
        assert settings.CACHE_DRIVER == "memory"
        assert settings.FRAMEWORK_MODULES == ["core", "cache"]
    finally:
        config_module.get_settings.cache_clear()


def test_get_settings_returns_effective_flags_for_the_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """Explicit mode: the *_ENABLED flags the CLI commands read must reflect the module set."""
    from tests import project_integration_fixtures as fixtures

    monkeypatch.setattr(fixtures, "project_settings", lambda: make_settings(FRAMEWORK_MODULES=["core", "database", "queue"]))
    config_module.get_settings.cache_clear()
    monkeypatch.setenv("FRAMEWORK_SETTINGS_FACTORY", f"{FIXTURES}:project_settings")
    try:
        assert config_module.get_settings().QUEUE_ENABLED is True
        assert config_module.get_settings().SCHEDULER_ENABLED is False
    finally:
        config_module.get_settings.cache_clear()


def test_get_settings_rejects_a_factory_that_does_not_return_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    config_module.get_settings.cache_clear()
    monkeypatch.setenv("FRAMEWORK_SETTINGS_FACTORY", f"{FIXTURES}:wrong_settings")
    try:
        with pytest.raises(InvalidModuleConfigurationError, match="must return a Settings instance"):
            config_module.get_settings()
    finally:
        config_module.get_settings.cache_clear()


def test_without_the_variable_get_settings_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FRAMEWORK_SETTINGS_FACTORY", raising=False)
    config_module.get_settings.cache_clear()
    try:
        assert type(config_module.get_settings()) is config_module.Settings
    finally:
        config_module.get_settings.cache_clear()


def test_the_framework_stays_independent_of_projects() -> None:
    runtime = [ROOT / "src" / "fastapi_modular_framework" / "core", ROOT / "src" / "fastapi_modular_framework" / "framework"]
    sources = "\n".join(p.read_text() for d in runtime for p in d.rglob("*.py"))
    assert "get_project_settings" not in sources and "providers:provider_classes" not in sources


# ------------------------------------------------------------ generated projects, real processes
def build_project(base: Path, name: str, modules: list[str], marker: str) -> Path:
    target = ProjectGenerator(base, modules=resolve_selection(modules).modules).generate(name).target
    package = target.name.replace("-", "_")
    mods = target / package / "modules"
    if (mods / "queue").exists():
        (mods / "queue" / "jobs" / "__init__.py").write_text(textwrap.dedent(f'''
            from pathlib import Path

            from fastapi_modular_framework.queue.job import Job


            class Mark(Job):
                def __init__(self, path: str) -> None:
                    self.path = path

                def handle(self) -> None:
                    Path(self.path).write_text("{marker}")


            JOBS = (Mark,)
        '''))
    if (mods / "scheduler").exists():
        (mods / "scheduler" / "tasks" / "__init__.py").write_text(textwrap.dedent(f'''
            import os
            from pathlib import Path


            def register(scheduler):
                @scheduler.every_minute(name="mark-{marker}")
                def mark():
                    Path(os.environ["TASK_MARK"]).write_text("{marker}")
        '''))
    if (mods / "events").exists():
        (mods / "events" / "listeners" / "__init__.py").write_text(textwrap.dedent(f'''
            class Listener:
                def handle(self, event):
                    pass


            LISTENERS = (("project.{marker}", Listener),)
        '''))
    return target


def project_env(target: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_PATH", "FRAMEWORK_MODULES", "ENVIRONMENT",
                                                            "FRAMEWORK_SETTINGS_FACTORY", "FRAMEWORK_PROVIDER_FACTORY"}}
    env.update(PYTHONDONTWRITEBYTECODE="1", FRAMEWORK_PATH=str(ROOT), DATABASE_URL=f"sqlite:///{target}/test.db",
               SCHEDULER_LOCK_DRIVER="memory", LOG_LEVEL="WARNING")
    env.update(extra)
    return env


def manage(target: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "manage.py", *args], cwd=target, env=project_env(target, **env),
                          capture_output=True, text=True, timeout=180, check=False)


PREPARE = textwrap.dedent(
    """
    import asyncio, os, sys
    sys.path.insert(0, os.getcwd())
    package = [d for d in os.listdir(".") if os.path.isfile(os.path.join(d, "main.py"))][0]
    import importlib
    web = importlib.import_module(package + ".main").app
    from fastapi_modular_framework.database.base import Base
    from fastapi_modular_framework.database.session import create_db_engine
    import fastapi_modular_framework.queue.models, fastapi_modular_framework.scheduler.models
    Base.metadata.create_all(create_db_engine(web.state.settings))
    from fastapi_modular_framework.queue.manager import QueueManager
    jobs = importlib.import_module(package + ".modules.queue.jobs")
    asyncio.run(web.state.container.resolve(QueueManager).dispatch(jobs.Mark(os.environ["JOB_MARK"])))
    """
)


def prepare(target: Path, **env: str) -> None:
    result = subprocess.run([sys.executable, "-c", PREPARE], cwd=target, env=project_env(target, **env), capture_output=True,
                            text=True, timeout=180, check=False)
    assert result.returncode == 0, result.stderr[-2500:]


def test_queue_worker_runs_project_jobs(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["queue", "database"], "job-ran")
    mark = tmp_path / "job.txt"
    prepare(target, JOB_MARK=str(mark))
    result = manage(target, "queue:work", "--once")
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert mark.read_text() == "job-ran" and "succeeded=1" in result.stdout


def test_scheduler_run_and_work_run_project_tasks(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["scheduler"], "task-ran")
    mark = tmp_path / "task.txt"
    prepare(target, JOB_MARK=str(tmp_path / "unused.txt"))
    listed = manage(target, "schedule:list", TASK_MARK=str(mark))
    assert listed.returncode == 0 and "mark-task-ran" in listed.stdout
    result = manage(target, "schedule:run", TASK_MARK=str(mark))
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert mark.read_text() == "task-ran" and "1 success" in result.stdout
    mark.unlink()
    result = manage(target, "schedule:work", "--once", TASK_MARK=str(mark))
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert mark.read_text() == "task-ran" and "failed=0" in result.stdout


def test_event_list_shows_project_listeners(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["events"], "evt")
    result = manage(target, "event:list")
    assert result.returncode == 0, result.stderr[-2000:]
    assert "project.evt" in result.stdout and "Listener" in result.stdout
    # the framework itself registers nothing: the project provider is what produced the listener
    assert "No listeners registered." not in result.stdout


def test_a_real_environment_variable_wins_over_manage_py(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["events"], "evt")
    result = manage(target, "event:list", FRAMEWORK_SETTINGS_FACTORY="no_such_settings_pkg:make")
    assert result.returncode == 2 and "Configuration error" in result.stderr and "no_such_settings_pkg" in result.stderr
    assert "Traceback" not in result.stderr


def test_core_only_cli_works_without_optional_packages(tmp_path: Path) -> None:
    target = ProjectGenerator(tmp_path, modules=("core",)).generate("Plain").target
    for command in (("list",), ("version",)):
        result = manage(target, *command)
        assert result.returncode == 0, result.stderr[-2000:]
    assert "queue:work" not in manage(target, "list").stdout
    code = textwrap.dedent(
        """
        import importlib.abc, os, sys
        blocked = {"sqlalchemy", "alembic", "psycopg", "jwt", "argon2", "redis", "boto3", "cronsim", "jinja2", "firebase_admin"}
        class B(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path, target=None):
                if name.split(".")[0] in blocked: raise ImportError("BLOCKED " + name)
        sys.meta_path.insert(0, B())
        sys.argv = ["manage.py", "list"]
        sys.path.insert(0, os.getcwd())
        import runpy; runpy.run_path("manage.py", run_name="__main__")
        """
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=target, env=project_env(target), capture_output=True, text=True,
                            timeout=120, check=False)
    assert result.returncode == 0, result.stderr[-2000:]


def test_two_projects_use_their_own_provider_factories(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = build_project(tmp_path / "a", "Alpha", ["events"], "alpha")
    two = build_project(tmp_path / "b", "Beta", ["events"], "beta")
    first, second = manage(one, "event:list"), manage(two, "event:list")
    assert "project.alpha" in first.stdout and "project.beta" not in first.stdout
    assert "project.beta" in second.stdout and "project.alpha" not in second.stdout
    settings = lambda t: (t / "config" / "settings.py").read_text()  # noqa: E731
    assert "alpha.providers:provider_classes" in settings(one) and "beta.providers:provider_classes" in settings(two)
    # a project's worker must not see the other project's job
    q1 = build_project(tmp_path / "a", "Qone", ["queue", "database"], "one")
    q2 = build_project(tmp_path / "b", "Qtwo", ["queue", "database"], "two")
    prepare(q1, JOB_MARK=str(tmp_path / "one.txt"))
    prepare(q2, JOB_MARK=str(tmp_path / "two.txt"))
    assert manage(q1, "queue:work", "--once").returncode == 0 and manage(q2, "queue:work", "--once").returncode == 0
    assert (tmp_path / "one.txt").read_text() == "one" and (tmp_path / "two.txt").read_text() == "two"


def test_project_providers_load_only_for_enabled_modules(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["scheduler", "events"], "x")
    code = textwrap.dedent(
        """
        import json, os, sys
        sys.path.insert(0, os.getcwd())
        os.environ["FRAMEWORK_PATH"] = sys.argv[1]
        from config.settings import get_project_settings
        from hub.providers import provider_classes
        names = [c.__name__ for c in provider_classes(get_project_settings())]
        print(json.dumps([names, sorted(m for m in sys.modules if m.startswith("hub.") and ("queue" in m or "scheduler" in m or "events" in m))]))
        """
    )

    def run(modules: str) -> tuple[list[str], list[str]]:
        result = subprocess.run([sys.executable, "-c", code, str(ROOT)], cwd=target,
                                env=project_env(target, FRAMEWORK_MODULES=modules), capture_output=True, text=True, timeout=120, check=False)
        assert result.returncode == 0, result.stderr[-2000:]
        return tuple(json.loads(result.stdout.strip().splitlines()[-1]))  # type: ignore[return-value]

    names, loaded = run('["core","database","queue","scheduler","events"]')
    assert "ProjectSchedulerServiceProvider" in names and "ProjectEventServiceProvider" in names
    assert "hub.providers.scheduler" in loaded
    names, loaded = run('["core"]')
    assert names == ["CoreServiceProvider"] and loaded == []  # nothing of the disabled modules is imported
    names, loaded = run('["core","events"]')
    assert names == ["CoreServiceProvider", "ProjectEventServiceProvider"]
    assert not any("scheduler" in m or "queue" in m for m in loaded)


def test_broken_project_provider_gives_a_clean_cli_error(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["events"], "evt")
    provider = target / "hub" / "providers" / "events.py"
    provider.write_text("import module_that_does_not_exist\n")
    result = manage(target, "event:list")
    assert result.returncode == 2 and "Configuration error" in result.stderr and "Traceback" not in result.stderr
    assert "module_that_does_not_exist" in result.stderr  # useful: says what is missing
    provider.write_text('raise RuntimeError("TOP-SECRET-VALUE")\n')
    result = manage(target, "event:list")
    assert result.returncode == 2 and "Configuration error" in result.stderr
    assert "TOP-SECRET-VALUE" not in result.stderr + result.stdout and "RuntimeError" in result.stderr


def test_legacy_framework_cli_is_unchanged() -> None:
    env = {k: v for k, v in os.environ.items() if k not in {"FRAMEWORK_SETTINGS_FACTORY", "FRAMEWORK_PROVIDER_FACTORY", "FRAMEWORK_MODULES"}}
    result = subprocess.run([sys.executable, "manage.py", "list"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 0 and "queue:work" in result.stdout and "create:project" in result.stdout


def test_generated_manage_py_and_settings_wire_the_integration(tmp_path: Path) -> None:
    target = build_project(tmp_path, "Hub", ["queue", "database"], "q")
    manage_py = (target / "manage.py").read_text()
    assert 'os.environ.setdefault("FRAMEWORK_SETTINGS_FACTORY", SETTINGS_FACTORY)' in manage_py
    assert 'SETTINGS_FACTORY = "config.settings:get_project_settings"' in manage_py
    core = ProjectGenerator(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, modules=("core",)).generate("Core").target
    assert "FRAMEWORK_PROVIDER_FACTORY" not in (core / "config" / "settings.py").read_text()  # core-only: no factory
