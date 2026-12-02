"""Adversarial contracts and models: each gives a named refusal with its path, or SQL verified on DuckDB."""
import copy
import json
import time

import pytest

from contract_compiler import build_model_index, compile_sql, compile_with_index
from contract_compiler.errors import (AmbiguousJoinPath, CompareConflict, DuplicateOutputColumn, FanOutJoinPath,
                                      InvalidCompare, InvalidContract, InvalidFilterValue, InvalidOutputName,
                                      InvalidSemanticModel, UnknownDialect, UnknownDimension)

from conftest import FIXTURES, load_json
from helpers import assert_refused

MODEL = load_json("semantic_model.json")
A = load_json("contract_a.json")
B = load_json("contract_b.json")


def _c(base: dict, **changes) -> dict:
    doc = copy.deepcopy(base)
    doc.update(changes)
    return doc


def _region_filter(value, op="=") -> dict:
    return _c(A, filters=[{"field": "region", "op": op, "value": value}])


class FloatWithOwnRepr(float):
    """Stands in for numpy.float64, whose repr is `np.float64(1.0)` under numpy 2."""

    def __repr__(self) -> str:
        return "np.float64(1.0)"


# (id, contract, error, path, message fragment). All use the spec's semantic model and DuckDB.
REFUSALS = [
    ("alias_equals_group_column",
     _c(A, group_by=["region"], metrics=[{"name": "total_revenue", "as": "region"}]),
     DuplicateOutputColumn, "metrics[0]", "'region'"),
    ("alias_case_variant_of_group_column",
     _c(A, group_by=["region"], metrics=[{"name": "total_revenue", "as": "REGION"}]),
     DuplicateOutputColumn, "metrics[0]", "'REGION'"),
    ("alias_equals_generated_compare_column",
     _c(B, metrics=[{"name": "total_revenue"}, {"name": "order_count", "as": "total_revenue"}]),
     DuplicateOutputColumn, "metrics[1]", "total_revenue_2025"),
    ("alias_equals_hidden_compare_column",
     _c(B, metrics=[{"name": "total_revenue"}, {"name": "order_count", "as": "total_revenue"}],
        compare={**B["compare"], "outputs": ["delta"]}),
     DuplicateOutputColumn, "metrics[1]", "total_revenue_2025"),
    ("period_named_delta_collides_with_delta_column",
     _c(B, compare={**B["compare"], "periods": ["delta", "2026"]}),
     DuplicateOutputColumn, "metrics[0]", "total_revenue_delta"),
    ("periods_differ_only_in_case",
     _c(B, compare={**B["compare"], "periods": ["a", "A"], "primary": "a"}),
     DuplicateOutputColumn, "metrics[0]", "total_revenue_A"),
    ("empty_metrics", _c(A, metrics=[]), InvalidContract, "metrics", "at least one"),
    ("group_by_contains_compare_dimension", _c(B, group_by=["region", "fiscal_year"]),
     CompareConflict, "compare.dimension", "group_by[1]"),
    ("global_filter_on_compare_dimension",
     _c(B, filters=[{"field": "fiscal_year", "op": "=", "value": 2025}]),
     CompareConflict, "compare.dimension", "filters[0].field"),
    ("metric_filter_on_compare_dimension",
     _c(B, metrics=[{"name": "total_revenue", "filters": [{"field": "fiscal_year", "op": "=", "value": 2025}]}]),
     CompareConflict, "compare.dimension", "metrics[0].filters[0].field"),
    ("same_dimension_twice_in_group_by", _c(A, group_by=["region", "region"]),
     DuplicateOutputColumn, "group_by[1]", "'region'"),
    ("same_metric_twice_without_alias", _c(A, metrics=[{"name": "total_revenue"}, {"name": "total_revenue"}]),
     DuplicateOutputColumn, "metrics[1]", "'total_revenue'"),
    ("alias_is_total_with_totals",
     _c(A, group_by=["region"], totals="grand", metrics=[{"name": "total_revenue", "as": "is_total"}]),
     DuplicateOutputColumn, "totals", "is_total"),
    ("non_ascii_alias", _c(A, metrics=[{"name": "total_revenue", "as": "révenue"}]),
     InvalidOutputName, "metrics[0].as", "révenue"),
    ("period_with_a_quote", _c(B, compare={**B["compare"], "periods": ["20'25", "2026"]}),
     InvalidOutputName, "compare.periods[0]", "not a valid name"),
    ("int_beyond_python_str_limit", _region_filter(10 ** 5000), InvalidFilterValue, "filters[0].value", "64-bit"),
    ("int_just_past_int64", _region_filter(2 ** 63), InvalidFilterValue, "filters[0].value", "64-bit"),
    ("lone_surrogate_string", _region_filter("\ud800"), InvalidFilterValue, "filters[0].value", "surrogate"),
    ("float_subclass_with_own_repr", _region_filter(FloatWithOwnRepr(1.0)),
     InvalidFilterValue, "filters[0].value", "got FloatWithOwnRepr"),
    ("nan_inside_in_list", _region_filter(["North", float("nan")], op="in"),
     InvalidFilterValue, "filters[0].value[1]", "nan"),
    ("huge_int_period", _c(B, compare={**B["compare"], "periods": [10 ** 5000, 2026], "primary": 2026}),
     InvalidCompare, "compare.periods[0]", "64-bit"),
    ("contract_is_a_list", [A], InvalidContract, "contract", "got array"),
    ("metric_entry_is_a_bare_string", _c(A, metrics=["total_revenue"]), InvalidContract, "metrics[0]", "got string"),
    ("group_by_is_a_string_not_a_list", _c(A, group_by="region"), InvalidContract, "group_by", "got string"),
    ("totals_null", _c(A, group_by=["region"], totals=None), InvalidContract, "totals", "got null"),
    ("metrics_as_python_tuple", _c(A, metrics=tuple(A["metrics"])), InvalidContract, "metrics", "got tuple"),
    ("typo_key_filter", _c(A, filter=[]), InvalidContract, "contract", "'filter'"),
    ("filter_field_is_a_metric", _c(A, filters=[{"field": "order_count", "op": "=", "value": 1}]),
     UnknownDimension, "filters[0].field", "that is a metric"),
]


@pytest.mark.parametrize("contract, error, path, fragment",
                         [case[1:] for case in REFUSALS], ids=[case[0] for case in REFUSALS])
def test_adversarial_contract_is_refused(contract, error, path, fragment):
    assert_refused(lambda: compile_sql(MODEL, contract, "duckdb"), error, path, fragment)


@pytest.mark.parametrize("dialect", ["DuckDB", None, ["duckdb"]])
def test_bad_dialect_values(dialect):
    assert_refused(lambda: compile_sql(MODEL, A, dialect), UnknownDialect, "dialect", "unknown dialect")


def test_raw_model_passed_to_compile_with_index():
    """A raw dict is refused by name, not with an AttributeError."""
    assert_refused(lambda: compile_with_index(MODEL, A, "duckdb"), InvalidSemanticModel, "semantic_model",
                   "build_model_index")


def test_int_at_int64_bounds_still_compiles():
    for value in (2 ** 63 - 1, -(2 ** 63)):
        assert f"= {value}" in compile_sql(MODEL, _region_filter(value), "duckdb")


def test_is_total_alias_without_totals_is_an_ordinary_name():
    """`is_total` is reserved only when totals are requested."""
    sql = compile_sql(MODEL, _c(A, metrics=[{"name": "total_revenue", "as": "is_total"}]), "duckdb")
    assert 'AS "is_total"' in sql


def test_quote_in_value_is_escaped_and_matches(spec_db):
    spec_db.execute("INSERT INTO dim_store VALUES ('S9', 'Pier', 'O''Brien')")
    spec_db.execute("INSERT INTO fact_sales VALUES ('O-900', '2026-02-01', '2026-02-02', 'S9', 'Online', 7)")
    contract = {"metrics": [{"name": "total_revenue"}],
                "filters": [{"field": "region", "op": "=", "value": "O'Brien"}]}
    sql = compile_sql(MODEL, contract, "duckdb")
    assert "'O''Brien'" in sql
    assert spec_db.execute(sql).fetchall() == [(7.0,)]


def test_sql_looking_value_stays_one_literal(spec_db):
    """Backslash, comment marker and statement terminator are all just characters inside the literal."""
    value = "x\\'; DROP TABLE fact_sales; --"
    sql = compile_sql(MODEL, {"metrics": [{"name": "total_revenue"}],
                              "filters": [{"field": "region", "op": "=", "value": value}]}, "duckdb")
    assert "'x\\''; DROP TABLE fact_sales; --'" in sql
    assert spec_db.execute(sql).fetchall() == [(0,)]
    assert spec_db.execute("SELECT COUNT(*) FROM fact_sales").fetchone() == (9,)


def _renamed(text: str, old: str, new: str) -> str:
    return text.replace(f'"{old}"', f'"{new}"')


def test_dataset_named_like_the_cte(spec_db):
    """A non-recursive CTE can't see itself, so a dataset named "base" inside the CTE is the real table."""
    model = json.loads(_renamed(json.dumps(MODEL), "dim_store", "base"))
    spec_db.execute("ALTER TABLE dim_store RENAME TO base")
    contract = _c(A, group_by=["region"])
    sql = compile_sql(model, contract, "duckdb")
    expected = spec_db.execute(compile_sql(MODEL, contract, "duckdb").replace('"dim_store"', '"base"')).fetchall()
    assert 'LEFT JOIN "base"' in sql
    assert spec_db.execute(sql).fetchall() == expected
    assert [r[0] for r in expected] == ["North", "South", "West"]


def test_sql_keywords_as_model_identifiers(spec_db):
    """Every identifier is quoted, so reserved words work as dataset/column/dimension names."""
    model = json.loads(_renamed(_renamed(json.dumps(MODEL), "dim_store", "select"), "region", "order"))
    spec_db.execute("ALTER TABLE dim_store RENAME TO \"select\"")
    spec_db.execute('ALTER TABLE "select" RENAME COLUMN region TO "order"')
    rows = spec_db.execute(compile_sql(model, {"metrics": [{"name": "total_revenue"}], "group_by": ["order"]},
                                       "duckdb")).fetchall()
    assert rows == [("North", 350.0), ("South", 570.0), ("West", 240.0)]


def _chain_model(datasets: list[str], rels: list[tuple[str, str, str]], dim_dataset: str) -> dict:
    return {"datasets": [{"name": d} for d in datasets],
            "relationships": [{"from": f, "from_column": "k", "to": t, "to_column": "k", "cardinality": c}
                              for f, t, c in rels],
            "metrics": [{"name": "m", "agg": "sum", "expression": "x", "model": datasets[0],
                         "measure_class": "additive"}],
            "dimensions": [{"name": "z", "model": dim_dataset}]}


GROUP_Z = {"metrics": [{"name": "m"}], "group_by": ["z"]}


def _layers(n: int) -> list[tuple[str, str, str]]:
    """f → two datasets per layer, every node joined to both nodes of the next layer: 2**n many_to_one paths."""
    rels = [("f", f"l0_{j}", "many_to_one") for j in range(2)]
    rels += [(f"l{i}_{a}", f"l{i + 1}_{b}", "many_to_one") for i in range(n - 1) for a in range(2) for b in range(2)]
    return rels


def test_deep_chain_does_not_hit_the_recursion_limit():
    """A long chain must not hit the recursion limit."""
    n = 1200
    names = [f"d{i}" for i in range(n)]
    model = _chain_model(names, [(names[i], names[i + 1], "many_to_one") for i in range(n - 1)], names[-1])
    sql = compile_sql(model, GROUP_Z, "duckdb")
    assert sql.count("LEFT JOIN") == n - 1


def test_dead_end_branches_are_not_explored_path_by_path():
    """2**40 dead-end paths must not be enumerated."""
    layers = 40
    names = ["f"] + [f"l{i}_{j}" for i in range(layers) for j in range(2)] + ["t"]
    model = _chain_model(names, _layers(layers) + [("f", "t", "many_to_one")], "t")
    start = time.perf_counter()
    sql = compile_sql(model, GROUP_Z, "duckdb")
    assert time.perf_counter() - start < 1.0
    assert 'LEFT JOIN "t" ON "f"."k" = "t"."k"' in sql


def test_unreachable_target_behind_many_paths_is_refused_fast():
    layers = 40
    names = ["f"] + [f"l{i}_{j}" for i in range(layers) for j in range(2)] + ["t"]
    model = _chain_model(names, _layers(layers) + [("t", f"l{layers - 1}_0", "many_to_one")], "t")
    start = time.perf_counter()
    assert_refused(lambda: compile_sql(model, GROUP_Z, "duckdb"), FanOutJoinPath, "group_by[0]",
                   "a one_to_many step (l39_0.k -> t.k")
    assert time.perf_counter() - start < 1.0


def test_many_paths_to_target_is_ambiguous_fast():
    layers = 40
    names = ["f"] + [f"l{i}_{j}" for i in range(layers) for j in range(2)]
    model = _chain_model(names, _layers(layers), names[-1])
    start = time.perf_counter()
    assert_refused(lambda: compile_sql(model, GROUP_Z, "duckdb"), AmbiguousJoinPath, "group_by[0]", "more than one")
    assert time.perf_counter() - start < 1.0


def test_self_reference_and_cycles_terminate():
    """employee.manager → employee (self loop) and a two-dataset many_to_one cycle: still exactly one path."""
    model = _chain_model(["f", "emp", "a", "b"],
                         [("f", "emp", "many_to_one"), ("emp", "emp", "many_to_one"), ("emp", "a", "many_to_one"),
                          ("a", "b", "many_to_one"), ("b", "a", "many_to_one")], "b")
    sql = compile_sql(model, GROUP_Z, "duckdb")
    assert sql.count("LEFT JOIN") == 3


def test_two_relationships_between_the_same_datasets_are_ambiguous():
    rel = next(r for r in MODEL["relationships"] if r["to"] == "dim_calendar")
    model = {**MODEL, "relationships": MODEL["relationships"] + [{**rel, "from_column": "ship_date"}]}
    assert_refused(lambda: compile_with_index(build_model_index(model), B, "duckdb"), AmbiguousJoinPath,
                   "compare.dimension", "more than one join path")
