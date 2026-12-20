"""Safe notification templates (Jinja2, optional dependency).

* A template ``welcome`` is the pair ``welcome.html`` (HTML, autoescaped) and/or
  ``welcome.txt`` (plain text) in ``NOTIFICATION_TEMPLATE_DIR``; ``{% extends "base.html" %}``
  gives reusable layouts, organised in sub-folders (``billing/receipt``).
* Rendering uses Jinja's **sandbox**: templates cannot reach Python internals
  (``__class__``, ``__globals__``, ``os``...) or call unsafe methods, and no custom filters,
  globals or extensions are installed.
* ``StrictUndefined``: a missing variable is an error, never an empty string.
* The context must be plain JSON data (the same rules as queue payloads), so arbitrary
  objects - and credential-looking keys such as ``password`` or ``token`` - cannot be
  passed into a template.
* Template names are validated and confined to the template directory.

Jinja2 is imported lazily; without it, rendering raises a clear install message.
"""

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from fastapi_modular_framework.notifications.exceptions import NotificationDependencyError, NotificationPayloadError, TemplateError
from fastapi_modular_framework.notifications.payload import validate_payload

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_\-]*(/[A-Za-z0-9_][A-Za-z0-9_\-]*)*")
MAX_RENDERED_BYTES = 1_000_000


@dataclass(frozen=True)
class RenderedTemplate:
    html: str | None
    text: str | None


class TemplateRenderer:
    def __init__(self, directory: str | Path, *, max_context_bytes: int = 65_536) -> None:
        self.directory = Path(directory)
        self.max_context_bytes = max_context_bytes
        self._env: Any = None

    def _environment(self) -> Any:
        if self._env is None:
            try:
                from jinja2 import FileSystemLoader, StrictUndefined  # noqa: PLC0415 - optional dependency
                from jinja2.sandbox import SandboxedEnvironment  # noqa: PLC0415
            except ImportError as exc:
                raise NotificationDependencyError(
                    "Notification templates need the 'jinja2' package. Install it with: pip install jinja2 "
                    "(or pip install -r requirements-notifications.txt)"
                ) from exc
            if not self.directory.is_dir():
                raise TemplateError(f"The notification template directory '{self.directory}' does not exist.")
            self._env = SandboxedEnvironment(
                loader=FileSystemLoader(str(self.directory), followlinks=False),
                autoescape=lambda name: bool(name) and name.endswith(".html"),
                undefined=StrictUndefined,
                trim_blocks=True,
                lstrip_blocks=True,
            )
        return self._env

    def render(self, name: str, context: dict[str, Any] | None = None) -> RenderedTemplate:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise TemplateError("The template name must be letters, digits, '_' or '-' (with '/' for folders).")
        try:
            validate_payload(dict(context or {}), max_bytes=self.max_context_bytes, label="template context")
        except NotificationPayloadError as exc:
            raise TemplateError(f"Invalid template context: {exc.message}") from None
        env = self._environment()
        from jinja2 import TemplateNotFound, TemplateSyntaxError, UndefinedError
        from jinja2.exceptions import SecurityError

        rendered: dict[str, str | None] = {}
        for kind in ("html", "txt"):
            try:
                template = env.get_template(f"{name}.{kind}")
            except TemplateNotFound:
                rendered[kind] = None
                continue
            except TemplateSyntaxError as exc:
                raise TemplateError(f"Template '{name}.{kind}' has a syntax error on line {exc.lineno}.") from None
            try:
                text = template.render(**(context or {}))
            except UndefinedError as exc:
                raise TemplateError(f"Template '{name}.{kind}' uses a variable that was not provided: {exc.message}") from None
            except SecurityError:
                raise TemplateError(f"Template '{name}.{kind}' tried to do something that is not allowed.") from None
            except TemplateSyntaxError as exc:
                raise TemplateError(f"Template '{name}.{kind}' has a syntax error on line {exc.lineno}.") from None
            except Exception as exc:  # noqa: BLE001 - never leak template internals
                raise TemplateError(f"Template '{name}.{kind}' failed to render ({type(exc).__name__}).") from None
            if len(text.encode("utf-8")) > MAX_RENDERED_BYTES:
                raise TemplateError(f"Template '{name}.{kind}' rendered more than {MAX_RENDERED_BYTES} bytes.")
            rendered[kind] = text
        if rendered["html"] is None and rendered["txt"] is None:
            raise TemplateError(f"No template named '{name}' ({name}.html / {name}.txt) was found.")
        return RenderedTemplate(html=rendered["html"], text=rendered["txt"])
