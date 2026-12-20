"""STEP 9 Phase 3.2 - shared migration runtime: lock key, transaction lock statements, timeouts, version tables.

SQLite and stub connections only: no PostgreSQL, PgBouncer or Docker is used or claimed here.
"""

import hashlib
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.migrations import runtime

FORBIDDEN = ("pg_advisory_lock(", "pg_try_advisory", "pg_advisory_unlock", "pg_advisory_lock_shared")


class Result:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar(self) -> object:
        return self.value


class FakeConnection:
    """Records driver-level SQL; stands in for a PostgreSQL connection (statements are asserted, not executed)."""

    def __init__(self, dialect: str = "postgresql", database: str = "appdb", fail_on: str | None = None, sqlstate: str = "55P03") -> None:
        self.dialect = SimpleNamespace(name=dialect)
        self.database = database
        self.statements: list[str] = []
        self.fail_on = fail_on
        self.sqlstate = sqlstate

    def exec_driver_sql(self, sql: str, *args: object) -> Result:
        self.statements.append(sql)
        if self.fail_on and self.fail_on in sql:
            raise OperationalError(sql, {}, SimpleNamespace(sqlstate=self.sqlstate))
        return Result(self.database if "current_database" in sql else None)


def expected_key(database: str) -> int:
    digest = hashlib.sha256(b"fastapi-modular-framework:migrations:v1:" + database.encode()).digest()[:8]
    return int.from_bytes(digest, "big", signed=True)


# ---- U11: database-scoped, stable key (OD-8) ----------------------------------------------------------------------


def test_lock_key_follows_the_documented_derivation() -> None:
    assert runtime.advisory_lock_key("appdb") == expected_key("appdb")
    assert runtime.LOCK_NAMESPACE == "fastapi-modular-framework:migrations:v1:"


def test_lock_key_is_stable_and_database_scoped() -> None:
    assert runtime.advisory_lock_key("appdb") == runtime.advisory_lock_key("appdb")
    assert runtime.advisory_lock_key("appdb") != runtime.advisory_lock_key("otherdb")
    assert runtime.advisory_lock_key("appdb") != runtime.advisory_lock_key("AppDb")  # exact server-reported name


@pytest.mark.parametrize("name", ["a", "appdb", "ünïcode", "x" * 63, "weird name; drop table"])
def test_lock_key_fits_a_signed_64_bit_integer(name: str) -> None:
    assert -(2**63) <= runtime.advisory_lock_key(name) < 2**63


def test_lock_key_rejects_an_empty_identity() -> None:
    with pytest.raises(ValueError):
        runtime.advisory_lock_key("")


def test_collision_consideration_is_documented() -> None:
    doc = (runtime.__doc__ or "") + (runtime.advisory_lock_key.__doc__ or "")
    assert "64-bit" in doc and "collision" in doc.lower() and "current_database" in doc


# ---- transaction-scoped locking statements (AD-7) -----------------------------------------------------------------


def test_lock_statements_order_and_content() -> None:
    connection = FakeConnection(database="appdb")
    key = runtime.acquire_migration_lock(connection, lock_timeout=60, ddl_timeout=10)
    assert key == expected_key("appdb")
    assert connection.statements == [
        "SET LOCAL lock_timeout = '60000ms'",
        "SELECT current_database()",
        f"SELECT pg_advisory_xact_lock(CAST({expected_key('appdb')} AS bigint))",
        "SET LOCAL lock_timeout = '10000ms'",
    ]


def test_session_level_locks_are_never_used() -> None:
    connection = FakeConnection()
    runtime.acquire_migration_lock(connection, lock_timeout=5, ddl_timeout=5)
    joined = " ".join(connection.statements).lower()
    assert not any(token in joined for token in FORBIDDEN)
    assert all("xact" in s or s.startswith("SET LOCAL") or s == "SELECT current_database()" for s in connection.statements)


def test_both_scopes_and_all_instances_use_the_same_key() -> None:
    first, second = FakeConnection(database="appdb"), FakeConnection(database="appdb")
    other = FakeConnection(database="otherdb")
    assert runtime.acquire_migration_lock(first, lock_timeout=1, ddl_timeout=1) == runtime.acquire_migration_lock(second, lock_timeout=9, ddl_timeout=9)
    assert runtime.acquire_migration_lock(other, lock_timeout=1, ddl_timeout=1) != expected_key("appdb")


@pytest.mark.parametrize("dialect", ["sqlite", "mysql", "mssql"])
def test_no_lock_statement_on_other_dialects(dialect: str) -> None:
    connection = FakeConnection(dialect=dialect)
    assert runtime.acquire_migration_lock(connection, lock_timeout=60, ddl_timeout=10) is None
    assert connection.statements == []


@pytest.mark.parametrize("value", [0, -1, 3601, 1.5, "10", True])
def test_timeouts_are_validated(value: object) -> None:
    with pytest.raises(ValueError):
        runtime.acquire_migration_lock(FakeConnection(), lock_timeout=value, ddl_timeout=10)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        runtime.acquire_migration_lock(FakeConnection(), lock_timeout=10, ddl_timeout=value)  # type: ignore[arg-type]


def test_lock_timeout_is_reported_without_driver_details() -> None:
    connection = FakeConnection(fail_on="pg_advisory_xact_lock")
    with pytest.raises(runtime.MigrationLockTimeoutError) as caught:
        runtime.acquire_migration_lock(connection, lock_timeout=7, ddl_timeout=3)
    text = str(caught.value)
    assert "MIGRATION_LOCK_TIMEOUT" in text and "7" in text and "nothing was changed" in text.lower()
    assert "55P03" not in text and "appdb" not in text and "SELECT" not in text


def test_other_database_errors_are_not_reported_as_lock_timeouts() -> None:
    connection = FakeConnection(fail_on="current_database", sqlstate="42501")
    with pytest.raises(OperationalError):
        runtime.acquire_migration_lock(connection, lock_timeout=7, ddl_timeout=3)


# ---- settings -----------------------------------------------------------------------------------------------------


def test_timeout_settings_have_the_documented_defaults() -> None:
    settings = Settings(_env_file=None, FRAMEWORK_MODULES=["core"])  # type: ignore[arg-type]
    assert settings.MIGRATION_LOCK_TIMEOUT == 60 and settings.MIGRATION_DDL_LOCK_TIMEOUT == 10


@pytest.mark.parametrize("name", ["MIGRATION_LOCK_TIMEOUT", "MIGRATION_DDL_LOCK_TIMEOUT"])
@pytest.mark.parametrize("value", [0, -5, 3601])
def test_timeout_settings_are_bounded(name: str, value: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, FRAMEWORK_MODULES=["core"], **{name: value})  # type: ignore[arg-type]


# ---- U5 / U16: version-table names (OD-5) -------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["alembic_version_blog_api", "alembic_version_x", "_private", "alembic_version_" + "a" * 47])
def test_valid_version_table_names(name: str) -> None:
    assert runtime.validate_version_table_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", "alembic_version", "Alembic_Version_X", "alembic version", "1abc", "a-b", "x" * 64, "alembic_version_é", "users", "roles", "notifications", "drop;table"],
)
def test_invalid_version_table_names(name: str) -> None:
    with pytest.raises(runtime.VersionTableError):
        runtime.validate_version_table_name(name)


def test_postgresql_identifier_limit_is_63_bytes() -> None:
    assert runtime.MAX_IDENTIFIER_LENGTH == 63
    assert runtime.validate_version_table_name("a" * 63)
    with pytest.raises(runtime.VersionTableError, match="63"):
        runtime.validate_version_table_name("a" * 64)


@pytest.mark.parametrize(("package", "expected"), [("blog_api", "alembic_version_blog_api"), ("BlogAPI", "alembic_version_blogapi"), ("blog-api", "alembic_version_blog_api")])
def test_generated_names(package: str, expected: str) -> None:
    assert runtime.generate_version_table_name(package) == expected


def test_generated_long_names_get_a_stable_hash_suffix() -> None:
    package = "p" * 80
    name = runtime.generate_version_table_name(package)
    assert len(name) <= 63 and name == runtime.generate_version_table_name(package)
    assert name.endswith("_" + hashlib.sha256(package.encode()).hexdigest()[:8])
    assert runtime.validate_version_table_name(name) == name
    assert runtime.generate_version_table_name("p" * 81) != name  # different package, different suffix


def test_generation_rejects_unusable_package_names() -> None:
    for bad in ["", "1abc", "naïve", "a b", "../x"]:
        with pytest.raises(runtime.VersionTableError):
            runtime.generate_version_table_name(bad)


def test_the_generator_is_a_pure_function_of_the_package_name() -> None:
    """The stored value is authoritative: nothing at runtime regenerates it (see the scope tests)."""
    assert runtime.generate_version_table_name("blogapp") == runtime.generate_version_table_name("blogapp")


# ---- V2: one transaction per scope upgrade ------------------------------------------------------------------------


def test_configure_options_make_one_transaction_per_scope_explicit() -> None:
    options = runtime.configure_options(version_table="alembic_version", target_metadata=object(), include_object=None)
    assert options["transaction_per_migration"] is False
    assert options["version_table"] == "alembic_version"


def test_bundled_env_delegates_to_the_shared_runtime() -> None:
    from pathlib import Path

    import fastapi_modular_framework

    env = (Path(fastapi_modular_framework.__file__).parent / "migrations" / "env.py").read_text()
    assert "run_from_context" in env and "fastapi_modular_framework.migrations.runtime" in env
