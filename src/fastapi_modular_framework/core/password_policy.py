"""The one password policy, shared by registration, admin creation, updates and the bootstrap script.

* at least ``PASSWORD_MIN_LENGTH`` characters (length, not composition, is what resists guessing);
* no mandatory upper/lower/digit/symbol rules;
* not blank, and at most ``PASSWORD_MAX_LENGTH`` characters (bounds the cost of hashing a hostile input).

Only *new* passwords are checked. Login never applies it, so existing users with shorter passwords can still sign in.
"""

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 255


def validate_password(value: str) -> str:
    """Return ``value`` unchanged when it satisfies the policy, otherwise raise ``ValueError`` (message: no input echoed)."""
    if not isinstance(value, str):
        raise ValueError("Password must be a string.")
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters long.")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters long.")
    if not value.strip():
        raise ValueError("Password must not consist only of whitespace.")
    return value
