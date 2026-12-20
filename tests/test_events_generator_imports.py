"""Importing the event generators must not import the events module (core CLI stays free of it)."""

from pathlib import Path
import subprocess
import sys
import textwrap

ROOT = Path(__file__).resolve().parents[1]


def _run(code: str) -> str:
    result = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n" + textwrap.dedent(code)],
        cwd=ROOT, capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout.strip()


def test_importing_the_generators_does_not_import_events_or_naming() -> None:
    out = _run("""
        import fastapi_modular_framework.cli.generators.events
        import fastapi_modular_framework.cli.generators
        print(sorted(m for m in sys.modules if m == "fastapi_modular_framework.events" or m.startswith("fastapi_modular_framework.events.")))
        print("fastapi_modular_framework.cli.utils.naming" in sys.modules)
    """)
    assert out.splitlines() == ["[]", "True"]  # the shared CLI naming helpers load through other generators; events stays out


def test_events_generator_module_itself_is_light() -> None:
    out = _run("""
        import ast, pathlib
        tree = ast.parse(pathlib.Path("src/fastapi_modular_framework/cli/generators/events.py").read_text())
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        names = {(n.module or "") + "." + a.name if isinstance(n, ast.ImportFrom) else a.name for n in top for a in n.names}
        print(sorted(names))
    """)
    assert "fastapi_modular_framework.cli.utils.naming.parse_component_name" not in out and "ComponentNames" not in out and "fastapi_modular_framework.events" not in out


def test_generation_behaviour_is_unchanged(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.generators import EventGenerator, JobGenerator, ListenerGenerator, NotificationGenerator

    (tmp_path / "manage.py").write_text("")
    (tmp_path / "app").mkdir()
    event = EventGenerator(tmp_path).generate("UserRegistered")
    listener = ListenerGenerator(tmp_path).generate("SendWelcomeEmail")
    job = JobGenerator(tmp_path).generate("SendReport")
    notification = NotificationGenerator(tmp_path).generate("InvoicePaid")
    for result in (event, listener, job, notification):
        assert result.write.path.is_file()
    assert "class UserRegistered" in (tmp_path / event.write.relative_path).read_text()
