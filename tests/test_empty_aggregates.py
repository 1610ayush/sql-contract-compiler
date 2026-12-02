"""SUM over no rows is 0; over all-NULL rows it stays NULL. Compare cases are in test_compare_totals.py."""
from contract_compiler import compile_sql

from helpers import mutated


def test_contract_a_with_a_filter_matching_nothing_is_zero_zero(spec_db, semantic_model, contracts):
    contract = mutated(contracts["A"], lambda c: c["filters"][0].update(value=2030))
    assert spec_db.execute(compile_sql(semantic_model, contract, "duckdb")).fetchall() == [(0, 0)]


def test_distinct_count_over_no_rows_is_zero(spec_db, semantic_model, contracts):
    contract = mutated(contracts["A"], lambda c: (c["filters"][0].update(value=2030),
                                                  c["metrics"].append({"name": "order_count"})))
    assert spec_db.execute(compile_sql(semantic_model, contract, "duckdb")).fetchall() == [(0, 0, 0)]


def test_group_whose_only_row_has_null_revenue_is_null(spec_db, semantic_model):
    spec_db.execute("INSERT INTO dim_store VALUES ('S5','Lakeside','Central');"
                    "INSERT INTO fact_sales VALUES ('O-400','2026-06-20','2026-06-22','S5','Online',NULL)")
    contract = {"metrics": [{"name": "total_revenue"}], "group_by": ["region"]}
    result = spec_db.execute(compile_sql(semantic_model, contract, "duckdb")).fetchall()
    assert result == [("Central", None), ("North", 350), ("South", 570), ("West", 240)]


def test_partly_null_group_shows_the_sum_of_its_known_values(spec_db, semantic_model):
    """SUM skips NULLs: a group is NULL only when all its values are NULL."""
    spec_db.execute("INSERT INTO fact_sales VALUES ('O-401','2026-06-20','2026-06-22','S4','Online',NULL);"
                    "INSERT INTO dim_store VALUES ('S5','Lakeside','Central');"
                    "INSERT INTO fact_sales VALUES ('O-400','2026-06-20','2026-06-22','S5','Online',NULL)")
    contract = {"metrics": [{"name": "total_revenue"}], "group_by": ["region"], "totals": "grand"}
    result = spec_db.execute(compile_sql(semantic_model, contract, "duckdb")).fetchall()
    assert result == [("Central", None, False), ("North", 350, False), ("South", 570, False), ("West", 240, False),
                      (None, 1160, True)]
