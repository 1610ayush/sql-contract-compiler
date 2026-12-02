"""Compare, derived columns and grand totals on DuckDB; extra rows go only into the per-test database."""
import pytest

from contract_compiler import compile_sql
from contract_compiler.errors import (CompareConflict, DuplicateOutputColumn, InvalidOutputName,
                                      UnknownDimension)

from helpers import assert_refused, mutated


def run(con, model, contract):
    cursor = con.execute(compile_sql(model, contract, "duckdb"))
    return [d[0] for d in cursor.description], cursor.fetchall()


def by_region(rows):
    """Normal rows keyed by region (None for a real NULL region); the total row under the key "TOTAL"."""
    return {("TOTAL" if r[-1] else r[0]): r[1:-1] for r in rows}


def add_store(con, store_id, region, *sales):
    """A test-only store plus its sales: (order_id, date, revenue) with dates that exist in dim_calendar."""
    con.execute(f"INSERT INTO dim_store VALUES ('{store_id}', 'Test {store_id}', '{region}')")
    for order_id, day, revenue in sales:
        value = "NULL" if revenue is None else revenue
        con.execute(f"INSERT INTO fact_sales VALUES ('{order_id}', '{day}', '{day}', '{store_id}', 'Retail', {value})")


def test_total_pct_change_is_from_its_own_cells_not_sum_or_average(spec_db, semantic_model, contracts):
    _, rows = run(spec_db, semantic_model, contracts["B"])
    *regions, total = rows
    _, base, primary, delta, pct, is_total = total
    assert is_total is True
    assert pct == pytest.approx(100 * delta / base) == pytest.approx(100 * 260 / 450)
    region_pcts = [r[4] for r in regions]
    assert sum(region_pcts) == pytest.approx(195)
    assert pct != pytest.approx(sum(region_pcts))
    assert pct != pytest.approx(sum(region_pcts) / len(region_pcts))


def test_distinct_count_total_is_recounted_against_the_base(spec_db, semantic_model, contracts):
    _, rows = run(spec_db, semantic_model, contracts["C"])
    *regions, total = rows
    direct = spec_db.execute("SELECT COUNT(DISTINCT order_id) FROM fact_sales").fetchone()[0]
    assert total[1] == direct == 8
    assert total[1] < sum(r[1] for r in regions) == 9


def test_order_count_with_compare_and_totals(spec_db, semantic_model, contracts):
    """Distinct count × compare × totals together: O-203 is in North and South in 2026, so 3+2+1 = 6 but total 5."""
    contract = mutated(contracts["B"], lambda c: c.update(metrics=[{"name": "order_count"}]))
    columns, rows = run(spec_db, semantic_model, contract)
    assert columns == ["region", "order_count_2025", "order_count_2026", "order_count_delta",
                       "order_count_pct_change", "is_total"]
    got = {k: v[:2] for k, v in by_region(rows).items()}
    assert got == {"North": (1, 3), "South": (1, 2), "West": (1, 1), "TOTAL": (3, 5)}
    assert by_region(rows)["TOTAL"][2:] == (2, pytest.approx(100 * 2 / 3))


def test_period_with_no_rows_is_zero_and_pct_is_minus_100(spec_db, semantic_model, contracts):
    add_store(spec_db, "S6", "East", ("O-500", "2025-03-10", 40))
    assert by_region(run(spec_db, semantic_model, contracts["B"])[1])["East"] == (40, 0, -40, -100)


def test_group_whose_only_row_has_null_revenue_is_null(spec_db, semantic_model, contracts):
    add_store(spec_db, "S5", "Central", ("O-400", "2026-06-20", None))
    # 2025 has no rows → 0; 2026 has a row with unknown revenue → NULL, and so delta and pct are NULL.
    assert by_region(run(spec_db, semantic_model, contracts["B"])[1])["Central"] == (0, None, None, None)


def test_zero_base_gives_null_pct_without_error(spec_db, semantic_model, contracts):
    add_store(spec_db, "S7", "Coast", ("O-600", "2026-02-01", 60))
    assert by_region(run(spec_db, semantic_model, contracts["B"])[1])["Coast"] == (0, 60, 60, None)



def test_pct_change_on_a_negative_base_has_the_sign_of_the_change(spec_db, semantic_model, contracts):
    """Losses halved (-100 -> -50) is +50%, not -50%."""
    add_store(spec_db, "S8", "Refunds", ("O-700", "2025-03-10", -100), ("O-701", "2026-02-01", -50))
    assert by_region(run(spec_db, semantic_model, contracts["B"])[1])["Refunds"] == (-100, -50, 50, 50.0)


def test_pct_change_on_a_negative_base_going_further_down_is_negative(spec_db, semantic_model, contracts):
    add_store(spec_db, "S8", "Refunds", ("O-700", "2025-03-10", -100), ("O-701", "2026-02-01", -150))
    assert by_region(run(spec_db, semantic_model, contracts["B"])[1])["Refunds"] == (-100, -150, -50, -50.0)

def test_null_region_row_and_total_row_are_both_present_and_ordered(spec_db, semantic_model, contracts):
    spec_db.execute("INSERT INTO fact_sales VALUES ('O-300','2026-06-20','2026-06-22','S9','Retail',25)")
    _, rows = run(spec_db, semantic_model, contracts["B"])
    assert [r[0] for r in rows] == ["North", "South", "West", None, None]
    assert [r[-1] for r in rows] == [False, False, False, False, True]
    assert rows[3] == (None, 0, 25, 25, None, False)
    assert rows[4][:4] == (None, 450, 735, 285) and rows[4][4] == pytest.approx(100 * 285 / 450)


def test_delta_only_still_computes_values_in_the_base(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(outputs=["delta"]))
    sql = compile_sql(semantic_model, contract, "duckdb")
    assert 'AS "total_revenue_2025",' in sql and 'AS "total_revenue_2026",' in sql
    columns, rows = run(spec_db, semantic_model, contract)
    assert columns == ["region", "total_revenue_delta", "is_total"]
    assert [r[1] for r in rows] == [150, 170, -60, 260]


def test_pct_only(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(outputs=["pct_change"]))
    columns, rows = run(spec_db, semantic_model, contract)
    assert columns == ["region", "total_revenue_pct_change", "is_total"]
    assert [round(r[1], 1) for r in rows] == [150.0, 85.0, -40.0, 57.8]


def test_values_only_has_no_derived_columns(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(outputs=["values"]))
    sql = compile_sql(semantic_model, contract, "duckdb")
    assert 'SELECT "region", "total_revenue_2025", "total_revenue_2026", "is_total"\nFROM "base"' in sql
    assert [r[1:3] for r in run(spec_db, semantic_model, contract)[1]] == [(100, 250), (200, 370), (150, 90), (450, 710)]


def test_derived_column_order_is_fixed_whatever_the_outputs_order(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(outputs=["pct_change", "delta", "values"]))
    assert compile_sql(semantic_model, contract, "duckdb") == compile_sql(semantic_model, contracts["B"], "duckdb")


def test_integer_periods_render_as_numbers(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(periods=[2025, 2026], primary=2026))
    sql = compile_sql(semantic_model, contract, "duckdb")
    assert 'IN (2025, 2026)' in sql and '"fiscal_year" = 2025)' in sql and "'2025'" not in sql
    assert run(spec_db, semantic_model, contract) == run(spec_db, semantic_model, contracts["B"])


def test_primary_first_flips_the_direction(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(primary="2025"))
    rows = run(spec_db, semantic_model, contract)[1]
    assert rows[2][:4] == ("West", 150, 90, 60) and rows[2][4] == pytest.approx(100 * 60 / 90)


def test_compare_without_group_by_is_one_row(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: (c.pop("group_by"), c.pop("totals")))
    columns, rows = run(spec_db, semantic_model, contract)
    assert columns == ["total_revenue_2025", "total_revenue_2026", "total_revenue_delta", "total_revenue_pct_change"]
    assert rows[0][:3] == (450, 710, 260) and "ORDER BY" not in compile_sql(semantic_model, contract, "duckdb")


def test_per_metric_filter_and_period_share_the_aggregate(spec_db, semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["metrics"][0].update(
        filters=[{"field": "channel", "op": "=", "value": "Online"}]))
    totals = by_region(run(spec_db, semantic_model, contract)[1])["TOTAL"]
    assert totals[:3] == (250, 420, 170)  # Online: 2025 = 100 + 150, 2026 = 120 + 300


def refused(model, contract, error, path, *fragments):
    assert_refused(lambda: compile_sql(model, contract, "duckdb"), error, path, *fragments)


@pytest.mark.parametrize("change, where", [
    (lambda c: c.update(group_by=["region", "fiscal_year"]), "group_by[1]"),
    (lambda c: c.update(filters=[{"field": "fiscal_year", "op": "=", "value": 2026}]), "filters[0].field"),
    (lambda c: c["metrics"][0].update(filters=[{"field": "fiscal_year", "op": "=", "value": 2026}]),
     "metrics[0].filters[0].field"),
])
def test_compare_dimension_used_elsewhere_is_refused(semantic_model, contracts, change, where):
    refused(semantic_model, mutated(contracts["B"], change), CompareConflict, "compare.dimension",
            f"'fiscal_year' is also in {where}")


def test_alias_is_total_collides_with_the_total_flag(semantic_model, contracts):
    contract = mutated(contracts["C"], lambda c: c["metrics"][0].update({"as": "is_total"}))
    refused(semantic_model, contract, DuplicateOutputColumn, "totals",
            "'is_total' is produced twice (metrics[0], the total-row flag)")


def test_is_total_is_free_without_totals(semantic_model, contracts):
    contract = mutated(contracts["C"], lambda c: (c.pop("totals"), c["metrics"][0].update({"as": "is_total"})))
    assert 'AS "is_total"' in compile_sql(semantic_model, contract, "duckdb")


def test_period_named_like_a_derived_column_collides(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(periods=["delta", "2026"]))
    refused(semantic_model, contract, DuplicateOutputColumn, "metrics[0]",
            "'total_revenue_delta' is produced twice (metrics[0] period 'delta', metrics[0] delta)")


def test_alias_collides_with_another_metrics_generated_columns(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["metrics"].append({"name": "order_count", "as": "total_revenue"}))
    refused(semantic_model, contract, DuplicateOutputColumn, "metrics[1]",
            "(metrics[0] period '2025', metrics[1] period '2025')")


def test_hidden_value_column_still_counts_as_a_duplicate(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: (c["compare"].update(outputs=["delta"]),
                                                  c["metrics"].append({"name": "order_count",
                                                                       "as": "total_revenue"})))
    refused(semantic_model, contract, DuplicateOutputColumn, "metrics[1]", "'total_revenue_2025'")


def test_period_that_is_not_a_valid_column_name(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(periods=["2025-Q1", "2026"]))
    refused(semantic_model, contract, InvalidOutputName, "compare.periods[0]", "'total_revenue_2025-Q1'")


def test_unknown_compare_dimension(semantic_model, contracts):
    contract = mutated(contracts["B"], lambda c: c["compare"].update(dimension="fiscal_month"))
    refused(semantic_model, contract, UnknownDimension, "compare.dimension")
