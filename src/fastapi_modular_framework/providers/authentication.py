"""Authentication provider: repositories and services as request-scoped bindings.

Example of resolving a service in a route::

    @router.get("/example")
    def example(service: UserService = Depends(inject(UserService))): ...
"""

from sqlalchemy.orm import Session

from fastapi_modular_framework.framework.provider import ServiceProvider
from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import UserRepository
from fastapi_modular_framework.services.auth_service import AuthService
from fastapi_modular_framework.services.role_service import RoleService
from fastapi_modular_framework.services.user_service import UserService


class AuthenticationServiceProvider(ServiceProvider):
    """Wires user/role/token repositories and the services built on them."""

    def register(self) -> None:
        c = self.container
        c.scoped(UserRepository, lambda r: UserRepository(r.resolve(Session)))
        c.scoped(RoleRepository, lambda r: RoleRepository(r.resolve(Session)))
        c.scoped(
            RefreshTokenRepository,
            lambda r: RefreshTokenRepository(r.resolve(Session)),
        )
        c.scoped(UserService, lambda r: UserService(r.resolve(UserRepository), self.settings))  # type: ignore[arg-type]
        c.scoped(
            RoleService,
            lambda r: RoleService(r.resolve(RoleRepository), r.resolve(UserRepository)),
        )
        c.scoped(
            AuthService,
            lambda r: AuthService(
                r.resolve(UserRepository),
                r.resolve(RoleRepository),
                r.resolve(RefreshTokenRepository),
                self.settings,  # type: ignore[arg-type]
            ),
        )
