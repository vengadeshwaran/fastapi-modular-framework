#!/usr/bin/env python
"""Clean-environment verification of the built distribution (Phase 7).

Builds nothing: it takes the wheel in ``dist/`` (run ``python -m build`` first), creates a *fresh virtual
environment per scenario*, installs the wheel with the scenario's extras, generates a project OUTSIDE the
framework repository and checks that it runs against the installed package: import location, absence of the
``app`` namespace, optional packages that must NOT be installed, generated project tests, CLI commands, the project's
``health`` command and its ``make:*`` generators.

    python tools/verify_packaging.py            # all scenarios
    python tools/verify_packaging.py core cache # selected scenarios

Network access is needed to download the dependencies from the package index. Nothing is published.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
OPTIONAL = ("sqlalchemy", "alembic", "psycopg", "jwt", "argon2", "redis", "boto3", "cronsim", "jinja2", "firebase_admin", "email_validator")


@dataclass
class Scenario:
    name: str
    extras: str
    modules: str  # --modules value for create:project ('' = core only)
    present: tuple[str, ...] = ()  # import names that must be importable
    absent: tuple[str, ...] = ()  # import names that must NOT be installed
    commands: tuple[tuple[str, ...], ...] = ()  # manage.py commands that must exit 0
    env: dict[str, str] = field(default_factory=dict)
    project_migrations: bool = False  # also run the project-migration end-to-end scenario (Phase 3.3)


SCENARIOS = (
    Scenario("core", "", "", absent=OPTIONAL, commands=(("list",), ("version",))),
    Scenario(
        "database-auth", "database,auth", "auth", present=("sqlalchemy", "alembic", "psycopg", "jwt", "argon2", "email_validator"),
        absent=("redis", "boto3", "cronsim", "firebase_admin"), commands=(("list",), ("migrate:status",)),
    ),
    Scenario(
        "project-migrations", "database,auth", "auth", present=("sqlalchemy", "alembic"), absent=("redis", "boto3", "cronsim", "firebase_admin"),
        commands=(("list",),), project_migrations=True,
    ),
    Scenario("cache", "cache", "cache", absent=OPTIONAL, commands=(("list",), ("cache:check",))),
    Scenario(
        "scheduler", "scheduler", "scheduler", present=("sqlalchemy", "alembic", "cronsim"), absent=("redis", "boto3", "jwt", "argon2"),
        commands=(("queue:check",), ("schedule:list",), ("schedule:run",), ("queue:work", "--once")),
    ),
    Scenario("storage", "storage", "storage", absent=OPTIONAL, commands=(("list",), ("storage:check",))),
)


def run(*args: str | Path, cwd: Path | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os

    environment = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "FRAMEWORK_PATH", "VIRTUAL_ENV"}}
    environment.update(env or {})
    return subprocess.run([str(a) for a in args], cwd=cwd, env=environment, capture_output=True, text=True, check=False)


def check(condition: bool, message: str, failures: list[str]) -> None:
    print(("  ok    " if condition else "  FAIL  ") + message)
    if not condition:
        failures.append(message)


def verify(scenario: Scenario, wheel: Path, base: Path) -> list[str]:
    failures: list[str] = []
    print(f"\n== {scenario.name}: pip install 'fastapi-modular-framework[{scenario.extras}]'")
    env_dir = base / f"venv-{scenario.name}"
    run(sys.executable, "-m", "venv", env_dir)
    py, pip = env_dir / "bin" / "python", env_dir / "bin" / "pip"
    requirement = f"{wheel}[{scenario.extras}]" if scenario.extras else str(wheel)
    result = run(pip, "install", "-q", requirement)
    check(result.returncode == 0, "wheel installs", failures)
    if result.returncode:
        print(result.stderr[-1500:])
        return failures

    outside = base / f"outside-{scenario.name}"
    outside.mkdir()
    probe = run(py, "-c", "import fastapi_modular_framework as f; print(f.__file__)", cwd=outside)
    location = probe.stdout.strip()
    check(str(env_dir) in location and str(ROOT) not in location, f"imported from the virtual environment ({location})", failures)
    check(run(py, "-c", "import app", cwd=outside).returncode != 0, "no top-level 'app' package exists", failures)
    for name in scenario.present:
        check(run(py, "-c", f"import {name}", cwd=outside).returncode == 0, f"{name} is installed", failures)
    for name in scenario.absent:
        check(run(py, "-c", f"import {name}", cwd=outside).returncode != 0, f"{name} is NOT installed", failures)
    version = run(env_dir / "bin" / "fastapi-modular", "version", cwd=outside)
    check(version.returncode == 0 and "Framework CLI" in version.stdout, "fastapi-modular version works", failures)

    # generate a project outside the repository and install its requirements (the framework from the wheel directory)
    args = ["create:project", "Sample", "--no-interaction", "--yes"] + (["--modules", scenario.modules] if scenario.modules else [])
    created = run(env_dir / "bin" / "fastapi-modular", *args, cwd=outside)
    check(created.returncode == 0, "create:project works from the installed package", failures)
    project = outside / "sample"
    if not project.is_dir():
        print(created.stdout[-800:], created.stderr[-800:])
        return failures
    check(not (project / "fastapi_modular_framework").exists() and not (project / "config" / "framework.py").exists(),
          "no framework source and no framework.py in the project", failures)
    check("FRAMEWORK_PATH" not in (project / ".env.example").read_text(), "no FRAMEWORK_PATH in .env.example", failures)
    has_skeleton = (project / "migrations" / ".fastapi-modular-migrations").is_file()
    wants_skeleton = scenario.modules in ("scheduler", "auth")  # database-enabled projects
    check(has_skeleton == wants_skeleton, "project migration skeleton exists exactly for database projects (core-only: no migrations/)", failures)
    check(wants_skeleton or not (project / "migrations").exists(), "a core-only project has no migrations/ directory", failures)
    installed = run(pip, "install", "-q", "-r", project / "requirements.txt", "--find-links", wheel.parent)
    check(installed.returncode == 0, "project requirements install (framework found next to the wheel)", failures)
    (project / ".env").write_text((project / ".env.example").read_text() + f"\nDATABASE_URL=sqlite:///{project / 'sample.db'}\n")
    env = {"SCHEDULER_LOCK_DRIVER": "memory", **scenario.env}
    tests = run(py, "-m", "pytest", "-q", "-p", "no:cacheprovider", cwd=project, env=env)
    check(tests.returncode == 0, "the generated project's own tests pass (" + (tests.stdout.strip().splitlines() or ["?"])[-1] + ")", failures)
    if tests.returncode:
        print(tests.stdout[-1500:], tests.stderr[-800:])
    if scenario.modules in ("scheduler", "auth"):  # sqlite stand-in for the database: create the tables with the bundled migrations
        migrated = run(py, "manage.py", "migrate", cwd=project, env=env)
        check(migrated.returncode == 0, "bundled migrations apply (migrate)", failures)
        if migrated.returncode:
            print(migrated.stdout[-800:], migrated.stderr[-800:])
    for command in scenario.commands:
        outcome = run(py, "manage.py", *command, cwd=project, env=env)
        check(outcome.returncode == 0, f"manage.py {' '.join(command)}", failures)
        if outcome.returncode:
            print((outcome.stdout + outcome.stderr)[-1000:])
    verify_project_cli(scenario, py, project, env, failures)
    if scenario.project_migrations:
        verify_project_migrations(env_dir, py, outside, failures)
    return failures


def tree_hash(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(str(path.relative_to(directory)).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def verify_project_migrations(env_dir: Path, py: Path, outside: Path, failures: list[str]) -> None:
    """Phase 3.3 end to end with the INSTALLED wheel on fresh SQLite databases: skeleton, framework, model, revision, upgrade."""
    import sqlite3

    print("\n-- project migrations (installed wheel, fresh SQLite)")
    site = Path(run(py, "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])").stdout.strip())
    before = tree_hash(site)
    cli = env_dir / "bin" / "fastapi-modular"
    created = run(cli, "create:project", "Blog", "--no-interaction", "--yes", "--modules", "auth", cwd=outside)
    project = outside / "blog"
    check(created.returncode == 0 and (project / "migrations" / ".fastapi-modular-migrations").is_file(), "create:project (database,auth) writes the skeleton", failures)
    check("[tool.fastapi-modular.migrations]" in (project / "pyproject.toml").read_text(), "pyproject.toml carries the migrations table", failures)
    database = project / "fresh.db"
    env = {"DATABASE_URL": f"sqlite:///{database}", "SCHEDULER_LOCK_DRIVER": "memory"}
    for label, args in (
        ("migrate --scope framework", ("migrate", "--scope", "framework")),
        ("make:model Post", ("make:model", "Post")),
        ("make:migration create_posts", ("make:migration", "create_posts")),
        ("migrate", ("migrate",)),
        ("migrate:status", ("migrate:status",)),
        ("migrate:history", ("migrate:history",)),
    ):
        outcome = run(py, "manage.py", *args, cwd=project, env=env)
        check(outcome.returncode == 0, f"manage.py {label}", failures)
        if outcome.returncode:
            print((outcome.stdout + outcome.stderr)[-1000:])
            break
    tables = set()
    if database.is_file():
        with sqlite3.connect(database) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    check({"posts", "users", "alembic_version"} <= tables and any(t.startswith("alembic_version_") for t in tables),
          "framework and project tables exist with independent version tables", failures)
    check(len(list((project / "migrations" / "versions").glob("*.py"))) == 1, "exactly one project revision was generated", failures)
    check(not (site / "fastapi_modular_framework" / "migrations" / "versions" / "0008_create_posts.py").exists(), "no revision was written into site-packages", failures)

    # Phase 3.5: migrate:check through the installed CLI (read-only; SQLite only, PostgreSQL is not exercised)
    import json as _json

    bytes_before = database.read_bytes()
    static = run(py, "manage.py", "migrate:check", "--offline", "--json", cwd=project, env=env)
    check(static.returncode == 0 and _json.loads(static.stdout or "{}").get("ok") is True, "migrate:check --offline --json passes on a clean project", failures)
    full = run(py, "manage.py", "migrate:check", "--models", cwd=project, env=env)
    check(full.returncode == 0, "migrate:check --models passes at head (no pending autogenerate operations)", failures)
    check(database.read_bytes() == bytes_before, "migrate:check left the database byte-identical", failures)
    bad = project / "migrations" / "versions" / "9999_bad.py"
    bad.write_text('revision = "bad"\ndown_revision = None\nbranch_labels = None\ndepends_on = None\n\n'
                   'from alembic import op\nimport sqlalchemy as sa\n\n\ndef upgrade():\n    op.add_column("users", sa.Column("x", sa.Integer()))\n\n\ndef downgrade():\n    pass\n')
    broken = run(py, "manage.py", "migrate:check", "--offline", cwd=project, env=env)
    check(broken.returncode == 1 and "MC-X-4" in broken.stdout, "migrate:check exits 1 for a revision that alters a framework table", failures)
    bad.unlink()
    check(run(py, "manage.py", "migrate:check", "--offline", cwd=project, env=env).returncode == 0, "migrate:check passes again after removing it", failures)
    check("Migration Status" in run(py, "manage.py", "health", cwd=project, env=env).stdout, "health runs with both scopes", failures)

    # Phase 3.4: rollback / reset / production protection through the installed CLI (SQLite only; PostgreSQL is not exercised)
    rolled = run(py, "manage.py", "rollback", "--yes", cwd=project, env=env)
    check(rolled.returncode == 0 and "Scope: project" in rolled.stdout, "rollback --yes defaults to the project scope", failures)
    check(run(py, "manage.py", "migrate", cwd=project, env=env).returncode == 0, "migrate re-applies the project revision", failures)
    scope_all = run(py, "manage.py", "rollback", "--scope", "all", "--yes", cwd=project, env=env)
    check(scope_all.returncode == 2, "rollback --scope all is a usage error (exit 2)", failures)
    framework_back = run(py, "manage.py", "rollback", "--scope", "framework", "--steps", "5", "--yes", cwd=project, env=env)
    check(framework_back.returncode == 1 and "Irreversible" in framework_back.stdout + framework_back.stderr,
          "a framework rollback across the irreversible revision is refused before any change", failures)
    before_production = database.read_bytes()
    production = run(py, "manage.py", "rollback", "--scope", "framework", "--yes", cwd=project,
                     env={**env, "ENVIRONMENT": "production", "DEBUG": "false", "JWT_SECRET_KEY": "9f8e7d6c5b4a3928172635445362718099aabbccddeeff"})
    check(production.returncode == 1 and "blocked" in production.stdout + production.stderr and database.read_bytes() == before_production,
          "framework rollback is blocked in production and changes nothing", failures)
    reset = run(py, "manage.py", "migrate:reset", "--scope", "project", "--yes", cwd=project, env=env)
    check(reset.returncode == 0 and "Project current revision: base" in reset.stdout, "migrate:reset --scope project --yes resets the project only", failures)
    check(run(py, "manage.py", "migrate:status", "--json", cwd=project, env=env).returncode == 0, "migrate:status --json works", failures)

    legacy = run(cli, "create:project", "Legacy", "--no-interaction", "--yes", "--modules", "auth", cwd=outside)
    old = outside / "legacy"
    if legacy.returncode == 0:
        shutil.rmtree(old / "migrations")
        text = (old / "pyproject.toml").read_text()
        (old / "pyproject.toml").write_text(text[: text.index("# Project migrations")])
        first = run(py, "manage.py", "make:migration", "first_change", "--empty", cwd=old, env=env)
        check(first.returncode == 0 and (old / "migrations" / ".fastapi-modular-migrations").is_file(),
              "a pre-3.3 project initialises on its first make:migration", failures)
        if first.returncode:
            print((first.stdout + first.stderr)[-800:])
    else:
        check(False, "second project for the pre-3.3 scenario was created", failures)
    check(tree_hash(site) == before, "the site-packages tree is unchanged after all commands", failures)


def verify_project_cli(scenario: Scenario, py: Path, project: Path, env: dict[str, str], failures: list[str]) -> None:
    """The generated project's own ``health`` command and ``make:*`` generators, run with the installed framework."""
    database = scenario.modules in ("scheduler", "auth")
    health = run(py, "manage.py", "health", cwd=project, env=env)
    out = health.stdout
    check(health.returncode == 0 and "Overall Status: HEALTHY" in out, "manage.py health is HEALTHY (no app/ directory needed)", failures)
    check("[OK] Dependencies" in out and "[OK] Project Structure" in out, "health: dependencies and project structure checks pass", failures)
    check(("[OK] Database Connection" in out) if database else ("[SKIP] Database Connection" in out),
          "health: database is checked only when the database module is active", failures)
    check("Project root not found" not in out + health.stderr, "health: project root found from the package layout", failures)
    if health.returncode:
        print((out + health.stderr)[-1200:])

    package = "sample"
    generated = {
        "make:model": (("Product",), f"{package}/models/product.py"),
        "make:controller": (("Product",), f"{package}/controllers/product_controller.py"),
        "make:service": (("Product",), f"{package}/services/product_service.py"),
        "make:repository": (("Product",), f"{package}/repositories/product_repository.py"),
    }
    if database:
        generated["make:crud"] = (("Order",), f"{package}/api/routes/orders.py")
    for command, (args, relative) in generated.items():
        made = run(py, "manage.py", command, *args, cwd=project, env=env)
        target = project / relative
        check(made.returncode == 0 and target.is_file(), f"manage.py {command} writes {relative}", failures)
        if made.returncode:
            print((made.stdout + made.stderr)[-800:])
        elif target.is_file():
            source = target.read_text()
            check("from app." not in source and "import app" not in source, f"{relative} does not import 'app'", failures)
            check(run(py, "-m", "py_compile", target, cwd=project).returncode == 0, f"{relative} compiles", failures)
    check(not (project / "app").exists(), "no app/ directory was generated", failures)
    if database:
        imported = run(py, "-c", f"import {package}.models.order, {package}.api.routes.orders", cwd=project, env=env)
        check(imported.returncode == 0, "the generated CRUD module imports against the installed framework", failures)
        if imported.returncode:
            print(imported.stderr[-800:])


def main() -> int:
    wheels = sorted(DIST.glob("fastapi_modular_framework-*.whl"))
    if not wheels:
        print("No wheel in dist/: run `python -m build` first.")
        return 2
    wanted = set(sys.argv[1:]) or {s.name for s in SCENARIOS}
    base = Path(tempfile.mkdtemp(prefix="framework-packaging-"))
    failures: dict[str, list[str]] = {}
    try:
        for scenario in SCENARIOS:
            if scenario.name in wanted:
                failures[scenario.name] = verify(scenario, wheels[-1].resolve(), base)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    print("\nSummary:")
    for name, items in failures.items():
        print(f"  {name:14} {'PASS' if not items else 'FAIL (' + str(len(items)) + ')'}")
    return 1 if any(failures.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
