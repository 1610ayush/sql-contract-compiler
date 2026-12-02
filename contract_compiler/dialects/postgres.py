"""Postgres dialect.

Postgres silently truncates identifiers past 63 bytes, so two long names could collapse into one; such names are
refused rather than rendered.
"""
from ..errors import InvalidOutputName, InvalidSemanticModel
from ..ir import ColumnRef, Query
from .base import Dialect

MAX_IDENTIFIER_BYTES = 63  # NAMEDATALEN - 1 in a default Postgres build


class PostgresDialect(Dialect):
    """Postgres renderer; only the identifier length check differs."""
    name = "postgres"

    def render(self, query: Query) -> str:
        _check_identifier_lengths(query)
        return super().render(query)

    def quote(self, identifier: str) -> str:
        """Safety net: `render` already refused long names, so reaching this is a compiler bug."""
        if _too_long(identifier):
            raise AssertionError(f"identifier {identifier!r} is longer than {MAX_IDENTIFIER_BYTES} bytes")
        return super().quote(identifier)


def _too_long(identifier: str) -> bool:
    return len(identifier.encode("utf-8")) > MAX_IDENTIFIER_BYTES


def _check_identifier_lengths(query: Query) -> None:
    """Model names first: a group column's output name is its model column, so the model is what to fix."""
    refs: list[ColumnRef] = [g.column for g in query.group_by] + [a.column for a in query.aggregates]
    refs += [p.column for p in query.where]
    refs += [p.column for a in query.aggregates for p in a.condition]
    model_names = [query.fact]
    for j in query.joins:
        model_names += [j.dataset, j.from_dataset, j.from_column, j.to_column]
    for ref in refs:
        model_names += [ref.dataset, ref.column]
    for name in model_names:
        if _too_long(name):
            raise InvalidSemanticModel("semantic_model", _message(name, "identifier"))

    # Hidden compare value columns are real base columns too.
    output_names = [a.output_name for a in query.aggregates] + [d.output_name for d in query.derived]
    if query.total_flag is not None:
        output_names.append(query.total_flag)
    for name in output_names:
        if _too_long(name):
            raise InvalidOutputName("dialect", _message(name, "output column") +
                                    "; shorten the metric's 'as' (or the compare period)")


def _message(name: str, kind: str) -> str:
    return (f"{kind} {name!r} is {len(name.encode('utf-8'))} bytes; postgres silently truncates identifiers "
            f"longer than {MAX_IDENTIFIER_BYTES} bytes, so the SQL would not mean what it says")
