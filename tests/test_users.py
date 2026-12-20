"""Automated tests for database connectivity, RBAC-protected User CRUD, and validation."""

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from fastapi_modular_framework.core.config import settings
from fastapi_modular_framework.core.security import create_access_token, hash_password, verify_password
from fastapi_modular_framework.database.base import Base
from fastapi_modular_framework.database.session import get_db
from fastapi_modular_framework.main import app
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import DuplicateEmailError, UserRepository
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
def setup_test_database() -> Generator[None, None, None]:
    """Create fresh tables, seed default roles, and tear down after each test."""
    Base.metadata.create_all(bind=test_engine)
    with TestingSessionLocal() as db:
        RoleService(RoleRepository(db)).ensure_default_roles()
    app.dependency_overrides[get_db] = override_get_db
    yield
    app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=test_engine)


client = TestClient(app)
USERS_URL = f"{settings.API_PREFIX}/users"


def _create_db_user_with_role(
    *,
    name: str,
    email: str,
    role_name: str,
    password: str = "StrongPass1",
) -> tuple[User, dict[str, str]]:
    """Create a user with the given role in test DB and return (user, auth_headers)."""
    with TestingSessionLocal() as db:
        user = UserRepository(db).create(
            name=name,
            email=email,
            password_hash=hash_password(password),
            is_active=True,
        )
        role_repo = RoleRepository(db)
        role = role_repo.get_or_create(role_name)
        role_repo.assign_role_to_user(user_id=user.id, role_id=role.id)
        db.refresh(user)
        token = create_access_token(subject=user.id)
        return user, {"Authorization": f"Bearer {token}"}


def _create_sample_user(
    headers: dict[str, str],
    name: str = "Alice",
    email: str = "alice@example.com",
    password: str = "secret12345",
) -> dict:
    """Helper to create a user via the admin-protected API."""
    response = client.post(
        USERS_URL,
        json={"name": name, "email": email, "password": password},
        headers=headers,
    )
    assert response.status_code == 201
    return response.json()


# ---------------------------------------------------------------------------
# Password Security Tests
# ---------------------------------------------------------------------------


def test_password_hashing_and_verification() -> None:
    """hash_password produces Argon2id hashes verified by verify_password."""
    raw = "StrongPassword!123"
    hashed = hash_password(raw)

    assert hashed != raw
    assert hashed.startswith("$argon2id$")
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_different_hashes_for_same_password() -> None:
    """Hashing the same password twice yields distinct salted hashes."""
    raw = "SamePassword!123"
    hash_one = hash_password(raw)
    hash_two = hash_password(raw)

    assert hash_one != hash_two
    assert verify_password(raw, hash_one) is True
    assert verify_password(raw, hash_two) is True


def test_plaintext_password_not_stored_in_database() -> None:
    """Stored user record must contain an Argon2id hash, never plaintext."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-sec@example.com",
        role_name="super_admin",
    )
    raw_password = "MySecretPassword99"
    created = _create_sample_user(
        admin_headers,
        name="Security Check",
        email="sec@example.com",
        password=raw_password,
    )

    with TestingSessionLocal() as db:
        user = db.execute(
            select(User).where(User.id == created["id"])
        ).scalar_one()
        assert user.password_hash != raw_password
        assert user.password_hash.startswith("$argon2id$")
        assert verify_password(raw_password, user.password_hash) is True


def test_password_and_password_hash_never_in_api_responses() -> None:
    """Neither password nor password_hash may appear in any User API response."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-resp@example.com",
        role_name="super_admin",
    )
    created = _create_sample_user(
        admin_headers,
        name="Eve",
        email="eve@example.com",
        password="supersecretpassword",
    )
    for forbidden in ("password", "password_hash"):
        assert forbidden not in created

    list_data = client.get(USERS_URL, headers=admin_headers).json()
    for item in list_data:
        assert "password" not in item
        assert "password_hash" not in item

    detail_data = client.get(
        f"{USERS_URL}/{created['id']}",
        headers=admin_headers,
    ).json()
    assert "password" not in detail_data
    assert "password_hash" not in detail_data

    update_data = client.put(
        f"{USERS_URL}/{created['id']}",
        json={"name": "Eve Updated", "password": "newpassword123"},
        headers=admin_headers,
    ).json()
    assert "password" not in update_data
    assert "password_hash" not in update_data


# ---------------------------------------------------------------------------
# User CRUD & RBAC Authorization Tests
# ---------------------------------------------------------------------------


def test_unauthenticated_user_crud_access_returns_401() -> None:
    """All /users endpoints require authentication and return 401 without token."""
    assert client.post(
        USERS_URL,
        json={"name": "X", "email": "x@example.com", "password": "password123"},
    ).status_code == 401
    assert client.get(USERS_URL).status_code == 401
    assert client.get(f"{USERS_URL}/1").status_code == 401
    assert client.put(f"{USERS_URL}/1", json={"name": "X"}).status_code == 401
    assert client.delete(f"{USERS_URL}/1").status_code == 401


def test_regular_user_own_profile_vs_other_user_and_privilege_escalation() -> None:
    """Regular users can view/update own profile, cannot access others or is_active."""
    user_a, headers_a = _create_db_user_with_role(
        name="User A",
        email="usera@example.com",
        role_name="user",
    )
    user_b, _ = _create_db_user_with_role(
        name="User B",
        email="userb@example.com",
        role_name="user",
    )

    # Regular user cannot list all users
    assert client.get(USERS_URL, headers=headers_a).status_code == 403

    # Regular user can view own profile, but not another user's profile
    assert client.get(f"{USERS_URL}/{user_a.id}", headers=headers_a).status_code == 200
    assert client.get(f"{USERS_URL}/{user_b.id}", headers=headers_a).status_code == 403

    # Regular user can update own name, but not another user
    own_update = client.put(
        f"{USERS_URL}/{user_a.id}",
        json={"name": "User A Updated"},
        headers=headers_a,
    )
    assert own_update.status_code == 200
    assert own_update.json()["name"] == "User A Updated"

    assert (
        client.put(
            f"{USERS_URL}/{user_b.id}",
            json={"name": "Hacked"},
            headers=headers_a,
        ).status_code
        == 403
    )

    # Regular user cannot modify privileged is_active flag on own account
    assert (
        client.put(
            f"{USERS_URL}/{user_a.id}",
            json={"is_active": False},
            headers=headers_a,
        ).status_code
        == 403
    )

    # Regular user cannot delete users
    assert client.delete(f"{USERS_URL}/{user_a.id}", headers=headers_a).status_code == 403


def test_admin_accessing_user_management_and_delete_requires_super_admin() -> None:
    """Admin can list/get/update users, while DELETE requires super_admin."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin@example.com",
        role_name="admin",
    )
    _, super_headers = _create_db_user_with_role(
        name="SuperAdmin",
        email="super@example.com",
        role_name="super_admin",
    )
    target, _ = _create_db_user_with_role(
        name="Target",
        email="target@example.com",
        role_name="user",
    )

    assert client.get(USERS_URL, headers=admin_headers).status_code == 200
    assert client.get(f"{USERS_URL}/{target.id}", headers=admin_headers).status_code == 200
    # STEP 9 Phase 2 (SEC-01): only a super_admin may change another user's active status; an admin may not.
    assert (
        client.put(
            f"{USERS_URL}/{target.id}",
            json={"is_active": False},
            headers=admin_headers,
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"{USERS_URL}/{target.id}",
            json={"is_active": False},
            headers=super_headers,
        ).status_code
        == 200
    )

    # Admin cannot delete; super_admin can delete
    assert client.delete(f"{USERS_URL}/{target.id}", headers=admin_headers).status_code == 403
    assert client.delete(f"{USERS_URL}/{target.id}", headers=super_headers).status_code == 200


def test_create_user() -> None:
    """POST /api/v1/users creates a user and returns 201 for admin."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-create@example.com",
        role_name="admin",
    )
    response = client.post(
        USERS_URL,
        json={
            "name": "Venki",
            "email": "venki@example.com",
            "password": "password123",
        },
        headers=admin_headers,
    )

    assert response.status_code == 201
    data = response.json()
    assert data["name"] == "Venki"
    assert data["email"] == "venki@example.com"
    assert data["is_active"] is True
    assert "created_at" in data
    assert "updated_at" in data


def test_get_user_and_get_all_users() -> None:
    """GET /api/v1/users and GET /api/v1/users/{id} return stored users."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-list@example.com",
        role_name="admin",
    )
    user_one = _create_sample_user(admin_headers, name="Bob", email="bob@example.com")
    _create_sample_user(admin_headers, name="Carol", email="carol@example.com")

    list_response = client.get(USERS_URL, headers=admin_headers)
    assert list_response.status_code == 200
    assert len(list_response.json()) == 3

    detail_response = client.get(
        f"{USERS_URL}/{user_one['id']}",
        headers=admin_headers,
    )
    assert detail_response.status_code == 200
    assert detail_response.json()["email"] == "bob@example.com"


def test_update_user() -> None:
    """PUT /api/v1/users/{id} updates partial fields and hashes new password."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-upd@example.com",
        role_name="super_admin",  # STEP 9 Phase 2: changing another user's password/active status needs super_admin
    )
    created = _create_sample_user(
        admin_headers,
        name="Charlie",
        email="charlie@example.com",
        password="oldpassword1",
    )

    response = client.put(
        f"{USERS_URL}/{created['id']}",
        json={
            "name": "Charles",
            "password": "newpassword2",
            "is_active": False,
        },
        headers=admin_headers,
    )

    assert response.status_code == 200
    updated = response.json()
    assert updated["name"] == "Charles"
    assert updated["email"] == "charlie@example.com"
    assert updated["is_active"] is False

    with TestingSessionLocal() as db:
        db_user = db.execute(
            select(User).where(User.id == created["id"])
        ).scalar_one()
        assert verify_password("newpassword2", db_user.password_hash) is True


def test_delete_user() -> None:
    """DELETE /api/v1/users/{id} removes the user when called by super_admin."""
    _, super_headers = _create_db_user_with_role(
        name="SuperAdmin",
        email="super-del@example.com",
        role_name="super_admin",
    )
    created = _create_sample_user(super_headers, name="Dana", email="dana@example.com")

    delete_response = client.delete(
        f"{USERS_URL}/{created['id']}",
        headers=super_headers,
    )
    assert delete_response.status_code == 200
    assert delete_response.json() == {
        "success": True,
        "message": "User deleted successfully",
    }

    assert (
        client.get(
            f"{USERS_URL}/{created['id']}",
            headers=super_headers,
        ).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# Validation Tests
# ---------------------------------------------------------------------------


def test_invalid_email_rejected() -> None:
    """Invalid email format returns 422 on create and update."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-val@example.com",
        role_name="admin",
    )
    create_resp = client.post(
        USERS_URL,
        json={"name": "Bad Email", "email": "not-an-email", "password": "password123"},
        headers=admin_headers,
    )
    assert create_resp.status_code == 422

    created = _create_sample_user(admin_headers, email="valid@example.com")
    update_resp = client.put(
        f"{USERS_URL}/{created['id']}",
        json={"email": "invalid-email"},
        headers=admin_headers,
    )
    assert update_resp.status_code == 422


def test_empty_name_rejected() -> None:
    """Empty or whitespace-only names return 422 on create and update."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-name@example.com",
        role_name="admin",
    )
    create_resp = client.post(
        USERS_URL,
        json={"name": "   ", "email": "blank@example.com", "password": "password123"},
        headers=admin_headers,
    )
    assert create_resp.status_code == 422

    created = _create_sample_user(admin_headers, email="nonblank@example.com")
    update_resp = client.put(
        f"{USERS_URL}/{created['id']}",
        json={"name": "   "},
        headers=admin_headers,
    )
    assert update_resp.status_code == 422


@pytest.mark.parametrize(
    "payload",
    [
        {"name": None},
        {"email": None},
        {"is_active": None},
        {"password": None},
    ],
)
def test_explicit_null_update_rejected(payload: dict) -> None:
    """Explicit null values in UserUpdate must return 422."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-null@example.com",
        role_name="admin",
    )
    created = _create_sample_user(admin_headers, email="nullcheck@example.com")
    response = client.put(
        f"{USERS_URL}/{created['id']}",
        json=payload,
        headers=admin_headers,
    )
    assert response.status_code == 422


def test_empty_update_request_rejected() -> None:
    """Empty JSON body {} in UserUpdate must return 422."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-empty@example.com",
        role_name="admin",
    )
    created = _create_sample_user(admin_headers, email="emptyupd@example.com")
    response = client.put(
        f"{USERS_URL}/{created['id']}",
        json={},
        headers=admin_headers,
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Database & Transaction Rollback Tests
# ---------------------------------------------------------------------------


def test_database_connection() -> None:
    """Isolated test database engine executes SELECT 1."""
    with test_engine.connect() as connection:
        result = connection.execute(text("SELECT 1")).scalar_one()
    assert result == 1


def test_duplicate_email_returns_409() -> None:
    """Duplicate email on create or update returns 409 Conflict."""
    _, admin_headers = _create_db_user_with_role(
        name="Admin",
        email="admin-dup@example.com",
        role_name="admin",
    )
    _create_sample_user(admin_headers, email="dup@example.com")
    dup_create = client.post(
        USERS_URL,
        json={"name": "Second", "email": "dup@example.com", "password": "password123"},
        headers=admin_headers,
    )
    assert dup_create.status_code == 409

    other = _create_sample_user(admin_headers, name="Other", email="other@example.com")
    _, super_headers = _create_db_user_with_role(
        name="Super",
        email="super-dup@example.com",
        role_name="super_admin",  # STEP 9 Phase 2: only a super_admin may change another user's e-mail
    )
    dup_update = client.put(
        f"{USERS_URL}/{other['id']}",
        json={"email": "dup@example.com"},
        headers=super_headers,
    )
    assert dup_update.status_code == 409


def test_repository_integrity_error_rolls_back_session() -> None:
    """IntegrityError rolls back cleanly so the session stays usable."""
    with TestingSessionLocal() as db:
        repo = UserRepository(db)
        repo.create(
            name="First",
            email="race@example.com",
            password_hash=hash_password("password123"),
        )

        with pytest.raises(DuplicateEmailError):
            repo.create(
                name="Concurrent",
                email="race@example.com",
                password_hash=hash_password("password123"),
            )

        fetched = repo.get_by_email("race@example.com")
        assert fetched is not None
        assert fetched.name == "First"


def test_invalid_user_id_returns_404() -> None:
    """GET, PUT, and DELETE on a non-existent user ID return 404."""
    _, super_headers = _create_db_user_with_role(
        name="SuperAdmin",
        email="super-404@example.com",
        role_name="super_admin",
    )
    assert client.get(f"{USERS_URL}/9999", headers=super_headers).status_code == 404
    assert (
        client.put(
            f"{USERS_URL}/9999",
            json={"name": "Ghost"},
            headers=super_headers,
        ).status_code
        == 404
    )
    assert client.delete(f"{USERS_URL}/9999", headers=super_headers).status_code == 404
