"""Dialect registry: name -> renderer."""
from typing import Any

from ..errors import UnknownDialect
from .base import Dialect
from .duckdb import DuckDBDialect
from .postgres import PostgresDialect

DIALECTS: dict[str, Dialect] = {"duckdb": DuckDBDialect(), "postgres": PostgresDialect()}


def get_dialect(name: Any) -> Dialect:
    """Look up a renderer by name, or raise UnknownDialect."""
    found = DIALECTS.get(name) if isinstance(name, str) else None
    if found is None:
        raise UnknownDialect("dialect", f"unknown dialect {name!r} (known: {', '.join(sorted(DIALECTS))})")
    return found
