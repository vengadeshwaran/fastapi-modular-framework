"""FastAPI application entry point (``uvicorn fastapi_modular_framework.main:app``)."""

from fastapi_modular_framework.core.application import create_application

app = create_application()
