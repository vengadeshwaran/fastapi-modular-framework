"""Builds the StorageManager and its disks from settings. Nothing is created or contacted here:
disks are constructed on first use (so ``boto3`` loads only when the s3 disk is used)."""

from collections.abc import Callable, Mapping
from pathlib import Path

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.storage.contracts.storage_driver import StorageDriver
from fastapi_modular_framework.storage.drivers.local import LocalDriver
from fastapi_modular_framework.storage.exceptions import StorageConfigurationError
from fastapi_modular_framework.storage.manager import StorageManager
from fastapi_modular_framework.storage.signing import UrlSigner, derive_key
from fastapi_modular_framework.storage.validation.file_validator import FileValidator, ValidationPolicy
from fastapi_modular_framework.storage.visibility import Visibility

#: Custom disk factories receive the settings and the signer and return a driver.
CustomDisk = Callable[[Settings, UrlSigner], StorageDriver]


def project_root() -> Path:
    """The project root: the directory the process runs from (resolved at call time, never at import)."""
    return Path.cwd().resolve()


def resolve_root(value: str) -> Path:
    """Relative storage roots are relative to the project root: the directory the process runs from.

    The framework is an installed package, so its own location says nothing about the project. Resolved on
    every call (never at import time), so two projects in two processes never share a root.
    """
    path = Path(value)
    return path if path.is_absolute() else project_root() / path


def create_signer(settings: Settings) -> UrlSigner:
    return UrlSigner(derive_key(settings.STORAGE_SIGNING_KEY.get_secret_value(), settings.JWT_SECRET_KEY.get_secret_value()))


def create_manager(settings: Settings, *, disks: Mapping[str, CustomDisk] = {}) -> StorageManager:  # noqa: B006 - read-only
    signer = create_signer(settings)
    manager = StorageManager(
        settings.STORAGE_DEFAULT_DISK, validator=FileValidator(ValidationPolicy.from_settings(settings)), signer=signer
    )
    temp_base = settings.STORAGE_TEMPORARY_URL_BASE
    manager.register_disk(
        "local",
        lambda: LocalDriver(resolve_root(settings.STORAGE_LOCAL_ROOT), name="local", visibility=Visibility.PRIVATE, temporary_url_base=temp_base, signer=signer),
    )
    manager.register_disk(
        "public",
        lambda: LocalDriver(
            resolve_root(settings.STORAGE_PUBLIC_ROOT), name="public", visibility=Visibility.PUBLIC,
            url_base=settings.STORAGE_PUBLIC_URL, temporary_url_base=temp_base, signer=signer,
        ),
    )
    if settings.STORAGE_S3_BUCKET:
        def build_s3() -> StorageDriver:
            from fastapi_modular_framework.storage.drivers.s3 import build  # lazy: keeps boto3 (and this module) unloaded until used

            return build(settings, "s3")

        manager.register_disk("s3", build_s3)
    for name, factory in disks.items():
        manager.register_disk(name, lambda f=factory: f(settings, signer))  # type: ignore[misc]
    if not manager.registry.has(settings.STORAGE_DEFAULT_DISK):
        raise StorageConfigurationError(
            f"STORAGE_DEFAULT_DISK='{settings.STORAGE_DEFAULT_DISK}' is not a configured disk (available: {', '.join(manager.disks())})."
        )
    return manager


def project_relative(path: Path) -> str:
    try:
        return path.relative_to(project_root()).as_posix()
    except ValueError:
        return path.name  # never print absolute paths outside the project


