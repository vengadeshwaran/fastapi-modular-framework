"""Repository layer for {{ name }} database operations."""

from sqlalchemy.orm import Session


class {{ class_name }}:
    """Encapsulates all SQLAlchemy queries and transactions for {{ name }}."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # TODO: add queries once the {{ name }} model exists
    # (run ``python manage.py make:model {{ name }}``).
