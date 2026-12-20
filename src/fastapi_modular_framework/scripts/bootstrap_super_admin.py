"""Secure, idempotent CLI to bootstrap the initial super_admin account."""

import getpass
import os
import sys

from pydantic import EmailStr, TypeAdapter
from sqlalchemy.orm import Session

from fastapi_modular_framework.core.emails import normalize_email
from fastapi_modular_framework.core.password_policy import validate_password
from fastapi_modular_framework.core.security import hash_password
from fastapi_modular_framework.core.config import get_settings
from fastapi_modular_framework.database.session import create_db_engine, create_session_factory
from fastapi_modular_framework.models.user import User
from fastapi_modular_framework.repositories.role_repository import RoleRepository
from fastapi_modular_framework.repositories.user_repository import UserRepository

_EMAIL_ADAPTER = TypeAdapter(EmailStr)


def bootstrap_super_admin(
    db: Session,
    *,
    name: str,
    email: str,
    password: str,
) -> User:
    """Idempotently create or promote a super_admin user in one transaction."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Super admin name cannot be empty.")

    validated_email = normalize_email(str(_EMAIL_ADAPTER.validate_python(normalize_email(email))))
    validate_password(password)  # the shared policy: >= 10 characters, no composition rules

    user_repo = UserRepository(db)
    role_repo = RoleRepository(db)

    try:
        user = user_repo.get_by_email(validated_email)
        if user is None:
            user = user_repo.create(
                name=clean_name,
                email=validated_email,
                password_hash=hash_password(password),
                is_active=True,
                commit=False,
            )

        super_admin_role = role_repo.get_or_create(
            name="super_admin",
            description="Full system administrator",
            commit=False,
        )
        role_repo.assign_role_to_user(
            user_id=user.id,
            role_id=super_admin_role.id,
            commit=False,
        )
        db.commit()
        db.refresh(user)
        return user
    except Exception:
        db.rollback()
        raise


def main() -> int:
    """CLI entrypoint reading credentials from env vars or interactive prompts."""
    name = os.getenv("BOOTSTRAP_SUPER_ADMIN_NAME") or input("Super Admin Name: ")
    email = os.getenv("BOOTSTRAP_SUPER_ADMIN_EMAIL") or input("Super Admin Email: ")
    password = os.getenv("BOOTSTRAP_SUPER_ADMIN_PASSWORD") or getpass.getpass(
        "Super Admin Password: "
    )

    engine = create_db_engine(get_settings())
    try:
        with create_session_factory(engine)() as db:
            user = bootstrap_super_admin(
                db,
                name=name,
                email=email,
                password=password,
            )
            print(f"Super admin ready: id={user.id}, email={user.email}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
