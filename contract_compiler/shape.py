"""JSON shape checks shared by the model and contract parsers; keys are checked in sorted order for determinism."""
import re
from typing import Any

from .errors import ContractCompileError

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

ErrorClass = type[ContractCompileError]


def json_type(value: Any) -> str:
    """The JSON name of a value's type, for messages."""
    if value is None:
        return "null"
    if isinstance(value, bool):  # before int: bool subclasses int
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def quote_list(names: Any) -> str:
    """`a, b, c` in sorted order, for error messages."""
    return ", ".join(sorted(names))


def check_object(value: Any, path: str, required: tuple[str, ...], optional: tuple[str, ...],
                 error: ErrorClass) -> dict:
    """Refuse a non-object, unknown keys (they could carry meaning we'd drop) and missing keys."""
    if not isinstance(value, dict):
        raise error(path, f"expected an object, got {json_type(value)}")
    allowed = required + optional
    unknown = sorted((k for k in value if k not in allowed), key=repr)
    if unknown:
        keys = ", ".join(repr(k) for k in unknown)
        raise error(path, f"unknown key{'s' if len(unknown) > 1 else ''} {keys} (allowed: {quote_list(allowed)})")
    missing = sorted(k for k in required if k not in value)
    if missing:
        keys = ", ".join(repr(k) for k in missing)
        raise error(path, f"missing required key{'s' if len(missing) > 1 else ''} {keys}")
    return value


def check_list(value: Any, path: str, error: ErrorClass) -> list:
    if not isinstance(value, list):
        raise error(path, f"expected an array, got {json_type(value)}")
    return value


def check_str(value: Any, path: str, error: ErrorClass) -> str:
    if not isinstance(value, str):
        raise error(path, f"expected a string, got {json_type(value)}")
    return value


def check_identifier(value: Any, path: str, error: ErrorClass) -> str:
    """A string safe to quote as an identifier in every supported dialect."""
    check_str(value, path, error)
    if not IDENTIFIER.fullmatch(value):
        raise error(path, f"{value!r} is not a valid identifier (letters, digits, '_'; not starting with a digit)")
    return value
