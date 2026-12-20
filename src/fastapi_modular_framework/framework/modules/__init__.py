"""Module registry infrastructure (metadata and dependency resolution only).

Importing this package never imports a provider or any optional module.
"""

from fastapi_modular_framework.framework.modules.errors import (
    ModuleLoadError,
    CircularModuleDependencyError,
    DuplicateModuleError,
    InvalidModuleConfigurationError,
    MissingModuleDependencyError,
    ModuleError,
    UnknownModuleError,
)
from fastapi_modular_framework.framework.modules.activation import EXPLICIT, LEGACY, ActivationPlan, import_from_path, resolve_activation
from fastapi_modular_framework.framework.modules.drivers import package_installed, validate_driver_packages
from fastapi_modular_framework.framework.modules.legacy import LEGACY_FLAGS, resolve_legacy_modules, validate_driver_requirements
from fastapi_modular_framework.framework.modules.manifest import MANIFEST
from fastapi_modular_framework.framework.modules.registry import ModuleRegistry
from fastapi_modular_framework.framework.modules.spec import ModuleSpec

__all__ = [
    "ActivationPlan",
    "EXPLICIT",
    "LEGACY",
    "ModuleLoadError",
    "import_from_path",
    "package_installed",
    "resolve_activation",
    "validate_driver_packages",
    "CircularModuleDependencyError",
    "DuplicateModuleError",
    "InvalidModuleConfigurationError",
    "LEGACY_FLAGS",
    "MANIFEST",
    "MissingModuleDependencyError",
    "ModuleError",
    "ModuleRegistry",
    "ModuleSpec",
    "UnknownModuleError",
    "resolve_legacy_modules",
    "validate_driver_requirements",
]
