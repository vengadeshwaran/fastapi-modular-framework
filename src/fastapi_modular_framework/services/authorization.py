"""Role-rank authorization for user management: the single place that decides who may modify whom.

Ranks: ``user`` (and any custom role) 1, ``admin`` 2, ``super_admin`` 3. A user holding several roles has the rank of
the highest one. The policy for *modifying another user* (``PUT /users/{id}``):

* the caller must strictly outrank the target, so an admin cannot touch another admin or a super_admin, and a
  super_admin cannot touch another super_admin;
* an ``admin`` may only change a standard user's non-credential fields (the name);
* changing another user's password, e-mail or active status is reserved for ``super_admin``;
* a user may update their own name, e-mail and password, never their own active status (unless an administrator),
  and nothing here can grant a role: roles change only through the super_admin-only role endpoint.

Controllers call :func:`authorize_user_update`; none of them compares roles itself.
"""

from collections.abc import Collection
from typing import Any

ROLE_RANKS: dict[str, int] = {"user": 1, "admin": 2, "super_admin": 3}
STANDARD_RANK = 1
ADMIN_RANK = ROLE_RANKS["admin"]
SUPER_ADMIN_RANK = ROLE_RANKS["super_admin"]
#: Fields whose change on *another* account is reserved for super_admin.
SENSITIVE_FIELDS = frozenset({"password", "email", "is_active"})


class AuthorizationError(Exception):
    """The caller is authenticated but not allowed to do this (HTTP 403). The message is safe to return."""


def role_rank(user: Any) -> int:
    """Rank of ``user`` (anything with ``roles`` whose items have a ``name``). Unknown roles count as standard users."""
    names = {getattr(role, "name", None) for role in (getattr(user, "roles", None) or [])}
    return max([ROLE_RANKS.get(name, STANDARD_RANK) for name in names if name] or [STANDARD_RANK])


def is_admin(user: Any) -> bool:
    """True for ``admin`` and ``super_admin``."""
    return role_rank(user) >= ADMIN_RANK


def authorize_user_update(actor: Any, target: Any, fields: Collection[str]) -> None:
    """Raise :class:`AuthorizationError` unless ``actor`` may change ``fields`` of ``target``."""
    fields = set(fields)
    if actor.id == target.id:
        if "is_active" in fields and not is_admin(actor):
            raise AuthorizationError("Only administrators can modify account activation status.")
        return
    actor_rank, target_rank = role_rank(actor), role_rank(target)
    if actor_rank < ADMIN_RANK or actor_rank <= target_rank:
        raise AuthorizationError("You do not have permission to update this user.")
    if actor_rank < SUPER_ADMIN_RANK and fields & SENSITIVE_FIELDS:
        raise AuthorizationError(
            "Only a super administrator can change another user's password, email or activation status."
        )
