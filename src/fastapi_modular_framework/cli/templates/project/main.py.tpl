"""{{ title }} application entry point.

Run it with::

    uvicorn {{ package }}.main:app --reload
"""

from fastapi_modular_framework.core.application import create_application  # the installed framework's factory

from {{ package }}.api.router import register_routes
from config.settings import get_project_settings


def create_app():
    """Build the application: the framework's factory first, then this project's routes."""
    settings = get_project_settings()
    application = create_application(settings)
    register_routes(application, settings.API_PREFIX)
    return application


app = create_app()
