"""Safe file writer used by every generator."""

from dataclasses import dataclass
from pathlib import Path

from fastapi_modular_framework.cli.utils.errors import FileExistsCLIError
from fastapi_modular_framework.cli.utils.paths import ensure_within


@dataclass(frozen=True)
class WriteResult:
    """Outcome of a write."""

    path: Path  # absolute
    relative_path: Path  # relative to the project root
    overwritten: bool


class FileGenerator:
    """Writes text files inside a project root without clobbering by accident."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def resolve(self, directory: str, filename: str) -> tuple[Path, Path]:
        """Return (absolute, root-relative) target path, enforcing path safety."""
        target_dir = ensure_within(self.root / directory, self.root)
        target = ensure_within(target_dir / filename, target_dir)
        return target, target.relative_to(self.root)

    def write(self, directory: str, filename: str, content: str, *, force: bool = False) -> WriteResult:
        """Create ``directory/filename`` under the root.

        * the final path must stay inside ``root/directory``
        * existing files are never replaced unless ``force`` is set
        * parent directories are created as needed
        """
        target, relative = self.resolve(directory, filename)

        existed = target.exists()
        if existed and not force:
            raise FileExistsCLIError(
                f"File already exists: {relative.as_posix()}\n"
                f"Use --force to overwrite it."
            )
        if existed and not target.is_file():
            raise FileExistsCLIError(f"Cannot overwrite non-file path: {relative.as_posix()}")

        target.parent.mkdir(parents=True, exist_ok=True)
        # "x" makes the no-overwrite guarantee atomic (no check-then-write race).
        with target.open("w" if force else "x", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return WriteResult(path=target, relative_path=relative, overwritten=existed)
