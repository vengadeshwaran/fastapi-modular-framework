"""Minimal ``{{ variable }}`` template engine with centralized template loading."""

from importlib import resources
from pathlib import Path, PurePosixPath
import re

from fastapi_modular_framework.cli.utils.errors import TemplateError

#: Packaged resource (works from a source checkout, an editable install and an installed wheel).
TEMPLATES_DIR = Path(str(resources.files("fastapi_modular_framework.cli") / "templates"))
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class TemplateEngine:
    """Loads ``*.tpl`` files from one directory and renders them strictly."""

    def __init__(self, templates_dir: Path = TEMPLATES_DIR) -> None:
        self.templates_dir = templates_dir

    def load(self, name: str) -> str:
        """Return template source.

        ``name`` is a file name, optionally inside a sub-folder
        (``scaffold/route_crud.py.tpl``); absolute paths and ``..`` are rejected.
        """
        posix = PurePosixPath(name)
        if "\\" in name or posix.is_absolute() or ".." in posix.parts or not name:
            raise TemplateError(f"Invalid template name '{name}'.")
        path = (self.templates_dir / posix).resolve()
        if not path.is_relative_to(self.templates_dir.resolve()):
            raise TemplateError(f"Invalid template name '{name}'.")
        if not path.is_file():
            raise TemplateError(f"Template '{name}' not found in {self.templates_dir}.")
        return path.read_text(encoding="utf-8")

    @staticmethod
    def render_string(source: str, context: dict[str, str]) -> str:
        """Replace every ``{{ var }}``; unknown variables raise (no silent blanks)."""

        def substitute(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in context:
                raise TemplateError(f"Template variable '{key}' has no value.")
            return context[key]

        return _PLACEHOLDER.sub(substitute, source)

    def render(self, name: str, context: dict[str, str]) -> str:
        """Load and render the template called ``name``."""
        return self.render_string(self.load(name), context)
