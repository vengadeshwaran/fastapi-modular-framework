#!/usr/bin/env python
"""{{ title }} command line entry point: ``python manage.py --help`` (delegates to the framework CLI)."""

import os

#: Makes the framework CLI (queue:work, schedule:work, event:list, ...) use this project's settings, and through
#: them its provider factory (``FRAMEWORK_PROVIDER_FACTORY``), exactly like the web application. A real
#: environment variable of the same name wins.
SETTINGS_FACTORY = "config.settings:get_project_settings"


def main() -> None:
    os.environ.setdefault("FRAMEWORK_SETTINGS_FACTORY", SETTINGS_FACTORY)
    from fastapi_modular_framework.cli.main import main as run_framework_cli  # the framework's CLI

    run_framework_cli()


if __name__ == "__main__":
    main()
