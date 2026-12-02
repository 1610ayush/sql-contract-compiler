"""Renderer guards no valid contract can reach: hand-built IR must raise, not emit SQL."""
import pytest

from contract_compiler.dialects.duckdb import DuckDBDialect
from contract_compiler.dialects.postgres import PostgresDialect
from contract_compiler.ir import Aggregate, ColumnRef, Derived, GroupColumn, Query

R = DuckDBDialect()
COL = ColumnRef("f", "x")


def _agg(name="m", func="sum", zero=True) -> Aggregate:
    return Aggregate(output_name=name, func=func, column=COL, condition=(), zero_if_no_rows=zero, visible=True)


def _query(**changes) -> Query:
    fields = dict(fact="f", joins=(), where=(), group_by=(), aggregates=(_agg(),), outputs=("m",), order_by=())
    fields.update(changes)
    return Query(**fields)


@pytest.mark.parametrize("value, error", [(float("nan"), ValueError), (None, TypeError), ((1,), TypeError)])
def test_literal_refuses_what_stage_2_refuses(value, error):
    with pytest.raises(error):
        R.literal(value)


def test_unknown_derived_kind():
    q = _query(aggregates=(_agg("a"), _agg("b")), outputs=("r",), derived=(Derived("r", "ratio", "a", "b"),))
    with pytest.raises(ValueError, match="unknown derived column kind 'ratio'"):
        R.render(q)


def test_unknown_aggregate_function():
    with pytest.raises(ValueError, match="unsupported aggregate 'avg'"):
        R.render(_query(aggregates=(_agg(func="avg"),)))


def test_sum_without_the_zero_rule_is_a_plain_sum():
    """The IR flag decides, not the function name: a future non-additive sum renders without the empty-sum CASE."""
    assert 'SUM("f"."x") AS "m"' in R.render(_query(aggregates=(_agg(zero=False),)))


@pytest.mark.parametrize("changes, message", [
    (dict(total_flag="is_total", outputs=("m", "is_total")), "a grand total needs group columns"),
    (dict(outputs=("d",), derived=(Derived("d", "delta", "m", "nope"),)), "reads 'nope'"),
    (dict(outputs=("nope",)), "outer SELECT names 'nope'"),
    (dict(order_by=("nope",)), "ORDER BY names 'nope'"),
])
def test_outer_select_invariant(changes, message):
    with pytest.raises(AssertionError, match=message):
        R.render(_query(**changes))


def test_postgres_quote_safety_net():
    """`render` refuses long names with a named error first; `quote` catching one means that check missed a field."""
    with pytest.raises(AssertionError, match="longer than 63 bytes"):
        PostgresDialect().quote("x" * 64)


def test_group_columns_alone_render():
    q = _query(group_by=(GroupColumn("g", ColumnRef("f", "g")),), outputs=("g", "m"), order_by=("g",))
    assert R.render(q).endswith('ORDER BY "g" ASC NULLS LAST')


def test_boolean_literal_renders_as_sql_keyword():
    """Contracts refuse booleans, but the dialect must still never write Python's `True` into SQL."""
    assert (R.literal(True), R.literal(False), R.literal(1)) == ("TRUE", "FALSE", "1")
