"""Demo: for Contracts A, B and C print the contract, the SQL for both dialects and the result, then three refusals.

The total row's NULL group cells show as "Total" and pct_change as "57.8%" for display only.
"""
import copy
import json
import os
import sys
from pathlib import Path

import duckdb

from contract_compiler import compile_sql
from contract_compiler.errors import ContractCompileError
from scripts.postgres_docker import Postgres, docker_running, parse, spec_sql, stop

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
KEYS = ("a", "b", "c")
TOTAL_FLAG = "is_total"


def display(columns: list[str], rows: list[tuple], group_by: list[str]) -> list[list[str]]:
    """Rows as display strings: "Total" in the group cells of the total row, pct_change as one decimal + %."""
    flag = columns.index(TOTAL_FLAG) if TOTAL_FLAG in columns else None
    out = []
    for row in rows:
        is_total = flag is not None and row[flag] is True
        cells = []
        for name, value in zip(columns, row):
            if is_total and name in group_by:
                cells.append("Total")
            elif value is None:
                cells.append("NULL")
            elif name.endswith("_pct_change"):
                cells.append(f"{float(value):.1f}%")
            else:
                cells.append(str(value))
        out.append(cells)
    return out


def format_table(columns: list[str], rows: list[list[str]]) -> str:
    cells = [columns] + rows
    widths = [max(len(r[i]) for r in cells) for i in range(len(columns))]
    lines = [" | ".join(c.ljust(w) for c, w in zip(r, widths)) for r in cells]
    lines.insert(1, "-+-".join("-" * w for w in widths))
    return "\n".join(lines)


def refusals(model: dict, contract_a: dict) -> list[tuple[str, str, str]]:
    """(what was changed, error class, message) for three inputs the compiler must refuse."""
    typo = copy.deepcopy(contract_a)
    typo["filter"] = typo.pop("filters")  # an LLM typo: silently dropping it would return all-years revenue
    unknown = copy.deepcopy(contract_a)
    unknown["metrics"][0]["name"] = "revenue"
    two_dates = copy.deepcopy(model)
    two_dates["relationships"].append({"from": "fact_sales", "from_column": "ship_date", "to": "dim_calendar",
                                       "to_column": "date", "cardinality": "many_to_one"})
    cases = [("Contract A with the key 'filters' typed as 'filter'", model, typo),
             ("Contract A asking for metric 'revenue'", model, unknown),
             ("Contract A, model with a second date edge (ship_date -> dim_calendar)", two_dates, contract_a)]
    shown = []
    for what, case_model, contract in cases:
        try:
            compile_sql(case_model, contract, "duckdb")
        except ContractCompileError as error:
            shown.append((what, type(error).__name__, str(error)))
        else:
            raise AssertionError(f"demo refusal compiled: {what}")
    return shown


def main() -> int:
    model = json.loads((FIXTURES / "semantic_model.json").read_text())
    con = duckdb.connect(":memory:")
    con.execute((FIXTURES / "spec_data.sql").read_text())

    pg, container = None, f"contract-compiler-demo-{os.getpid()}"
    if docker_running():
        print("(Docker is running: starting postgres:16 to run the Postgres SQL too)\n")
        pg = Postgres.start(container)
        pg.psql(spec_sql())
    else:
        print("(Docker is not running: Postgres SQL is printed but not executed)\n")

    try:
        for key in KEYS:
            contract_text = (FIXTURES / f"contract_{key}.json").read_text()
            contract = json.loads(contract_text)
            group_by = contract.get("group_by", [])
            print(f"=== Contract {key.upper()} ===")
            print(contract_text.rstrip())

            for dialect in ("duckdb", "postgres"):
                print(f"\n--- SQL ({dialect}) ---\n{compile_sql(model, contract, dialect)}")

            cursor = con.execute(compile_sql(model, contract, "duckdb"))
            columns = [d[0] for d in cursor.description]
            print("\n--- Result (duckdb) ---")
            print(format_table(columns, display(columns, cursor.fetchall(), group_by)))
            if pg is not None:
                columns, rows = parse(pg.psql(compile_sql(model, contract, "postgres")))
                print("\n--- Result (postgres) ---")
                print(format_table(columns, display(columns, rows, group_by)))
            print()

        print("=== Refusals (named errors, never SQL) ===")
        for what, error, message in refusals(model, json.loads((FIXTURES / "contract_a.json").read_text())):
            print(f"\n{what}\n  {error}: {message}")
    finally:
        if pg is not None:
            stop(container)
    return 0


if __name__ == "__main__":
    sys.exit(main())
