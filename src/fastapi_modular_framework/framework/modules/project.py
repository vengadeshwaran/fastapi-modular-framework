"""Project integration: loading a project's settings and provider factories from dotted paths.

A *project* (an application built on this framework) can plug into every process that builds the
application - the web server and the CLI workers - through two configuration values:

* ``FRAMEWORK_SETTINGS_FACTORY`` (process environment variable, ``"package.module:callable"``): called by
  ``fastapi_modular_framework.core.config.get_settings`` instead of constructing the framework ``Settings``. It must return a
  ``Settings`` instance (normally a subclass). It is an environment variable because it must be known
  before any settings exist; generated projects set it in ``manage.py`` (``setdefault``: a real variable wins).
* ``Settings.FRAMEWORK_PROVIDER_FACTORY`` (``"package.module:callable"``): called by ``create_application``
  with the settings; it returns the provider classes to use. Unset = the framework's own providers.

Both are resolved lazily, per call (no registry, no cached state here), and import errors are reported
without the text of arbitrary exceptions raised by project code.
"""

import re
from typing import Any

from fastapi_modular_framework.framework.modules.activation import import_from_path
from fastapi_modular_framework.framework.modules.errors import InvalidModuleConfigurationError, ModuleError, ModuleLoadError
from fastapi_modular_framework.framework.provider import ServiceProvider

SETTINGS_FACTORY_ENV = "FRAMEWORK_SETTINGS_FACTORY"
DOTTED_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*:[A-Za-z_][A-Za-z0-9_]*")


def validate_dotted_path(path: str, what: str) -> str:
    if not DOTTED_PATH.fullmatch(path):
        raise InvalidModuleConfigurationError(f"{what} must look like 'package.module:callable', got {path!r}.")
    return path


def load_factory(path: str, what: str) -> Any:
    """Import the callable at ``path``; import problems become :class:`ModuleLoadError`."""
    validate_dotted_path(path, what)
    try:
        factory = import_from_path(path, what)
    except ModuleLoadError:
        raise
    except Exception as exc:  # code of the project failed while importing: say where, never what
        raise ModuleLoadError(what, path, f"{type(exc).__name__} while importing it") from None
    if not callable(factory):
        raise InvalidModuleConfigurationError(f"{what} '{path}' is not callable.")
    return factory


def load_provider_classes(path: str, settings: Any) -> tuple[type[ServiceProvider], ...]:
    """Call the project's provider factory with ``settings`` and validate what it returns."""
    factory = load_factory(path, "provider factory")
    try:
        classes = tuple(factory(settings))
    except ModuleError:
        raise
    except Exception as exc:  # never echo project exception text (it may contain configuration values)
        raise ModuleLoadError("provider factory", path, f"{type(exc).__name__} while building the provider list") from None
    for item in classes:
        if not (isinstance(item, type) and issubclass(item, ServiceProvider)):
            raise InvalidModuleConfigurationError(f"Provider factory '{path}' returned {item!r}, which is not a ServiceProvider class.")
    return classes
