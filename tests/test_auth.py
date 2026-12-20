"""Automated tests for authentication, JWT rotation, and RBAC authorization."""

from collections.abc import Generator
from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from fastapi_modular_framework.core.config import settings
from fastapi_modular_framework.core.security import (
    create_access_token,
    hash_token,
    verify_password,
)
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.main import app
from fastapi_modular_framework.models.refresh_token import RefreshToken
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.services.role_service import RoleService

TEST_DATABASE_URL = "sqlite:///:memory:"

test_engine = create_engine(
    TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def override_get_db() -> Generator[Session, None, None]:
    """Yield an isolated test database session."""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def setup_auth_test_database() -> Generator[None, None, None]:
    """Create fresh tables, seed default roles, and tear down after each test."""
    Base.metadata.create_all(bind=test_engine)
    with TestingSessionLocal() as db:
        RoleService(RoleRepository(db)).ensure_default_roles()
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)


client = TestClient(app)

AUTH_URL = f"{settings.API_PREFIX}/auth"
ROLES_URL = f"{settings.API_PREFIX}/roles"


def _register_user(
    name: str = "Alice",
    email: str = "alice@example.com",
    password: str = "StrongPass1",
) -> dict:
    """Register a user via /auth/register and return JSON."""
    response = client.post(
        f"{AUTH_URL}/register",
        json={
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
    )
    assert response.status_code == 201
    return response.json()


def _login_user(
    email: str = "alice@example.com",
    password: str = "StrongPass1",
) -> dict:
    """Log in via /auth/login and return TokenResponse JSON."""
    response = client.post(
        f"{AUTH_URL}/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200
    return response.json()


def _assign_role(user_id: int, role_name: str) -> None:
    """Assign a role directly in the isolated test DB."""
    with TestingSessionLocal() as db:
        role_repo = RoleRepository(db)
        role = role_repo.get_or_create(role_name)
        role_repo.assign_role_to_user(user_id=user_id, role_id=role.id)


# ---------------------------------------------------------------------------
# Registration & Password Security Tests
# ---------------------------------------------------------------------------


def test_register_user_hashes_password_and_excludes_sensitive_fields() -> None:
    """POST /auth/register creates user with default 'user' role and Argon2id hash."""
    data = _register_user(
        name="Venki",
        email="venki@example.com",
        password="StrongPass1",
    )

    assert data["email"] == "venki@example.com"
    assert data["roles"] == ["user"]
    assert "password" not in data
    assert "password_hash" not in data

    with TestingSessionLocal() as db:
        db_user = db.execute(
            select(User).where(User.id == data["id"])
        ).scalar_one()
        assert db_user.password_hash != "StrongPass1"
        assert db_user.password_hash.startswith("$argon2id$")
        assert verify_password("StrongPass1", db_user.password_hash) is True


def test_register_duplicate_email_returns_409() -> None:
    """Registering with an already-used email returns 409 Conflict."""
    _register_user(email="dup@example.com")
    resp = client.post(
        f"{AUTH_URL}/register",
        json={
            "name": "Other",
            "email": "dup@example.com",
            "password": "StrongPass1",
            "confirm_password": "StrongPass1",
        },
    )
    assert resp.status_code == 409


def test_register_invalid_email_returns_422() -> None:
    """Invalid email format returns 422."""
    resp = client.post(
        f"{AUTH_URL}/register",
        json={
            "name": "BadEmail",
            "email": "not-an-email",
            "password": "StrongPass1",
            "confirm_password": "StrongPass1",
        },
    )
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "weak_pw",
    [
        "short1A",
        "abcdefghi",  # 9 characters: one short of the minimum
        "123456789",
        "            ",  # long enough but blank
    ],
)
def test_register_weak_password_returns_422(weak_pw: str) -> None:
    """Passwords failing the policy (STEP 9 Phase 2: >= 10 characters, no composition rules) return 422.

    The former cases ``alllowercase1``, ``ALLUPPERCASE1`` and ``NoDigitsHere`` were rejected only by the old
    upper/lower/digit rule, which the approved policy removes; they are accepted now (see test_phase2_passwords.py).
    """
    resp = client.post(
        f"{AUTH_URL}/register",
        json={
            "name": "Weak",
            "email": "weak@example.com",
            "password": weak_pw,
            "confirm_password": weak_pw,
        },
    )
    assert resp.status_code == 422


def test_register_password_confirmation_mismatch_returns_422() -> None:
    """Mismatched password and confirm_password returns 422."""
    resp = client.post(
        f"{AUTH_URL}/register",
        json={
            "name": "Mismatch",
            "email": "mismatch@example.com",
            "password": "StrongPass1",
            "confirm_password": "DifferentPass1",
        },
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Login, JWT & Refresh Token Rotation Tests
# ---------------------------------------------------------------------------


def test_login_success_and_raw_refresh_token_not_stored() -> None:
    """POST /auth/login returns tokens and stores only SHA-256 hash in DB."""
    user = _register_user(email="login@example.com", password="StrongPass1")
    tokens = _login_user(email="login@example.com", password="StrongPass1")

    assert tokens["token_type"] == "bearer"
    assert tokens["access_token"]
    assert tokens["refresh_token"]

    with TestingSessionLocal() as db:
        record = db.execute(
            select(RefreshToken).where(RefreshToken.user_id == user["id"])
        ).scalar_one()
        assert record.token_hash != tokens["refresh_token"]
        assert record.token_hash == hash_token(tokens["refresh_token"])
        assert record.revoked_at is None


def test_invalid_login_returns_generic_401() -> None:
    """Wrong password and unknown email both return generic 401 message."""
    _register_user(email="real@example.com", password="StrongPass1")

    wrong_pw = client.post(
        f"{AUTH_URL}/login",
        json={"email": "real@example.com", "password": "WrongPassword1"},
    )
    unknown_email = client.post(
        f"{AUTH_URL}/login",
        json={"email": "ghost@example.com", "password": "StrongPass1"},
    )

    assert wrong_pw.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_pw.json()["detail"] == unknown_email.json()["detail"]


def test_access_token_validation_on_me_endpoint() -> None:
    """GET /auth/me validates Bearer access token and returns user profile."""
    _register_user(name="MeUser", email="me@example.com", password="StrongPass1")
    tokens = _login_user(email="me@example.com", password="StrongPass1")

    resp = client.get(
        f"{AUTH_URL}/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["email"] == "me@example.com"
    assert body["roles"] == ["user"]
    assert "password_hash" not in body


def test_expired_access_token_rejected() -> None:
    """Expired access token returns 401 Unauthorized."""
    user = _register_user(email="expired@example.com")
    expired = create_access_token(
        subject=user["id"],
        expires_delta=timedelta(seconds=-10),
    )

    resp = client.get(
        f"{AUTH_URL}/me",
        headers={"Authorization": f"Bearer {expired}"},
    )
    assert resp.status_code == 401


def test_refresh_token_rejected_as_access_token() -> None:
    """Using a refresh token where an access token is expected returns 401."""
    _register_user(email="wrongtype@example.com")
    tokens = _login_user(email="wrongtype@example.com")

    resp = client.get(
        f"{AUTH_URL}/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert resp.status_code == 401


def test_refresh_token_rotation_and_revoked_token_rejection() -> None:
    """POST /auth/refresh rotates tokens and rejects reuse of old refresh token."""
    _register_user(email="rotate@example.com")
    initial = _login_user(email="rotate@example.com")

    rotated_resp = client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": initial["refresh_token"]},
    )
    assert rotated_resp.status_code == 200
    rotated = rotated_resp.json()
    assert rotated["refresh_token"] != initial["refresh_token"]

    # Reusing the old (revoked) refresh token must be rejected
    reuse_resp = client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": initial["refresh_token"]},
    )
    assert reuse_resp.status_code == 401


def test_logout_revokes_refresh_token() -> None:
    """POST /auth/logout revokes the refresh token so it cannot be refreshed."""
    _register_user(email="logout@example.com")
    tokens = _login_user(email="logout@example.com")

    logout_resp = client.post(
        f"{AUTH_URL}/logout",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert logout_resp.status_code == 200
    assert logout_resp.json() == {
        "success": True,
        "message": "Successfully logged out",
    }

    refresh_after_logout = client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refresh_after_logout.status_code == 401


# ---------------------------------------------------------------------------
# Authorization & RBAC Tests
# ---------------------------------------------------------------------------


def test_unauthenticated_requests_return_401() -> None:
    """Protected endpoints without Bearer token return 401."""
    assert client.get(f"{AUTH_URL}/me").status_code == 401
    assert client.get(ROLES_URL).status_code == 401


def test_inactive_user_rejected() -> None:
    """Inactive users are rejected on login and authenticated endpoints."""
    user = _register_user(email="inactive@example.com")
    tokens = _login_user(email="inactive@example.com")

    with TestingSessionLocal() as db:
        db_user = db.execute(
            select(User).where(User.id == user["id"])
        ).scalar_one()
        db_user.is_active = False
        db.commit()

    me_resp = client.get(
        f"{AUTH_URL}/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me_resp.status_code == 401

    login_resp = client.post(
        f"{AUTH_URL}/login",
        json={"email": "inactive@example.com", "password": "StrongPass1"},
    )
    assert login_resp.status_code == 401


def test_rbac_admin_succeeds_and_standard_user_gets_403() -> None:
    """Standard user gets 403 on admin-only route; admin gets 200."""
    standard = _register_user(email="std@example.com")
    std_tokens = _login_user(email="std@example.com")

    forbidden = client.get(
        ROLES_URL,
        headers={"Authorization": f"Bearer {std_tokens['access_token']}"},
    )
    assert forbidden.status_code == 403

    _assign_role(standard["id"], "admin")
    allowed = client.get(
        ROLES_URL,
        headers={"Authorization": f"Bearer {std_tokens['access_token']}"},
    )
    assert allowed.status_code == 200
    role_names = {r["name"] for r in allowed.json()}
    assert {"super_admin", "admin", "manager", "user"}.issubset(role_names)


def test_multiple_roles_and_prevent_self_role_escalation() -> None:
    """Users can hold multiple roles and cannot escalate their own role."""
    user = _register_user(email="multi@example.com")
    _assign_role(user["id"], "manager")
    tokens = _login_user(email="multi@example.com")

    me_resp = client.get(
        f"{AUTH_URL}/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert set(me_resp.json()["roles"]) == {"user", "manager"}

    # Non-super_admin cannot assign super_admin to themselves
    escalate_resp = client.post(
        f"{ROLES_URL}/users/{user['id']}",
        json={"role_name": "super_admin"},
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert escalate_resp.status_code == 403


# ---------------------------------------------------------------------------
# Bootstrap, Transaction Atomicity, Production Config & Concurrency Tests
# ---------------------------------------------------------------------------


def test_super_admin_bootstrap_and_idempotency() -> None:
    """bootstrap_super_admin creates super_admin once and is idempotent."""
    from fastapi_modular_framework.scripts.bootstrap_super_admin import bootstrap_super_admin

    with TestingSessionLocal() as db:
        first = bootstrap_super_admin(
            db,
            name="Root Admin",
            email="root@example.com",
            password="RootPassword1",
        )
        assert first.email == "root@example.com"
        assert verify_password("RootPassword1", first.password_hash) is True
        assert [r.name for r in first.roles] == ["super_admin"]

        # Duplicate bootstrap execution must not fail or duplicate user/role
        second = bootstrap_super_admin(
            db,
            name="Root Admin",
            email="root@example.com",
            password="RootPassword1",
        )
        assert second.id == first.id
        assert [r.name for r in second.roles] == ["super_admin"]

        all_users = db.execute(select(User)).scalars().all()
        assert len(all_users) == 1


def test_registration_transaction_rollback_on_role_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If role assignment fails during registration, user creation rolls back."""
    def _boom(*args, **kwargs) -> None:
        raise RuntimeError("Simulated role assignment failure")

    monkeypatch.setattr(RoleRepository, "assign_role_to_user", _boom)

    with pytest.raises(RuntimeError, match="Simulated role assignment failure"):
        client.post(
            f"{AUTH_URL}/register",
            json={
                "name": "Rollback User",
                "email": "rollback@example.com",
                "password": "StrongPass1",
                "confirm_password": "StrongPass1",
            },
        )

    with TestingSessionLocal() as db:
        user = db.execute(
            select(User).where(User.email == "rollback@example.com")
        ).scalar_one_or_none()
        assert user is None


def test_production_jwt_secret_validation() -> None:
    """Production environment rejects insecure/default JWT_SECRET_KEY values."""
    from pydantic import SecretStr, ValidationError

    from fastapi_modular_framework.core.config import Settings

    with pytest.raises(ValidationError, match="Insecure default JWT_SECRET_KEY"):
        Settings(
            ENVIRONMENT="production",
            JWT_SECRET_KEY=SecretStr("dev-only-change-this-secret-key-at-least-32-chars"),
        )

    prod_settings = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        DATABASE_PASSWORD=SecretStr("a-real-database-password"),
        JWT_SECRET_KEY=SecretStr("9f8e7d6c5b4a3928172635445362718099aabbccddeeff"),
    )
    assert prod_settings.ENVIRONMENT == "production"


def test_concurrent_refresh_token_reuse_rejected() -> None:
    """If a refresh token is revoked concurrently, the losing request gets 401."""
    from fastapi_modular_framework.repositories.refresh_token_repository import RefreshTokenRepository
    from fastapi_modular_framework.repositories.user_repository import UserRepository
    from fastapi_modular_framework.services.auth_service import AuthService, RevokedTokenError

    _register_user(email="concurrent@example.com")
    tokens = _login_user(email="concurrent@example.com")

    # Simulate two concurrent requests racing with the same refresh token:
    # Request 1 succeeds; Request 2 arrives with the same token and must fail.
    resp1 = client.post(
        f"{AUTH_URL}/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert resp1.status_code == 200

    with TestingSessionLocal() as db:
        service = AuthService(
            user_repository=UserRepository(db),
            role_repository=RoleRepository(db),
            refresh_token_repository=RefreshTokenRepository(db),
        )
        with pytest.raises(RevokedTokenError):
            service.refresh(tokens["refresh_token"])
