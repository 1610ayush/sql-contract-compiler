"""Small helpers for the error tests: mutate a copy of a spec input, then assert the error class AND the path."""
import copy
from typing import Any, Callable

import pytest


def mutated(base: dict, change: Callable[[dict], Any]) -> dict:
    """A deep copy of `base` with `change` applied, so the shared spec fixtures are never modified."""
    doc = copy.deepcopy(base)
    change(doc)
    return doc


def assert_refused(func: Callable[[], Any], error: type, path: str, *fragments: str) -> None:
    """`func()` raises exactly `error`, its message starts with the offending path, and mentions each fragment."""
    with pytest.raises(error) as info:
        func()
    assert type(info.value) is error
    message = str(info.value)
    assert info.value.path == path, message
    assert message.startswith(f"{path}: "), message
    for fragment in fragments:
        assert fragment in message, message
