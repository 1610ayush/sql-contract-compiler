"""Postgres dialect rules that need no database."""
import json

import pytest

from contract_compiler import compile_sql
from contract_compiler.errors import DuplicateOutputColumn, InvalidOutputName, InvalidSemanticModel

from helpers import assert_refused, mutated


def alias(contract, name, index=0):
    return mutated(contract, lambda c: c["metrics"][index].update({"as": name}))


def test_63_byte_alias_is_accepted(semantic_model, contracts):
    name = "r" * 63
    assert f'AS "{name}"' in compile_sql(semantic_model, alias(contracts["A"], name), "postgres")


def test_64_byte_alias_is_refused_on_postgres_only(semantic_model, contracts):
    contract = alias(contracts["A"], "r" * 64)
    assert_refused(lambda: compile_sql(semantic_model, contract, "postgres"), InvalidOutputName, "dialect",
                   "64 bytes", "truncates", "63")
    compile_sql(semantic_model, contract, "duckdb")  # no limit there


def test_generated_compare_column_counts_too(semantic_model, contracts):
    """A 53-byte alias is fine on its own, but `<alias>_pct_change` is 64 bytes."""
    contract = alias(contracts["B"], "r" * 53)
    assert_refused(lambda: compile_sql(semantic_model, contract, "postgres"), InvalidOutputName, "dialect",
                   "_pct_change'")


def test_hidden_value_column_counts_too(semantic_model, contracts):
    """With outputs = ["delta"] the period columns are not selected, but they are still columns of the base CTE."""
    contract = mutated(alias(contracts["B"], "r" * 59), lambda c: c["compare"].update(outputs=["delta"]))
    assert_refused(lambda: compile_sql(semantic_model, contract, "postgres"), InvalidOutputName, "dialect",
                   "_2025'")


def renamed(doc, old, new):
    """`doc` with every JSON string equal to `old` replaced by `new` (a copy; fixtures are untouched)."""
    return json.loads(json.dumps(doc).replace(json.dumps(old), json.dumps(new)))


def test_long_model_identifier_is_refused(semantic_model, contracts):
    long_table = "t" * 64
    model, contract = renamed(semantic_model, "fact_sales", long_table), renamed(contracts["A"], "fact_sales", long_table)
    assert_refused(lambda: compile_sql(model, contract, "postgres"), InvalidSemanticModel, "semantic_model",
                   repr(long_table))
    compile_sql(model, contract, "duckdb")


def test_case_differing_aliases_are_still_refused(semantic_model, contracts):
    """The duplicate check is case-insensitive on every dialect, the stricter rule."""
    contract = alias(alias(contracts["A"], "Rev", 0), "rev", 1)
    for dialect in ("duckdb", "postgres"):
        with pytest.raises(DuplicateOutputColumn):
            compile_sql(semantic_model, contract, dialect)
