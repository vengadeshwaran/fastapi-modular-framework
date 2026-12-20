"""Integration-gate wiring (STEP 9 Phase 3.6).

* Default ``pytest tests`` stays Docker-free: items marked ``postgres``/``pgbouncer``/``docker_infra`` are **deselected** and a notice says
  how many were not run - never silently skipped.
* With ``--run-integration`` (what ``tools/run_integration_tests.py`` passes) the gate is mandatory: Docker problems end the session with
  exit status 3, and a skipped gate test is turned into a failure.
"""

from __future__ import annotations

import pytest

GATE_MARKERS = ("postgres", "pgbouncer", "docker_infra")
_state = {"deselected": 0}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("integration")
    group.addoption("--run-integration", action="store_true", default=False, help="Run the Docker PostgreSQL/PgBouncer gate (mandatory: no skips).")
    group.addoption("--fmf-pg-image", default=None, help="PostgreSQL image for the gate (default: images.lock).")
    group.addoption("--fmf-pgb-version", default=None, help="PgBouncer image version for the gate (default: images.lock primary).")
    group.addoption("--fmf-report-dir", default=None, help="Directory for the stack info JSON written by the gate.")
    group.addoption("--fmf-repeat", type=int, default=1, help="Run each selected gate test this many times (pass ratio is reported).")


def _is_gate(item: pytest.Item) -> bool:
    return any(item.get_closest_marker(m) for m in GATE_MARKERS)


def pytest_sessionstart(session: pytest.Session) -> None:
    config = session.config
    if not config.getoption("--run-integration"):
        return
    from tests.integration.docker_env import DockerCLI, lock_problems, preflight, read_images_lock

    problems = preflight(DockerCLI())
    if not problems:
        problems = lock_problems(read_images_lock())
    if problems:
        pytest.exit("Integration gate cannot run:\n  - " + "\n  - ".join(problems), returncode=3)


@pytest.fixture(autouse=True)
def _fmf_rep() -> int:
    """Repetition index (overridden by parametrization when --fmf-repeat > 1, so every repeat gets fresh fixtures)."""
    return 0


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    count = metafunc.config.getoption("--fmf-repeat", default=1)
    gate = any(metafunc.definition.get_closest_marker(m) for m in ("postgres", "pgbouncer"))
    if count > 1 and gate and metafunc.config.getoption("--run-integration"):
        metafunc.parametrize("_fmf_rep", range(count), ids=[f"rep{i + 1}" for i in range(count)])


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    gate = [i for i in items if _is_gate(i)]
    if config.getoption("--run-integration"):
        return
    if gate:
        _state["deselected"] = len(gate)
        config.hook.pytest_deselected(items=gate)
        items[:] = [i for i in items if not _is_gate(i)]


def pytest_terminal_summary(terminalreporter: "pytest.TerminalReporter", exitstatus: int, config: pytest.Config) -> None:
    if _state["deselected"]:
        terminalreporter.write_line(
            f"NOTICE: {_state['deselected']} PostgreSQL/PgBouncer integration tests were NOT run (they need Docker). "
            "Run the gate with: python tools/run_integration_tests.py", yellow=True)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):  # type: ignore[no-untyped-def]
    outcome = yield
    report = outcome.get_result()
    if item.config.getoption("--run-integration") and _is_gate(item) and report.skipped:
        report.outcome = "failed"
        report.longrepr = "A skipped test is a failure in the integration gate (no silent skips)."
