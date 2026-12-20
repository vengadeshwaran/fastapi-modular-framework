"""Phase 3.4 PostgreSQL / PgBouncer scenario specifications -> the Phase 3.6 tests that execute them.

In Phase 3.4 these were skipped placeholders. Phase 3.6 executes every scenario against disposable PostgreSQL / PgBouncer containers (see
``docs/integration-testing.md``). This Docker-free test only proves that each specified scenario is mapped to a test that exists; it never
connects to a database and never reports a scenario as passed.
"""

from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
MAPPING = {
    "PG-LK1": ("postgres/test_pg_concurrency_rollback.py", "test_cc1_cc2_concurrent_runners_apply_everything_exactly_once"),
    "PG-LK2": ("postgres/test_pg_locking.py", "test_lk4_lock_wait_timeout"),
    "PG-LK3": ("postgres/test_pg_locking.py", "test_lk5_ddl_lock_timeout_rolls_back_the_whole_scope"),
    "PG-LK4": ("postgres/test_pg_concurrency_rollback.py", "test_cc5_rollback_waits_behind_a_running_migrate_and_checks_the_head"),
    "PG-LK5": ("postgres/test_pg_locking.py", "test_lk10_sigkill_of_the_migrating_process"),
    "PG-LK6": ("postgres/test_pg_locking.py", "test_lk8_other_database_is_not_blocked"),
    "PG-RB1": ("postgres/test_pg_concurrency_rollback.py", "test_rb1_failing_downgrade_rolls_back_and_recovers"),
    "PG-RB2": ("postgres/test_pg_concurrency_rollback.py", "test_rb7_postgres_itself_refuses_dropping_a_table_with_a_dependent_foreign_key"),
    "PG-X1": ("postgres/test_pg_execution.py", "test_mx8_mx9_mx10_partial_failure_atomicity_and_recovery"),
    "PB-LK1": ("pgbouncer/test_pgb_migrations.py", "test_pb3_concurrent_runners_through_the_pooler"),
    "PB-LK2": ("pgbouncer/test_pgb_migrations.py", "test_pb4_negative_control_session_lock_leaks_through_transaction_pooling"),
}


@pytest.mark.parametrize("scenario", sorted(MAPPING))
def test_every_phase_34_scenario_is_mapped_to_an_existing_phase_36_test(scenario: str) -> None:
    relative, name = MAPPING[scenario]
    assert f"def {name}(" in (HERE.parent / relative).read_text(), f"{scenario} -> {relative}::{name} does not exist"
