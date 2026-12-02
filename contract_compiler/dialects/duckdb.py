"""DuckDB dialect: the base renderer already uses DuckDB's spellings."""
from .base import Dialect


class DuckDBDialect(Dialect):
    """DuckDB renderer."""
    name = "duckdb"
