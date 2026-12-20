"""Static revision graph (STEP 9 Phase 3.5; Q-4).

Reads Alembic revision files with :mod:`ast` only. A revision module is **never imported or executed** (module-level code of a
file under review must not run), and Alembic's script-directory loader is not used. Standard library only. Every problem is collected
(all-errors), each tagged with a stable ``MC-CHN-*`` code.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

#: Directories of the bundled framework chain, relative to the package (same list as ``migration_scopes``).
BUNDLED_VERSION_DIRECTORIES = ("migrations/versions", "queue/migrations", "scheduler/migrations", "notifications/migrations")


def framework_directories() -> list[Path]:
    package = Path(__file__).resolve().parents[2]
    return [package / d for d in BUNDLED_VERSION_DIRECTORIES]


@dataclass(frozen=True)
class Problem:
    code: str  # MC-CHN-1 .. MC-CHN-5
    file: str
    message: str
    fix: str
    severity: str = "error"


@dataclass(frozen=True)
class RevisionNode:
    revision: str
    down: tuple[str, ...]
    depends: tuple[str, ...]
    path: Path
    requires: str | None = None
    requires_invalid: bool = False

    @property
    def parents(self) -> tuple[str, ...]:
        return self.down + self.depends


@dataclass
class Graph:
    nodes: dict[str, RevisionNode] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    heads: tuple[str, ...] = ()
    order: list[str] = field(default_factory=list)  # oldest first

    def ancestors(self, revision: str) -> set[str]:
        """``revision`` and every revision below it that exists in the graph."""
        seen: set[str] = set()
        stack = [revision]
        while stack:
            current = stack.pop()
            if current in seen or current not in self.nodes:
                continue
            seen.add(current)
            stack.extend(self.nodes[current].parents)
        return seen


def _strings(node: ast.AST | None) -> tuple[list[str], bool]:
    """``(string literals, fully static)`` of a ``None`` / string / tuple-or-list-of-strings expression."""
    if isinstance(node, ast.Constant) and node.value is None:
        return [], True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value], True
    if isinstance(node, (ast.Tuple, ast.List)):
        values: list[str] = []
        for element in node.elts:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                values.append(element.value)
            else:
                return values, False
        return values, True
    return [], False


def _assignments(tree: ast.Module) -> dict[str, ast.AST | None]:
    found: dict[str, ast.AST | None] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            found[node.target.id] = node.value
    return found


def parse_revision_file(path: Path) -> tuple[RevisionNode | None, Problem | None]:
    """Parse one revision file without importing it."""
    name = path.name
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return None, Problem("MC-CHN-1", name, f"{name}: the file cannot be read.", "Check the file permissions and encoding (UTF-8).")
    except (SyntaxError, ValueError):
        return None, Problem("MC-CHN-1", name, f"{name}: the file has a syntax error, so its revision cannot be determined.", "Fix the syntax error in the revision file.")
    values = _assignments(tree)
    revision, ok_revision = _strings(values.get("revision"))
    if "revision" not in values or not ok_revision or len(revision) != 1:
        return None, Problem("MC-CHN-1", name, f"{name}: 'revision' must be a string literal so it can be read without running the file.", "Assign a literal string to 'revision'.")
    if "down_revision" not in values:
        return None, Problem("MC-CHN-1", name, f"{name}: 'down_revision' is missing.", "Add 'down_revision = None' (first revision) or the parent revision id.")
    down, ok_down = _strings(values["down_revision"])
    depends, ok_depends = _strings(values.get("depends_on"))
    if not ok_down or not ok_depends:
        return None, Problem("MC-CHN-1", name, f"{name}: 'down_revision' and 'depends_on' must be string literals (or tuples of them).", "Use literal revision ids.")
    requires: str | None = None
    invalid = False
    if "framework_requires" in values:
        node = values["framework_requires"]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            requires = node.value
        else:
            invalid = True
    return RevisionNode(revision[0], tuple(down), tuple(depends), path, requires, invalid), None


def build_graph(directories: list[Path], *, external_parents: frozenset[str] = frozenset()) -> Graph:
    """The graph of the revision files in ``directories``. ``external_parents`` are ids that are known elsewhere (not reported as missing)."""
    graph = Graph()
    owners: dict[str, str] = {}
    for directory in directories:
        directory = Path(directory)
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("__"):
                continue
            node, problem = parse_revision_file(path)
            if problem is not None:
                graph.problems.append(problem)
                continue
            assert node is not None
            if node.revision in graph.nodes:
                graph.problems.append(
                    Problem("MC-CHN-2", path.name, f"{path.name}: revision id '{node.revision}' is already used by {owners[node.revision]}.", "Give every revision file a unique 'revision' id.")
                )
                continue
            graph.nodes[node.revision] = node
            owners[node.revision] = path.name

    referenced: set[str] = set()
    for node in graph.nodes.values():
        for parent in node.parents:
            referenced.add(parent)
            if parent not in graph.nodes and parent not in external_parents:
                graph.problems.append(
                    Problem("MC-CHN-3", node.path.name, f"{node.path.name}: parent revision '{parent}' does not exist in this scope.", "Point 'down_revision' at an existing revision of the same scope.")
                )
        if len(node.down) > 1:
            graph.problems.append(Problem("MC-CHN-5", node.path.name, f"{node.path.name}: merge point of {', '.join(node.down)}.", "No action needed.", "info"))
    graph.heads = tuple(sorted(r for r in graph.nodes if r not in referenced))

    # topological order (oldest first); anything left over is part of a cycle
    remaining = {r: {p for p in n.parents if p in graph.nodes} for r, n in graph.nodes.items()}
    while remaining:
        ready = sorted(r for r, deps in remaining.items() if not deps)
        if not ready:
            cyc = ", ".join(sorted(remaining))
            graph.problems.append(Problem("MC-CHN-4", ", ".join(sorted(remaining)), f"Revision cycle among: {cyc}.", "Remove the circular down_revision/depends_on reference."))
            break
        for r in ready:
            graph.order.append(r)
            del remaining[r]
        for deps in remaining.values():
            deps.difference_update(ready)
    if len(graph.heads) > 1:
        graph.problems.append(
            Problem("MC-CHN-4", ", ".join(graph.heads), f"Multiple heads: {', '.join(graph.heads)}.", "Merge the branches with 'alembic merge heads' (or re-parent one of the revisions).")
        )
    return graph
