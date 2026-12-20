"""E-mail address normalisation: one rule, used by schemas, repositories and the bootstrap script."""


def normalize_email(value: str) -> str:
    """``strip()`` then ``lower()``. (Addresses are compared case-insensitively throughout the framework.)"""
    return value.strip().lower()
