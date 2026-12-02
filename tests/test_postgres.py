"""Run the generated SQL on a real `postgres:16`; skipped when Docker isn't running.

Each test gets its own copy of a template database, so extra rows never leak between tests.
"""
import itertools
import os

import pytest

from contract_compiler import compile_sql
from scripts.postgres_docker import Postgres, PostgresError, docker_running, parse, spec_sql, stop

from helpers import mutated
from test_contracts_duckdb import EXPECTED, assert_rows_equal, to_display_rows

_db_ids = itertools.count()


@pytest.fixture(scope="session")
def postgres():
    if not docker_running():
        pytest.skip("Docker is not running: Postgres execution tests skipped (golden SQL tests still ran)")
    container = f"contract-compiler-pg-{os.getpid()}"
    pg = Postgres.start(container)
    try:
        pg.psql("CREATE DATABASE spec")
        pg.psql(spec_sql(), "spec")
        yield pg
    finally:
        stop(container)


@pytest.fixture
def pg(postgres):
    """A fresh copy of the spec data for this test only."""
    name = f"t{next(_db_ids)}"
    postgres.psql(f"CREATE DATABASE {name} TEMPLATE spec")
    return lambda sql: parse(postgres.psql(sql, name))


def run(pg, model, contract):
    return pg(compile_sql(model, contract, "postgres"))


def by_region(rows):
    return {("TOTAL" if r[-1] else r[0]): r[1:-1] for r in rows}


@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_contract_on_postgres(key, pg, semantic_model, contracts):
    columns, rows = run(pg, semantic_model, contracts[key])
    assert columns == EXPECTED[key]["columns"]
    display = to_display_rows(columns, rows, n_group_cols=len(contracts[key].get("group_by", [])))
    assert_rows_equal(display, EXPECTED[key]["rows"], columns)


def test_contract_c_total_is_8_not_9(pg, semantic_model, contracts):
    _, rows = run(pg, semantic_model, contracts["C"])
    assert [r[1] for r in rows] == [4, 3, 2, 8]


ORPHAN_SALE = "INSERT INTO fact_sales VALUES ('O-300','2026-06-20','2026-06-22','S9','Retail',25);"


def test_orphan_sale_is_kept_and_sorted_before_the_total(pg, semantic_model, contracts):
    pg(ORPHAN_SALE)
    _, rows = run(pg, semantic_model, contracts["B"])
    assert [r[0] for r in rows] == ["North", "South", "West", None, None]
    assert [r[-1] for r in rows] == [False, False, False, False, True]
    assert rows[3] == (None, 0, 25, 25, None, False)
    assert rows[4][:4] == (None, 450, 735, 285) and rows[4][4] == pytest.approx(100 * 285 / 450)


def test_orphan_sale_is_its_own_group_and_a_region_filter_drops_it(pg, semantic_model):
    pg(ORPHAN_SALE)
    grouped = {"metrics": [{"name": "total_revenue"}], "group_by": ["region"]}
    assert run(pg, semantic_model, grouped)[1] == [("North", 350), ("South", 570), ("West", 240), (None, 25)]
    north = {"metrics": [{"name": "total_revenue"}], "filters": [{"field": "region", "op": "=", "value": "North"}]}
    assert run(pg, semantic_model, north)[1] == [(350,)]


def test_filter_matching_nothing_is_zero_not_null(pg, semantic_model, contracts):
    contract = mutated(contracts["A"], lambda c: (c["filters"][0].update(value=2030),
                                                  c["metrics"].append({"name": "order_count"})))
    assert run(pg, semantic_model, contract)[1] == [(0, 0, 0)]


def test_empty_period_is_zero_and_all_null_period_is_null(pg, semantic_model, contracts):
    pg("INSERT INTO dim_store VALUES ('S6','Test S6','East'), ('S5','Test S5','Central'), ('S7','Test S7','Coast');"
       "INSERT INTO fact_sales VALUES ('O-500','2025-03-10','2025-03-10','S6','Retail',40),"
       "('O-400','2026-06-20','2026-06-20','S5','Retail',NULL), ('O-600','2026-02-01','2026-02-01','S7','Retail',60);")
    got = by_region(run(pg, semantic_model, contracts["B"])[1])
    assert got["East"] == (40, 0, -40, -100)          # no 2026 rows → 0, so pct is −100 %
    assert got["Central"] == (0, None, None, None)    # 2026 row with unknown revenue stays unknown
    assert got["Coast"] == (0, 60, 60, None)          # zero base → NULL pct, no division error


def test_order_count_with_compare_and_totals_does_not_truncate(pg, semantic_model, contracts):
    """bigint / bigint truncates on Postgres; `100.0 *` keeps the total's pct at 66.67, not 66."""
    contract = mutated(contracts["B"], lambda c: c.update(metrics=[{"name": "order_count"}]))
    columns, rows = run(pg, semantic_model, contract)
    assert columns == ["region", "order_count_2025", "order_count_2026", "order_count_delta",
                       "order_count_pct_change", "is_total"]
    got = by_region(rows)
    assert {k: v[:3] for k, v in got.items()} == {
        "North": (1, 3, 2), "South": (1, 2, 1), "West": (1, 1, 0), "TOTAL": (3, 5, 2)}
    assert got["TOTAL"][3] == pytest.approx(200 / 3)


def test_string_and_integer_year_literals_match_the_same_rows(pg, semantic_model):
    def years(value):
        return {"metrics": [{"name": "total_revenue"}],
                "filters": [{"field": "fiscal_year", "op": "in", "value": value}]}
    assert run(pg, semantic_model, years(["2025", "2026"]))[1] == run(pg, semantic_model, years([2025, 2026]))[1] \
        == [(1160,)]


def test_a_string_that_is_not_an_integer_fails_loudly(pg, semantic_model):
    contract = {"metrics": [{"name": "total_revenue"}],
                "filters": [{"field": "fiscal_year", "op": "=", "value": "abc"}]}
    with pytest.raises(PostgresError, match="invalid input syntax for type integer"):
        run(pg, semantic_model, contract)


def test_63_byte_alias_comes_back_untruncated(pg, semantic_model, contracts):
    name = "r" * 63
    columns, _ = run(pg, semantic_model, mutated(contracts["A"], lambda c: c["metrics"][0].update({"as": name})))
    assert columns == [name, "total_revenue"]
