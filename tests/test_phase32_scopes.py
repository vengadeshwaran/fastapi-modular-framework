"""STEP 9 Phase 3.2 - migration scopes: project-scope detection, validation and independent version tables (SQLite)."""

import os
from pathlib import Path

import pytest

from fastapi_modular_framework.cli.services import migration_scopes as scopes
from fastapi_modular_framework.cli.services.migrations import MigrationService
from fastapi_modular_framework.cli.utils.errors import MigrationError
from fastapi_modular_framework.core import config as app_config

from tests.phase32_helpers import SHIM_ENV, SHIM_HEADER, revision_source, use_database, write_project


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch):
    import logging

    saved = {n: (lg.disabled, lg.level) for n, lg in logging.root.manager.loggerDict.items() if isinstance(lg, logging.Logger)}
    yield
    app_config.get_settings.cache_clear()
    for n, (disabled, level) in saved.items():
        lg = logging.getLogger(n)
        lg.disabled, lg.level = disabled, level


# ---- scope abstraction --------------------------------------------------------------------------------------------


def test_framework_scope_is_the_bundled_chain_in_alembic_version() -> None:
    scope = scopes.framework_scope()
    assert scope.name == "framework" and scope.version_table == "alembic_version"
    assert scope.is_framework and not scope.is_project


def test_scope_names_are_explicit() -> None:
    with pytest.raises(MigrationError, match="scope"):
        scopes.parse_scope_name("both")
    assert scopes.parse_scope_name("framework") == "framework"
    assert scopes.parse_scope_name("project") == "project"


# ---- U17: detection matrix ----------------------------------------------------------------------------------------


def test_no_configuration_means_no_project_scope(tmp_path: Path) -> None:
    (tmp_path / "manage.py").write_text("")
    assert scopes.load_project_scope(tmp_path) is None


def test_no_pyproject_at_all_means_no_project_scope(tmp_path: Path) -> None:
    assert scopes.load_project_scope(tmp_path) is None


def test_configuration_with_a_valid_marker_activates_the_project_scope(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    scope = scopes.load_project_scope(root)
    assert scope is not None and scope.name == "project"
    assert scope.version_table == "alembic_version_blogapp"  # the STORED value
    assert scope.package == "blogapp" and scope.models_module == "blogapp.models"
    assert scope.script_location == (root / "migrations").resolve()


def test_the_stored_version_table_is_authoritative_and_never_regenerated(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", version_table="alembic_version_custom_name")
    assert scopes.load_project_scope(root).version_table == "alembic_version_custom_name"


def test_enabled_but_directory_missing_is_an_error(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    import shutil

    shutil.rmtree(root / "migrations")
    with pytest.raises(scopes.ScopeConfigurationError, match="migrations"):
        scopes.load_project_scope(root)


def test_enabled_but_marker_missing_is_an_error_and_never_falls_back(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", marker=None)
    with pytest.raises(scopes.ScopeConfigurationError, match="marker"):
        scopes.load_project_scope(root)
    with pytest.raises(scopes.ScopeConfigurationError):
        MigrationService.for_project(root)  # never silently the framework migrations


def test_marker_without_configuration_does_not_activate(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", configuration=False)
    assert (root / "migrations" / scopes.MARKER_FILENAME).is_file()
    assert scopes.load_project_scope(root) is None


def test_disabled_configuration_is_inactive(tmp_path: Path) -> None:
    assert scopes.load_project_scope(write_project(tmp_path / "p", enabled=False)) is None


def test_an_arbitrary_migrations_directory_is_never_activated(tmp_path: Path) -> None:
    root = tmp_path / "p"
    (root / "migrations" / "versions").mkdir(parents=True)
    (root / "migrations" / "env.py").write_text("print('hello')\n")
    (root / "manage.py").write_text("")
    (root / "pyproject.toml").write_text('[tool.fastapi-modular]\npackage = "blogapp"\n')
    assert scopes.load_project_scope(root) is None


@pytest.mark.parametrize(
    "marker",
    ["not json", "[]", '{"schema": 2, "package": "blogapp"}', '{"schema": 1}', '{"schema": 1, "package": "other"}', '{"schema": true, "package": "blogapp"}', '{"schema": 1, "package": "blogapp", "x": 1}'],
)
def test_invalid_markers_are_rejected(tmp_path: Path, marker: str) -> None:
    root = write_project(tmp_path / "p", marker=marker)
    with pytest.raises(scopes.ScopeConfigurationError):
        scopes.load_project_scope(root)


def test_a_foreign_env_py_is_refused(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", env_source="import os\nos.system('echo owned')\n")
    with pytest.raises(scopes.ScopeConfigurationError, match="env.py"):
        scopes.load_project_scope(root)


def test_missing_env_py_is_refused(tmp_path: Path) -> None:
    with pytest.raises(scopes.ScopeConfigurationError, match="env.py"):
        scopes.load_project_scope(write_project(tmp_path / "p", env_source=None))


def test_missing_versions_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(scopes.ScopeConfigurationError, match="versions"):
        scopes.load_project_scope(write_project(tmp_path / "p", versions=False))


def test_header_must_be_the_first_line(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", env_source="import os\n" + SHIM_ENV)
    with pytest.raises(scopes.ScopeConfigurationError, match="env.py"):
        scopes.load_project_scope(root)


@pytest.mark.parametrize("directory", ["../outside", "/etc", "a/../../outside"])
def test_directories_outside_the_project_root_are_rejected(tmp_path: Path, directory: str) -> None:
    root = write_project(tmp_path / "p", directory=directory)
    with pytest.raises(scopes.ScopeConfigurationError, match="inside the project"):
        scopes.load_project_scope(root)


def test_symlinked_directory_escaping_the_root_is_rejected(tmp_path: Path) -> None:
    outside = write_project(tmp_path / "other", directory="migrations")
    root = write_project(tmp_path / "p", directory="mig_real")
    import shutil

    shutil.rmtree(root / "mig_real")
    os.symlink(outside / "migrations", root / "mig_real")
    with pytest.raises(scopes.ScopeConfigurationError, match="inside the project"):
        scopes.load_project_scope(root)


def test_models_module_must_be_the_package_or_inside_it(tmp_path: Path) -> None:
    assert scopes.load_project_scope(write_project(tmp_path / "a", models_module="blogapp")).models_module == "blogapp"
    for bad in ["otherpkg.models", "blogappx.models", "blogapp..models", "blogapp.models;x", "os"]:
        with pytest.raises(scopes.ScopeConfigurationError, match="models_module"):
            scopes.load_project_scope(write_project(tmp_path / bad.replace(".", "_").replace(";", "_"), models_module=bad))


@pytest.mark.parametrize("table", ["alembic_version", "users", "notifications", "scheduler_runs", "Bad-Name", "x" * 64, ""])
def test_invalid_or_reserved_version_tables_are_rejected(tmp_path: Path, table: str) -> None:
    root = write_project(tmp_path / "p", version_table=table)
    with pytest.raises(scopes.ScopeConfigurationError, match="version_table"):
        scopes.load_project_scope(root)


def test_missing_version_table_is_an_error_not_a_runtime_generation(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    text = (root / "pyproject.toml").read_text().replace('version_table = "alembic_version_blogapp"\n', "")
    (root / "pyproject.toml").write_text(text)
    with pytest.raises(scopes.ScopeConfigurationError, match="version_table"):
        scopes.load_project_scope(root)


def test_unknown_keys_are_rejected(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    (root / "pyproject.toml").write_text((root / "pyproject.toml").read_text() + 'surprise = 1\n')
    with pytest.raises(scopes.ScopeConfigurationError, match="surprise"):
        scopes.load_project_scope(root)


def test_package_mismatch_between_configuration_and_marker(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p", marker={"schema": 1, "package": "someoneelse"})
    with pytest.raises(scopes.ScopeConfigurationError, match="package"):
        scopes.load_project_scope(root)


def test_unreadable_pyproject_with_a_default_marker_is_an_error(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    (root / "pyproject.toml").write_text("this is [not toml")
    with pytest.raises(scopes.ScopeConfigurationError, match="pyproject"):
        scopes.load_project_scope(root)


def test_unreadable_pyproject_without_a_marker_means_no_project_scope(tmp_path: Path) -> None:
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text("this is [not toml")
    assert scopes.load_project_scope(root) is None


def test_error_messages_use_relative_paths_and_no_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://user:hunter2pass@db.internal/app")
    root = write_project(tmp_path / "p", marker=None)
    with pytest.raises(scopes.ScopeConfigurationError) as caught:
        scopes.load_project_scope(root)
    text = str(caught.value)
    assert str(tmp_path) not in text and "hunter2pass" not in text and "db.internal" not in text


# ---- alembic Config -----------------------------------------------------------------------------------------------


def test_scope_configs_are_independent(tmp_path: Path) -> None:
    root = write_project(tmp_path / "p")
    framework = scopes.framework_scope().alembic_config(root)
    project = scopes.load_project_scope(root).alembic_config(root)
    assert framework.attributes["fmf_scope"] == "framework" and project.attributes["fmf_scope"] == "project"
    assert framework.attributes["fmf_version_table"] == "alembic_version"
    assert project.attributes["fmf_version_table"] == "alembic_version_blogapp"
    assert project.attributes["fmf_cli"] is True and project.attributes["fmf_models_module"] == "blogapp.models"
    assert framework.get_main_option("script_location") != project.get_main_option("script_location")
    assert str(root) not in (framework.get_main_option("version_locations") or "")


# ---- end-to-end on SQLite: independent version tables and histories -----------------------------------------------


def _project_with_revision(tmp_path: Path) -> Path:
    root = write_project(tmp_path / "p")
    (root / "migrations" / "versions" / "0001_create_posts.py").write_text(
        revision_source(
            "p0001",
            None,
            'op.create_table("posts", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")))',
            'op.drop_table("posts")',
            "create posts",
        )
    )
    return root


def _tables(url: str) -> set[str]:
    import sqlalchemy as sa

    engine = sa.create_engine(url)
    try:
        return set(sa.inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _version_rows(url: str, table: str) -> list[str]:
    import sqlalchemy as sa

    engine = sa.create_engine(url)
    try:
        with engine.connect() as c:
            return [r[0] for r in c.execute(sa.text(f'SELECT version_num FROM "{table}"'))]
    finally:
        engine.dispose()


def test_scopes_keep_independent_version_tables_and_histories(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    use_database(monkeypatch, url)
    root = _project_with_revision(tmp_path)

    framework = MigrationService.for_scope(root, "framework")
    project = MigrationService.for_scope(root, "project")
    assert framework.scope.version_table == "alembic_version" and project.scope.version_table == "alembic_version_blogapp"

    # project first: needs users, so the framework chain is applied first; project upgrade must not touch alembic_version
    framework.upgrade("head")
    assert "alembic_version_blogapp" not in _tables(url)
    framework_head = _version_rows(url, "alembic_version")
    assert framework_head == ["0007_create_notifications_table"]

    project.upgrade("head")
    tables = _tables(url)
    assert {"posts", "alembic_version", "alembic_version_blogapp"} <= tables
    assert _version_rows(url, "alembic_version") == framework_head  # untouched by the project scope
    assert _version_rows(url, "alembic_version_blogapp") == ["p0001"]
    assert project.current_revisions() == ("p0001",) and framework.current_revisions() == tuple(framework_head)
    assert [r.revision for r in project.history()] == ["p0001"]
    assert all(not r.revision.startswith("p0") for r in framework.history())

    project.downgrade("base")  # must not alter the framework history
    assert "posts" not in _tables(url)
    assert _version_rows(url, "alembic_version") == framework_head
    assert _version_rows(url, "alembic_version_blogapp") == []


def test_project_scope_cannot_be_run_by_raw_alembic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command
    from alembic.config import Config

    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    root = _project_with_revision(tmp_path)
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    with pytest.raises(Exception, match="fastapi-modular"):
        command.upgrade(config, "head")


def test_framework_service_is_unchanged_without_project_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    use_database(monkeypatch, f"sqlite:///{tmp_path / 'db.sqlite'}")
    (tmp_path / "manage.py").write_text("")
    service = MigrationService.for_project(tmp_path)
    assert service.bundled and service.scope.name == "framework" and service.scope.version_table == "alembic_version"


def test_asking_for_the_project_scope_without_configuration_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "manage.py").write_text("")
    with pytest.raises(MigrationError, match="project"):
        MigrationService.for_scope(tmp_path, "project")
