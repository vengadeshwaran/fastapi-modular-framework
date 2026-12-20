"""Naming conventions: PascalCase classes, snake_case modules, safe identifiers."""

from dataclasses import dataclass
import keyword
import re

from fastapi_modular_framework.cli.utils.errors import InvalidNameError

_ALLOWED = re.compile(r"^[A-Za-z][A-Za-z0-9_\- ]*$")
_SPLIT = re.compile(r"[_\-\s]+")
_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")
_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
MAX_NAME_LENGTH = 64


def to_pascal_case(value: str) -> str:
    """``product_category`` / ``product-category`` / ``productCategory`` -> ``ProductCategory``."""
    parts = [p for p in _SPLIT.split(value.strip()) if p]
    # Keep interior capitals (acronyms, existing PascalCase); capitalize the first letter.
    return "".join(p[0].upper() + p[1:] for p in parts)


def to_snake_case(value: str) -> str:
    """``ProductCategory`` -> ``product_category`` (``URLShortener`` -> ``url_shortener``)."""
    pascal = to_pascal_case(value)
    step = _ACRONYM_BOUNDARY.sub(r"\1_\2", pascal)
    return _CAMEL_BOUNDARY.sub(r"\1_\2", step).lower()


def pluralize(snake: str) -> str:
    """Naive English plural of the last word of a snake_case name."""
    if re.search(r"[^aeiou]y$", snake):
        return snake[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", snake):
        return snake + "es"
    return snake + "s"


def strip_suffix(pascal: str, suffix: str) -> str:
    """Remove a trailing component suffix (case-insensitive on the PascalCase name)."""
    if suffix and pascal.lower().endswith(suffix.lower()):
        return pascal[: -len(suffix)]
    return pascal


@dataclass(frozen=True)
class ComponentNames:
    """All name forms derived from one user-supplied name."""

    pascal: str  # Product, ProductCategory
    snake: str  # product, product_category
    plural: str  # products, product_categories
    human: str  # product category

    @classmethod
    def from_pascal(cls, pascal: str) -> "ComponentNames":
        snake = to_snake_case(pascal)
        return cls(
            pascal=pascal,
            snake=snake,
            plural=pluralize(snake),
            human=snake.replace("_", " "),
        )


def parse_component_name(raw: str, suffix: str = "") -> ComponentNames:
    """Validate ``raw`` and return its name forms with ``suffix`` removed.

    Accepts ``Product``, ``product``, ``ProductController``,
    ``product_controller`` and ``product-controller`` alike.
    Rejects path separators, dots, empty names, keywords and digits-first.
    """
    name = raw.strip()
    if not name:
        raise InvalidNameError("Name must not be empty.")
    if any(ch in name for ch in ("/", "\\", ".", "\x00", ":")) or ".." in name:
        raise InvalidNameError(
            f"Invalid name '{raw}': path separators and dots are not allowed."
        )
    if len(name) > MAX_NAME_LENGTH:
        raise InvalidNameError(f"Name is too long (max {MAX_NAME_LENGTH} characters).")
    if not _ALLOWED.match(name):
        raise InvalidNameError(
            f"Invalid name '{raw}': use letters, digits, '_' or '-' and start with a letter."
        )

    pascal = strip_suffix(to_pascal_case(name), suffix)
    if not pascal:
        raise InvalidNameError(
            f"Invalid name '{raw}': give a name before the '{suffix}' suffix."
        )
    full = f"{pascal}{suffix}"
    if not (pascal.isidentifier() and full.isidentifier()):
        raise InvalidNameError(f"'{raw}' is not a valid Python identifier.")
    snake = to_snake_case(pascal)
    if keyword.iskeyword(snake) or keyword.iskeyword(pascal) or keyword.issoftkeyword(snake):
        raise InvalidNameError(f"'{raw}' is a reserved Python keyword.")
    return ComponentNames.from_pascal(pascal)
