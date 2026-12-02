"""Join semantics on DuckDB and join-path refusals on test-only models."""
from pathlib import Path

import pytest

from contract_compiler import compile_sql
from contract_compiler.errors import AmbiguousJoinPath, FanOutJoinPath, NoJoinPath

from helpers import assert_refused, mutated

# A 2026 sale in store S9, which dim_store does not have. 25 keeps every sum distinguishable.
ORPHAN_SALE = "INSERT INTO fact_sales VALUES ('O-300','2026-06-20','2026-06-22','S9','Retail',25)"
ALL_REVENUE = 1160


def revenue(filters=(), group_by=()):
    return {"metrics": [{"name": "total_revenue"}], "group_by": list(group_by), "filters": list(filters)}


def region_is(op, value):
    return {"field": "region", "op": op, "value": value}


def rows(con, model, contract):
    return con.execute(compile_sql(model, contract, "duckdb")).fetchall()


@pytest.fixture
def db(spec_db):
    spec_db.execute(ORPHAN_SALE)
    return spec_db


def test_orphan_sale_is_kept_without_a_dimension_filter(db, semantic_model):
    assert rows(db, semantic_model, revenue()) == [(ALL_REVENUE + 25,)]


def test_orphan_sale_is_dropped_by_a_region_filter(db, semantic_model):
    assert rows(db, semantic_model, revenue([region_is("=", "North")])) == [(350,)]


def test_orphan_sale_is_its_own_null_group(db, semantic_model):
    """No totals requested: the NULL region is a real group, sorted last."""
    assert rows(db, semantic_model, revenue(group_by=["region"])) == [
        ("North", 350), ("South", 570), ("West", 240), (None, 25)]


@pytest.mark.parametrize("flt", [region_is("!=", "North"), region_is("in", ["South", "West"])])
def test_not_equal_and_in_exclude_the_null_region(db, semantic_model, flt):
    """Standard three-valued logic; a NULL region is neither != 'North' nor IN (…)."""
    assert rows(db, semantic_model, revenue([flt])) == [(570 + 240,)]


def test_per_metric_dimension_filter_joins_and_stays_in_its_aggregate(db, semantic_model):
    contract = {"metrics": [{"name": "total_revenue", "as": "north_rev", "filters": [region_is("=", "North")]},
                            {"name": "total_revenue"}]}
    sql = compile_sql(semantic_model, contract, "duckdb")
    assert 'LEFT JOIN "dim_store" ON "fact_sales"."store_id" = "dim_store"."store_id"' in sql
    assert "WHERE" not in sql.replace("FILTER (WHERE", "")  # the region filter restricts north_rev only
    assert db.execute(sql).fetchall() == [(350, ALL_REVENUE + 25)]


def test_fact_field_needs_no_join(semantic_model):
    sql = compile_sql(semantic_model, revenue(group_by=["channel"]), "duckdb")
    assert "JOIN" not in sql


def edge(frm, frm_col, to, to_col, cardinality="many_to_one"):
    return {"from": frm, "from_column": frm_col, "to": to, "to_column": to_col, "cardinality": cardinality}


def with_dataset(model, dataset, dimension, *edges):
    def change(m):
        m["datasets"].append({"name": dataset})
        m["dimensions"].append({"name": dimension, "model": dataset})
        m["relationships"].extend(edges)
    return mutated(model, change)


def test_multi_hop_path_is_joined_in_depth_order(spec_db, semantic_model):
    model = with_dataset(semantic_model, "dim_region", "region_manager",
                         edge("dim_store", "region", "dim_region", "region"))
    spec_db.execute("CREATE TABLE dim_region (region TEXT, region_manager TEXT);"
                    "INSERT INTO dim_region VALUES ('North','Ann'), ('South','Bo'), ('West','Cy')")
    sql = compile_sql(model, revenue(group_by=["region_manager"]), "duckdb")
    assert [line.strip() for line in sql.splitlines() if "JOIN" in line] == [
        'LEFT JOIN "dim_store" ON "fact_sales"."store_id" = "dim_store"."store_id"',
        'LEFT JOIN "dim_region" ON "dim_store"."region" = "dim_region"."region"',
    ]
    assert spec_db.execute(sql).fetchall() == [("Ann", 350), ("Bo", 570), ("Cy", 240)]


def test_no_path(semantic_model):
    model = with_dataset(semantic_model, "dim_supplier", "supplier_name")
    assert_refused(lambda: compile_sql(model, revenue(group_by=["supplier_name"]), "duckdb"),
                   NoJoinPath, "group_by[0]", "'fact_sales'", "'dim_supplier'")


def test_ambiguous_path(semantic_model, contracts):
    """Role-playing dimension: order_date and ship_date both lead to dim_calendar; choosing one is a guess."""
    model = mutated(semantic_model, lambda m: m["relationships"].append(
        edge("fact_sales", "ship_date", "dim_calendar", "date")))
    assert_refused(lambda: compile_sql(model, contracts["A"], "duckdb"), AmbiguousJoinPath, "filters[0].field",
                   "fact_sales.order_date -> dim_calendar.date", "fact_sales.ship_date -> dim_calendar.date")


GOLDEN = Path(__file__).resolve().parent / "golden"
SHIP_DATE = ("fact_sales", "ship_date", "dim_calendar", "date")


def with_edge(model, *edges):
    return mutated(model, lambda m: m["relationships"].extend(edges))


@pytest.mark.parametrize("declared", [
    edge("dim_calendar", "date", "fact_sales", "ship_date", "one_to_many"),  # many_to_one, written from the dim side
    edge(*SHIP_DATE, "one_to_one"),
    edge("dim_calendar", "date", "fact_sales", "ship_date", "one_to_one"),
], ids=["one_to_many from dim_calendar", "one_to_one from fact", "one_to_one from dim_calendar"])
def test_second_safe_path_in_any_declared_form_is_ambiguous(semantic_model, contracts, declared):
    """Two safe paths, however declared, are ambiguous."""
    assert_refused(lambda: compile_sql(with_edge(semantic_model, declared), contracts["A"], "duckdb"),
                   AmbiguousJoinPath, "filters[0].field",
                   "fact_sales.order_date -> dim_calendar.date", "fact_sales.ship_date -> dim_calendar.date")


@pytest.mark.parametrize("dialect", ["duckdb", "postgres"])
@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_store_edge_declared_from_the_dimension_side_gives_the_same_sql(semantic_model, contracts, key, dialect):
    """The spec's many_to_one written from the other side is the same safe step."""
    def flip(m):
        m["relationships"][0] = edge("dim_store", "store_id", "fact_sales", "store_id", "one_to_many")
    golden = (GOLDEN / dialect / f"contract_{key.lower()}.sql").read_text()
    assert compile_sql(mutated(semantic_model, flip), contracts[key], dialect) + "\n" == golden


@pytest.mark.parametrize("declared", [edge("fact_sales", "order_id", "dim_promo", "order_id", "one_to_one"),
                                      edge("dim_promo", "order_id", "fact_sales", "order_id", "one_to_one")],
                         ids=["from fact", "from dim_promo"])
def test_one_to_one_is_safe_in_both_directions(semantic_model, declared):
    model = with_dataset(semantic_model, "dim_promo", "promo_code", declared)
    sql = compile_sql(model, revenue(group_by=["promo_code"]), "duckdb")
    assert 'LEFT JOIN "dim_promo" ON "fact_sales"."order_id" = "dim_promo"."order_id"' in sql


@pytest.mark.parametrize("declared, fragment", [
    (edge("fact_sales", "order_id", "dim_promo", "order_id", "one_to_many"), "a one_to_many step"),
    (edge("dim_promo", "order_id", "fact_sales", "order_id", "many_to_one"), "a one_to_many step"),
    (edge("fact_sales", "order_id", "dim_promo", "order_id", "many_to_many"), "a many_to_many step"),
    (edge("dim_promo", "order_id", "fact_sales", "order_id", "many_to_many"), "a many_to_many step"),
])
def test_only_unsafe_paths_is_fan_out(semantic_model, declared, fragment):
    model = with_dataset(semantic_model, "dim_promo", "promo_code", declared)
    assert_refused(lambda: compile_sql(model, revenue(group_by=["promo_code"]), "duckdb"),
                   FanOutJoinPath, "group_by[0]", fragment, "duplicate fact rows")


def test_unsafe_second_path_does_not_make_a_safe_one_ambiguous(semantic_model):
    """A many_to_many ship_date edge is never a join the compiler could pick, so order_date stays the only choice."""
    model = with_edge(semantic_model, edge(*SHIP_DATE, "many_to_many"))
    assert compile_sql(model, revenue(group_by=["fiscal_year"]), "duckdb") == \
        compile_sql(semantic_model, revenue(group_by=["fiscal_year"]), "duckdb")


def test_two_facts_sharing_dimensions_still_compile(semantic_model):
    """Paths through another fact have a one -> many step, so they are unsafe and not ambiguous."""
    def add_returns(m):
        m["datasets"].append({"name": "fact_returns"})
        m["metrics"].append({"name": "returned_amount", "agg": "sum", "expression": "amount",
                             "model": "fact_returns", "measure_class": "additive"})
        m["relationships"] += [edge("fact_returns", "store_id", "dim_store", "store_id"),
                               edge("dim_calendar", "date", "fact_returns", "return_date", "one_to_many")]
    model = mutated(semantic_model, add_returns)
    for group_by in (["region"], ["fiscal_year"]):
        assert compile_sql(model, revenue(group_by=group_by), "duckdb") == \
            compile_sql(semantic_model, revenue(group_by=group_by), "duckdb")


def test_model_list_order_does_not_change_the_sql(semantic_model, contracts):
    reversed_model = {k: list(reversed(v)) for k, v in semantic_model.items()}
    contract = revenue([region_is("=", "North"), {"field": "fiscal_year", "op": "=", "value": 2026}])
    assert compile_sql(semantic_model, contract, "duckdb") == compile_sql(reversed_model, contract, "duckdb")
