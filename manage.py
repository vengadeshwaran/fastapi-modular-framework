#!/usr/bin/env python
"""Development entry point of the framework checkout: ``python manage.py --help``.

Installed projects use their own ``manage.py`` or the ``fastapi-modular`` executable (same command registry).
"""

from fastapi_modular_framework.cli.main import main

if __name__ == "__main__":
    main()
