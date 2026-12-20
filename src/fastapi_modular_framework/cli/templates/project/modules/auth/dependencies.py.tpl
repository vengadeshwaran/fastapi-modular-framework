"""Dependencies for this project's routes, built on the framework's authentication.

Use them in your own routers::

    from fastapi import APIRouter

    from {{ package }}.modules.auth.dependencies import AdminUser, CurrentUser

    router = APIRouter(prefix="/posts")


    @router.get("/mine")
    def my_posts(user: CurrentUser) -> dict[str, object]:   # 401 without a valid Bearer access token
        return {"user_id": user.id, "email": user.email}


    @router.delete("/{post_id}")
    def delete_post(post_id: int, admin: AdminUser) -> None:  # 403 unless the user has the "admin" role
        ...
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.dependencies.auth import get_current_user, get_optional_current_user, require_roles
from fastapi_modular_framework.models.user import User

#: The authenticated, active user (401 otherwise).
CurrentUser = Annotated[User, Depends(get_current_user)]
#: The user when a valid token is sent, else ``None`` (public routes that personalise their answer).
OptionalUser = Annotated[User | None, Depends(get_optional_current_user)]
#: A user holding the ``admin`` role (403 otherwise). Use ``require_roles([...])`` for other role names.
AdminUser = Annotated[User, Depends(require_roles(["admin"]))]
