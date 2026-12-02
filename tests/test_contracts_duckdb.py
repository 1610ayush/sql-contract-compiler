"""Contracts A, B, C on DuckDB against the spec's expected results, which must never be edited.

pct_change is compared after round(x, 1); other numbers with a small float tolerance.
"""
import pytest

from contract_compiler import compile_sql

TOTAL_LABEL = "Total"

EXPECTED = {
    "A": {
        "columns": ["online_rev", "total_revenue"],
        "rows": [(420, 710)],
    },
    "B": {
        "columns": ["region", "total_revenue_2025", "total_revenue_2026",
                    "total_revenue_delta", "total_revenue_pct_change", "is_total"],
        "rows": [
            ("North", 100, 250, 150, 150.0),
            ("South", 200, 370, 170, 85.0),
            ("West", 150, 90, -60, -40.0),
            ("Total", 450, 710, 260, 57.8),
        ],
    },
    "C": {
        "columns": ["region", "order_count", "is_total"],
        "rows": [("North", 4), ("South", 3), ("West", 2), ("Total", 8)],
    },
}


def run(con, sql: str) -> tuple[list[str], list[tuple]]:
    cursor = con.execute(sql)
    return [d[0] for d in cursor.description], cursor.fetchall()


def to_display_rows(columns: list[str], rows: list[tuple], n_group_cols: int) -> list[tuple]:
    """Spec table form: drop `is_total`, label the total row "Total"; asserts it is last with NULL groups."""
    if "is_total" not in columns:
        return [tuple(r) for r in rows]
    flag = columns.index("is_total")
    assert flag == len(columns) - 1, "is_total must be the last column"
    assert [r[flag] for r in rows] == [False] * (len(rows) - 1) + [True], "exactly one total row, and it is last"
    display = []
    for r in rows:
        cells = list(r[:flag])
        if r[flag]:
            assert cells[:n_group_cols] == [None] * n_group_cols, "total row's group columns must be NULL"
            cells[0] = TOTAL_LABEL
        display.append(tuple(cells))
    return display


def assert_rows_equal(actual: list[tuple], expected: list[tuple], columns: list[str]):
    assert len(actual) == len(expected), f"row count {len(actual)} != {len(expected)}"
    for i, (got_row, want_row) in enumerate(zip(actual, expected)):
        for col, got, want in zip(columns, got_row, want_row):
            where = f"row {i} column {col!r}"
            if isinstance(want, str):
                assert got == want, where
            elif col.endswith("_pct_change"):
                assert got is not None and round(got, 1) == want, f"{where}: {got} != {want}"
            else:
                assert got == pytest.approx(want, abs=1e-9), f"{where}: {got} != {want}"


@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_contract_on_duckdb(key, semantic_model, contracts, spec_db):
    contract = contracts[key]
    sql = compile_sql(semantic_model, contract, "duckdb")
    columns, rows = run(spec_db, sql)

    assert columns == EXPECTED[key]["columns"]
    display = to_display_rows(columns, rows, n_group_cols=len(contract.get("group_by", [])))
    assert_rows_equal(display, EXPECTED[key]["rows"], columns)


def test_contract_c_distinct_count_is_exact_integer(semantic_model, contracts, spec_db):
    """C's total must be 8, recounted at the total's grain — never 9 (sum of groups). Checked as an exact int."""
    _, rows = run(spec_db, compile_sql(semantic_model, contracts["C"], "duckdb"))
    assert [r[1] for r in rows] == [4, 3, 2, 8]
    assert all(type(r[1]) is int for r in rows)
