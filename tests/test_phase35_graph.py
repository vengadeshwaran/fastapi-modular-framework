"""Phase 3.5 - the static (AST-only) revision graph. Never imports a revision module."""

from __future__ import annotations

from pathlib import Path

import pytest

from fastapi_modular_framework.cli.services import revision_graph as rg

from tests.phase35_helpers import FRAMEWORK_HEAD, isolate, rev  # noqa: F401


def write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text)
    return directory


def codes(graph: rg.Graph) -> set[str]:
    return {p.code for p in graph.problems}


def test_g1_linear_chain(tmp_path: Path) -> None:
    d = write(tmp_path / "v", {"a.py": rev("a", None), "b.py": rev("b", "a"), "c.py": rev("c", "b")})
    graph = rg.build_graph([d])
    assert graph.problems == [] and graph.heads == ("c",) and graph.order == ["a", "b", "c"]


def test_g2_duplicate_revision_id(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", None), "b.py": rev("a", None)})])
    assert "MC-CHN-2" in codes(graph)


def test_g3_missing_parent(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", "ghost")})])
    assert "MC-CHN-3" in codes(graph)
    assert "MC-CHN-3" not in codes(rg.build_graph([tmp_path / "v"], external_parents=frozenset({"ghost"})))


def test_g4_two_heads(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", None), "b.py": rev("b", "a"), "c.py": rev("c", "a")})])
    assert "MC-CHN-4" in codes(graph) and set(graph.heads) == {"b", "c"}


def test_g5_cycle_terminates(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", "b"), "b.py": rev("b", "a")})])
    assert "MC-CHN-4" in codes(graph)


def test_g6_syntax_error_does_not_hide_other_files(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", None), "bad.py": "def (:\n", "c.py": rev("c", "ghost")})])
    assert {"MC-CHN-1", "MC-CHN-3"} <= codes(graph)
    assert "a" in graph.nodes


def test_g7_missing_assignments(tmp_path: Path) -> None:
    assert "MC-CHN-1" in codes(rg.build_graph([write(tmp_path / "v", {"a.py": "x = 1\n"})]))


def test_g8_merge_tuple_annotated_and_none(tmp_path: Path) -> None:
    merge = 'revision: str = "m"\ndown_revision: tuple = ("b", "c")\nbranch_labels = None\ndepends_on = None\n'
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": rev("a", None), "b.py": rev("b", "a"), "c.py": rev("c", "a"), "m.py": merge})])
    assert graph.heads == ("m",) and "MC-CHN-5" in codes(graph) and "MC-CHN-4" not in codes(graph)


def test_g9_ignores_non_revision_files(tmp_path: Path) -> None:
    d = write(tmp_path / "v", {"a.py": rev("a", None), "__init__.py": "", "notes.txt": "x"})
    (d / "__pycache__").mkdir()
    (d / "__pycache__" / "z.py").write_text("garbage (")
    assert rg.build_graph([d]).problems == []


def test_g10_modules_are_never_imported(tmp_path: Path) -> None:
    marker = tmp_path / "marker"
    bomb = rev("a", None) + f'\nopen({str(marker)!r}, "w").write("x")\nraise RuntimeError("imported")\n'
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": bomb})])
    assert not marker.exists() and graph.heads == ("a",)


def test_g11_conformance_with_alembic_framework_chain(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services.migrations import MigrationService

    service = MigrationService.for_scope(tmp_path, "framework")
    graph = rg.build_graph(rg.framework_directories())
    assert graph.problems == []
    assert graph.heads == tuple(service.heads()) == (FRAMEWORK_HEAD,)
    parents = {r.revision: tuple(r.down_revision or ()) if isinstance(r.down_revision, tuple) else ((r.down_revision,) if r.down_revision else ()) for r in service.script.walk_revisions()}
    assert {k: v.down for k, v in graph.nodes.items()} == parents


def test_g11b_conformance_with_alembic_project_chain(tmp_path: Path) -> None:
    from fastapi_modular_framework.cli.services.migrations import MigrationService
    from tests.phase35_helpers import project_with, table_rev

    root = project_with(tmp_path, {"a.py": table_rev("p1", None, "a"), "b.py": table_rev("p2", "p1", "b")})
    service = MigrationService.for_scope(root, "project")
    graph = rg.build_graph([root / "migrations" / "versions"])
    assert graph.heads == tuple(service.heads()) == ("p2",) and graph.order == ["p1", "p2"]


def test_g12_empty_directory(tmp_path: Path) -> None:
    graph = rg.build_graph([write(tmp_path / "v", {})])
    assert graph.nodes == {} and graph.heads == () and graph.problems == []


def test_g13_computed_revision_id(tmp_path: Path) -> None:
    src = 'revision = make_id()\ndown_revision = None\nbranch_labels = None\ndepends_on = None\n'
    assert "MC-CHN-1" in codes(rg.build_graph([write(tmp_path / "v", {"a.py": src})]))


def test_requires_is_recorded_and_never_an_edge(tmp_path: Path) -> None:
    src = rev("a", None) + '\nframework_requires = "0004_rbac_refresh_tokens"\n'
    graph = rg.build_graph([write(tmp_path / "v", {"a.py": src})])
    assert graph.nodes["a"].requires == "0004_rbac_refresh_tokens" and graph.nodes["a"].down == () and graph.problems == []
    bad = rev("b", None) + "\nframework_requires = 4\n"
    assert rg.build_graph([write(tmp_path / "w", {"b.py": bad})]).nodes["b"].requires_invalid is True
