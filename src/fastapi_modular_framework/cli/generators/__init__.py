"""Template-based code generators."""

from fastapi_modular_framework.cli.generators.base import BaseGenerator, GenerationResult
from fastapi_modular_framework.cli.generators.components import (
    CommandGenerator,
    ControllerGenerator,
    MiddlewareGenerator,
    ModelGenerator,
    ProviderGenerator,
    RepositoryGenerator,
    ResourceGenerator,
    ServiceGenerator,
)
from fastapi_modular_framework.cli.generators.crud import CrudGenerator, CrudResult
from fastapi_modular_framework.cli.generators.events import EventGenerator, JobGenerator, ListenerGenerator, NotificationGenerator
from fastapi_modular_framework.cli.generators.file_generator import FileGenerator
from fastapi_modular_framework.cli.generators.template_engine import TemplateEngine

__all__ = [
    "BaseGenerator",
    "CommandGenerator",
    "ControllerGenerator",
    "CrudGenerator",
    "CrudResult",
    "JobGenerator",
    "ListenerGenerator",
    "MiddlewareGenerator",
    "ProviderGenerator",
    "ResourceGenerator",
    "EventGenerator",
    "FileGenerator",
    "GenerationResult",
    "ModelGenerator",
    "NotificationGenerator",
    "RepositoryGenerator",
    "ServiceGenerator",
    "TemplateEngine",
]
