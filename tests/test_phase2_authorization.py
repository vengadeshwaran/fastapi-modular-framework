"""STEP 9 Phase 2 - task 2.1 (role-rank authorization, SEC-01) and task 2.2 (session revocation, SEC-04)."""

from collections.abc import Iterator

from fastapi import FastAPI
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from fastapi_modular_framework.models.refresh_token import RefreshToken
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError
from fastapi_modular_framework.testing.application import close_test_application, create_test_application
from fastapi_modular_framework.testing.authentication import AuthHelper, bearer
from fastapi_modular_framework.testing.http import HTTPTestClient

USERS = "/api/v1/users"
ROLES = "/api/v1/roles"
AUTH = "/api/v1/auth"
PASSWORD = "correct horse battery"
NEW_PASSWORD = "another long passphrase"


@pytest.fixture
def app() -> Iterator[FastAPI]:
    application = create_test_application(FRAMEWORK_MODULES=["core", "database", "auth"])
    yield application
    close_test_application(application)


@pytest.fixture
def helper(app: FastAPI) -> AuthHelper:
    return AuthHelper(app)


def uid(client: HTTPTestClient) -> int:
    return client.user.id  # type: ignore[attr-defined]


def make(helper: AuthHelper, role: str, email: str) -> tuple[HTTPTestClient, int]:
    client = helper.client(role, email=email, password=PASSWORD)
    return client, uid(client)


# == 2.1 rank policy =========================================================================
def test_admin_cannot_change_a_super_admins_password(helper: AuthHelper) -> None:
    admin, _ = make(helper, "admin", "admin@example.com")
    _, boss = make(helper, "super_admin", "boss@example.com")
    assert admin.put(f"{USERS}/{boss}", json={"password": "hacked-password-1"}).status_code == 403
    assert HTTPTestClient(helper.app).post(f"{AUTH}/login", json={"email": "boss@example.com", "password": "hacked-password-1"}).status_code == 401
    assert HTTPTestClient(helper.app).post(f"{AUTH}/login", json={"email": "boss@example.com", "password": PASSWORD}).status_code == 200


def test_admin_cannot_change_a_super_admins_email(helper: AuthHelper) -> None:
    admin, _ = make(helper, "admin", "admin@example.com")
    _, boss = make(helper, "super_admin", "boss@example.com")
    assert admin.put(f"{USERS}/{boss}", json={"email": "evil@example.com"}).status_code == 403


def test_admin_cannot_deactivate_a_super_admin(helper: AuthHelper) -> None:
    admin, _ = make(helper, "admin", "admin@example.com")
    _, boss = make(helper, "super_admin", "boss@example.com")
    assert admin.put(f"{USERS}/{boss}", json={"is_active": False}).status_code == 403
    assert admin.put(f"{USERS}/{boss}", json={"name": "Renamed"}).status_code == 403  # not even harmless fields


@pytest.mark.parametrize("payload", [{"name": "X"}, {"password": "hacked-password-1"}, {"email": "x@example.com"}, {"is_active": False}])
def test_admin_cannot_modify_another_admin(helper: AuthHelper, payload: dict) -> None:
    admin, _ = make(helper, "admin", "admin@example.com")
    _, peer = make(helper, "admin", "peer@example.com")
    assert admin.put(f"{USERS}/{peer}", json=payload).status_code == 403


def test_admin_can_update_the_name_of_a_standard_user(helper: AuthHelper) -> None:
    admin, _ = make(helper, "admin", "admin@example.com")
    _, target = make(helper, "user", "user@example.com")
    response = admin.put(f"{USERS}/{target}", json={"name": "New Name"})
    assert response.status_code == 200 and response.json()["name"] == "New Name"


@pytest.mark.parametrize("payload", [{"password": "hacked-password-1"}, {"email": "x@example.com"}, {"is_active": False}])
def test_admin_cannot_change_a_standard_users_credentials_or_status(helper: AuthHelper, payload: dict) -> None:
    """Only a super_admin may change another user's password, e-mail or active status."""
    admin, _ = make(helper, "admin", "admin@example.com")
    _, target = make(helper, "user", "user@example.com")
    assert admin.put(f"{USERS}/{target}", json=payload).status_code == 403


@pytest.mark.parametrize("target_role", ["admin", "user"])
def test_super_admin_can_manage_admins_and_standard_users(helper: AuthHelper, target_role: str) -> None:
    root, _ = make(helper, "super_admin", "root@example.com")
    _, target = make(helper, target_role, "target@example.com")
    for payload in ({"name": "Renamed"}, {"password": NEW_PASSWORD}, {"email": "moved@example.com"}, {"is_active": False}):
        assert root.put(f"{USERS}/{target}", json=payload).status_code == 200, payload


def test_super_admin_cannot_modify_another_super_admin(helper: AuthHelper) -> None:
    root, _ = make(helper, "super_admin", "root@example.com")
    _, other = make(helper, "super_admin", "other@example.com")
    assert root.put(f"{USERS}/{other}", json={"password": "hacked-password-1"}).status_code == 403


def test_user_can_update_own_permitted_fields(helper: AuthHelper) -> None:
    user, me = make(helper, "user", "me@example.com")
    assert user.put(f"{USERS}/{me}", json={"name": "Me Again"}).status_code == 200
    assert user.put(f"{USERS}/{me}", json={"password": NEW_PASSWORD}).status_code == 200
    assert user.put(f"{USERS}/{me}", json={"email": "me2@example.com"}).status_code == 200


def test_user_cannot_change_own_active_flag_or_other_users(helper: AuthHelper) -> None:
    user, me = make(helper, "user", "me@example.com")
    _, other = make(helper, "user", "other@example.com")
    assert user.put(f"{USERS}/{me}", json={"is_active": False}).status_code == 403
    assert user.put(f"{USERS}/{other}", json={"name": "Hacked"}).status_code == 403


def test_no_user_can_elevate_their_own_privilege_through_a_profile_update(app: FastAPI, helper: AuthHelper) -> None:
    for role in ("user", "admin"):
        client, me = make(helper, role, f"{role}-self@example.com")
        response = client.put(f"{USERS}/{me}", json={"name": "Sneaky", "roles": ["super_admin"], "role": "super_admin", "is_superuser": True})
        assert response.status_code == 200
        assert [r for r in response.json().get("roles", [])] in ([], [role])  # unknown fields are ignored, never applied
        me_roles = client.get(f"{AUTH}/me").json()["roles"]
        assert me_roles == [role]


@pytest.mark.parametrize("role", ["user", "admin"])
def test_self_role_escalation_is_forbidden(helper: AuthHelper, role: str) -> None:
    client, me = make(helper, role, f"{role}-esc@example.com")
    assert client.post(f"{ROLES}/users/{me}", json={"role_name": "super_admin"}).status_code == 403
    assert client.get(f"{AUTH}/me").json()["roles"] == [role]


def test_role_assignment_remains_super_admin_only(helper: AuthHelper) -> None:
    root, _ = make(helper, "super_admin", "root@example.com")
    _, target = make(helper, "user", "user@example.com")
    anonymous = helper.anonymous_client()
    assert anonymous.post(f"{ROLES}/users/{target}", json={"role_name": "admin"}).status_code == 401
    assert root.post(f"{ROLES}/users/{target}", json={"role_name": "admin"}).status_code == 200
    assert root.post(f"{ROLES}/users/{target}", json={"role_name": "no_such_role"}).status_code == 404
    assert root.post(f"{ROLES}/users/999999", json={"role_name": "admin"}).status_code == 404


def test_delete_remains_super_admin_only(helper: AuthHelper) -> None:
    root, _ = make(helper, "super_admin", "root@example.com")
    admin, _ = make(helper, "admin", "admin@example.com")
    user, _ = make(helper, "user", "user@example.com")
    _, victim = make(helper, "user", "victim@example.com")
    assert helper.anonymous_client().delete(f"{USERS}/{victim}").status_code == 401
    assert user.delete(f"{USERS}/{victim}").status_code == 403
    assert admin.delete(f"{USERS}/{victim}").status_code == 403
    assert root.delete(f"{USERS}/{victim}").status_code == 200
    assert root.delete(f"{USERS}/{victim}").status_code == 404


def test_authorization_checks_run_before_a_missing_user_is_revealed(helper: AuthHelper) -> None:
    user, _ = make(helper, "user", "me@example.com")
    admin, _ = make(helper, "admin", "admin@example.com")
    assert user.put(f"{USERS}/999999", json={"name": "x"}).status_code == 403  # no existence oracle for non-admins
    assert admin.put(f"{USERS}/999999", json={"name": "x"}).status_code == 404


def test_rank_helper_is_centralised() -> None:
    """One module decides ranks; controllers do not re-implement comparisons."""
    from types import SimpleNamespace as NS

    from fastapi_modular_framework.services.authorization import (
        AuthorizationError,
        authorize_user_update,
        role_rank,
    )

    def person(pk: int, *roles: str) -> NS:
        return NS(id=pk, roles=[NS(name=r) for r in roles])

    assert role_rank(person(1)) == role_rank(person(1, "user")) < role_rank(person(1, "admin")) < role_rank(person(1, "super_admin"))
    assert role_rank(person(1, "editor")) == role_rank(person(1, "user"))  # unknown roles are standard users
    assert role_rank(person(1, "user", "admin")) == role_rank(person(1, "admin"))  # highest role wins
    with pytest.raises(AuthorizationError):
        authorize_user_update(person(1, "admin"), person(2, "super_admin"), {"name"})
    authorize_user_update(person(1, "admin"), person(2, "user"), {"name"})
    authorize_user_update(person(3, "user"), person(3, "user"), {"name", "password"})


# == 2.2 sessions ============================================================================
def signup(app: FastAPI, email: str, password: str = PASSWORD) -> dict:
    client = HTTPTestClient(app)
    assert client.post(f"{AUTH}/register", json={"name": "N", "email": email, "password": password, "confirm_password": password}).status_code == 201
    return sign_in(app, email, password)


def sign_in(app: FastAPI, email: str, password: str = PASSWORD) -> dict:
    response = HTTPTestClient(app).post(f"{AUTH}/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def refresh(app: FastAPI, token: str) -> int:
    return HTTPTestClient(app).post(f"{AUTH}/refresh", json={"refresh_token": token}).status_code


def me(app: FastAPI, access: str) -> int:
    return HTTPTestClient(app).get(f"{AUTH}/me", headers=bearer(access)).status_code


def user_id(app: FastAPI, session: dict) -> int:
    return HTTPTestClient(app).get(f"{AUTH}/me", headers=bearer(session["access_token"])).json()["id"]


def test_password_change_by_super_admin_revokes_refresh_tokens_and_access_tokens(app: FastAPI, helper: AuthHelper) -> None:
    session = signup(app, "victim@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    assert refresh(app, session["refresh_token"]) in (200,)  # sanity: valid before (this rotates it)
    session = sign_in(app, "victim@example.com")
    assert root.put(f"{USERS}/{victim}", json={"password": NEW_PASSWORD}).status_code == 200
    assert refresh(app, session["refresh_token"]) == 401
    assert me(app, session["access_token"]) == 401  # the old access token dies with the old password
    assert HTTPTestClient(app).post(f"{AUTH}/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code == 401
    assert sign_in(app, "victim@example.com", NEW_PASSWORD)["access_token"]


def test_email_change_revokes_refresh_tokens_and_access_tokens(app: FastAPI, helper: AuthHelper) -> None:
    session = signup(app, "victim@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    assert root.put(f"{USERS}/{victim}", json={"email": "moved@example.com"}).status_code == 200
    assert refresh(app, session["refresh_token"]) == 401
    assert me(app, session["access_token"]) == 401
    assert sign_in(app, "moved@example.com")["access_token"]


def test_deactivation_revokes_refresh_tokens_and_blocks_access_tokens(app: FastAPI, helper: AuthHelper) -> None:
    session = signup(app, "victim@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    assert root.put(f"{USERS}/{victim}", json={"is_active": False}).status_code == 200
    assert refresh(app, session["refresh_token"]) == 401
    assert me(app, session["access_token"]) == 401
    with app.state.container.resolve(sessionmaker)() as db:
        rows = db.execute(select(RefreshToken).where(RefreshToken.user_id == victim)).scalars().all()
        assert rows and all(r.revoked_at is not None for r in rows)


def test_a_users_own_password_change_ends_all_of_their_sessions(app: FastAPI) -> None:
    first, second = signup(app, "me@example.com"), None
    second = sign_in(app, "me@example.com")
    me_id = user_id(app, first)
    client = HTTPTestClient(app)
    client.headers.update(bearer(first["access_token"]))
    assert client.put(f"{USERS}/{me_id}", json={"password": NEW_PASSWORD}).status_code == 200
    assert refresh(app, first["refresh_token"]) == 401
    assert refresh(app, second["refresh_token"]) == 401
    assert me(app, second["access_token"]) == 401


def test_harmless_updates_keep_sessions_alive(app: FastAPI, helper: AuthHelper) -> None:
    session = signup(app, "keep@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    assert root.put(f"{USERS}/{victim}", json={"name": "Renamed"}).status_code == 200
    assert root.put(f"{USERS}/{victim}", json={"email": "keep@example.com"}).status_code == 200  # same address: not a change
    assert root.put(f"{USERS}/{victim}", json={"is_active": True}).status_code == 200  # activation is not deactivation
    assert me(app, session["access_token"]) == 200
    assert refresh(app, session["refresh_token"]) == 200


def test_other_users_sessions_are_unaffected_by_a_credential_change(app: FastAPI, helper: AuthHelper) -> None:
    mine, theirs = signup(app, "a@example.com"), signup(app, "b@example.com")
    root, _ = make(helper, "super_admin", "root@example.com")
    assert root.put(f"{USERS}/{user_id(app, mine)}", json={"password": NEW_PASSWORD}).status_code == 200
    assert refresh(app, mine["refresh_token"]) == 401
    assert me(app, theirs["access_token"]) == 200
    assert refresh(app, theirs["refresh_token"]) == 200


def test_legacy_access_tokens_without_a_credential_claim_remain_valid(app: FastAPI, helper: AuthHelper) -> None:
    """Documented behaviour: tokens minted before this release carry no ``cv`` claim and are accepted until they expire
    (at most ACCESS_TOKEN_EXPIRE_MINUTES), even after a password change. Newly issued tokens always carry it."""
    session = signup(app, "legacy@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    legacy = helper.tokens.access(victim)  # signed like production but without the claim
    assert root.put(f"{USERS}/{victim}", json={"password": NEW_PASSWORD}).status_code == 200
    assert me(app, legacy) == 200
    assert me(app, session["access_token"]) == 401


def test_a_tampered_credential_claim_is_rejected(app: FastAPI) -> None:
    import jwt

    session = signup(app, "t@example.com")
    claims = jwt.decode(session["access_token"], options={"verify_signature": False})
    assert "cv" in claims and len(claims["cv"]) >= 16
    forged = jwt.encode({**claims, "cv": "0" * 16}, app.state.settings.JWT_SECRET_KEY.get_secret_value(), algorithm="HS256")
    assert me(app, forged) == 401


def test_credential_claim_does_not_expose_the_hash_or_the_email(app: FastAPI) -> None:
    import jwt

    session = signup(app, "leak@example.com")
    raw = str(jwt.decode(session["access_token"], options={"verify_signature": False}))
    assert "argon2" not in raw and "leak@example.com" not in raw


# -- logout-all --------------------------------------------------------------------------------
def test_logout_all_revokes_every_session_of_the_current_user_only(app: FastAPI) -> None:
    one = signup(app, "me@example.com")
    two, three = sign_in(app, "me@example.com"), sign_in(app, "me@example.com")
    other = signup(app, "other@example.com")
    client = HTTPTestClient(app)
    response = client.post(f"{AUTH}/logout-all", headers=bearer(one["access_token"]))
    assert response.status_code == 200 and response.json()["success"] is True
    assert [refresh(app, s["refresh_token"]) for s in (one, two, three)] == [401, 401, 401]
    assert refresh(app, other["refresh_token"]) == 200
    assert me(app, other["access_token"]) == 200


def test_logout_all_leaves_access_tokens_valid_until_they_expire(app: FastAPI) -> None:
    """Documented trade-off: immediate access-token invalidation here would need a schema change (Phase 3)."""
    session = signup(app, "me@example.com")
    HTTPTestClient(app).post(f"{AUTH}/logout-all", headers=bearer(session["access_token"]))
    assert me(app, session["access_token"]) == 200


def test_logout_all_requires_authentication_and_ignores_a_target_user(app: FastAPI) -> None:
    mine, victim = signup(app, "me@example.com"), signup(app, "victim@example.com")
    client = HTTPTestClient(app)
    assert client.post(f"{AUTH}/logout-all").status_code == 401
    assert client.post(f"{AUTH}/logout-all", json={"user_id": user_id(app, victim)}, headers=bearer(mine["access_token"])).status_code == 200
    assert refresh(app, victim["refresh_token"]) == 200  # someone else's sessions cannot be revoked through this endpoint
    assert refresh(app, mine["refresh_token"]) == 401


def test_logout_all_with_no_sessions_is_not_an_error(app: FastAPI, helper: AuthHelper) -> None:
    client = helper.client("user")  # a token without any stored refresh token
    assert client.post(f"{AUTH}/logout-all").status_code == 200


# -- transactional behaviour -------------------------------------------------------------------
def test_failed_revocation_rolls_the_credential_change_back(app: FastAPI, helper: AuthHelper, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository

    session = signup(app, "atomic@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")

    def broken(self, user_id: int, **kwargs):  # noqa: ANN001
        raise DatabaseOperationError("boom")

    monkeypatch.setattr(RefreshTokenRepository, "revoke_all_for_user", broken)
    assert root.put(f"{USERS}/{victim}", json={"password": NEW_PASSWORD}).status_code == 500
    monkeypatch.undo()

    assert HTTPTestClient(app).post(f"{AUTH}/login", json={"email": "atomic@example.com", "password": NEW_PASSWORD}).status_code == 401
    assert sign_in(app, "atomic@example.com", PASSWORD)["access_token"]  # the old password is intact
    assert refresh(app, session["refresh_token"]) == 200  # and so is the old session


def test_revocation_and_user_update_commit_together(app: FastAPI, helper: AuthHelper, monkeypatch: pytest.MonkeyPatch) -> None:
    """The user row and the revocations are written by a single commit."""
    from sqlalchemy.orm import Session

    session = signup(app, "one-commit@example.com")
    victim = user_id(app, session)
    root, _ = make(helper, "super_admin", "root@example.com")
    commits: list[int] = []
    original = Session.commit

    def counting(self):  # noqa: ANN001
        commits.append(1)
        return original(self)

    monkeypatch.setattr(Session, "commit", counting)
    assert root.put(f"{USERS}/{victim}", json={"password": NEW_PASSWORD}).status_code == 200
    assert len(commits) == 1
