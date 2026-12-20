"""Repository layer for RefreshToken database operations."""

from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi_modular_framework.models.refresh_token import RefreshToken
from fastapi_modular_framework.repositories.exceptions import DatabaseOperationError


class RefreshTokenRepository:
    """Encapsulates SQLAlchemy queries for hashed refresh tokens."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self,
        *,
        user_id: int,
        token_jti: str,
        token_hash: str,
        expires_at: datetime,
        commit: bool = True,
    ) -> RefreshToken:
        """Persist a hashed refresh token record."""
        record = RefreshToken(
            user_id=user_id,
            token_jti=token_jti,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        try:
            self.db.add(record)
            if commit:
                self.db.commit()
                self.db.refresh(record)
            else:
                self.db.flush()
            return record
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to persist refresh token.") from exc

    def get_by_token_hash(
        self,
        token_hash: str,
        *,
        for_update: bool = False,
    ) -> RefreshToken | None:
        """Fetch a refresh token record by hash, locking row on supported DBs."""
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        if for_update:
            bind = self.db.get_bind()
            if bind.dialect.name != "sqlite":
                stmt = stmt.with_for_update()
        return self.db.execute(stmt).scalar_one_or_none()

    def revoke_if_active(
        self,
        token_id: int,
        *,
        commit: bool = True,
    ) -> bool:
        """Atomically revoke a token only if it has not already been revoked."""
        now = datetime.now(timezone.utc)
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.id == token_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        try:
            result = self.db.execute(stmt)
            if commit:
                self.db.commit()
            else:
                self.db.flush()
            return (result.rowcount or 0) == 1
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to revoke refresh token.") from exc

    def revoke(self, token_record: RefreshToken) -> None:
        """Mark a single refresh token record as revoked."""
        token_record.revoked_at = datetime.now(timezone.utc)
        try:
            self.db.commit()
            self.db.refresh(token_record)
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError("Failed to revoke refresh token.") from exc

    def revoke_all_for_user(self, user_id: int, *, commit: bool = True) -> int:
        """Revoke all active refresh tokens belonging to a user; returns how many were revoked.

        ``commit=False`` only flushes, so the caller can make the revocation part of a larger transaction.
        """
        now = datetime.now(timezone.utc)
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        try:
            result = self.db.execute(stmt)
            if commit:
                self.db.commit()
            else:
                self.db.flush()
            return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            self.db.rollback()
            raise DatabaseOperationError(
                "Failed to revoke user refresh tokens."
            ) from exc
