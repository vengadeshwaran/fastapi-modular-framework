"""Core provider: binds configuration."""

import logging

from fastapi_modular_framework.core.config import Settings
from fastapi_modular_framework.framework.provider import ServiceProvider

logger = logging.getLogger(__name__)


class CoreServiceProvider(ServiceProvider):
    """Makes the validated :class:`Settings` injectable."""

    def register(self) -> None:
        self.container.instance(Settings, self.settings)

    def boot(self) -> None:
        # safe_summary() never contains secrets.
        logger.info("Application booted: %s", self.settings.safe_summary())
