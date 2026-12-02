"""The dialect line: one IR for every dialect, stages 1-3 never import dialects, and a dialect
that overrides one hook gives the same results."""
import ast
from pathlib import Path

import pytest

from contract_compiler import compile_sql
from contract_compiler.dialects import DIALECTS
from contract_compiler.dialects.duckdb import DuckDBDialect

from helpers import mutated

PACKAGE = Path(__file__).resolve().parent.parent / "contract_compiler"
CONTRACT_STAGES = ["model.py", "contract.py", "joins.py", "planner.py", "ir.py", "shape.py"]


class CaseWhenDuckDB(DuckDBDialect):
    """FILTER (WHERE c) spelled as CASE WHEN c, as a warehouse without FILTER would."""
    name = "case_when_duckdb"

    def conditional_aggregate(self, func, arg, distinct, condition):
        if condition is None:
            return super().conditional_aggregate(func, arg, distinct, condition)
        value = "1" if arg is None else arg
        return f"{func}({'DISTINCT ' if distinct else ''}CASE WHEN {condition} THEN {value} END)"


@pytest.fixture
def with_case_when(monkeypatch):
    """Registering a dialect is one registry entry: the contract-facing stages are not touched."""
    monkeypatch.setitem(DIALECTS, CaseWhenDuckDB.name, CaseWhenDuckDB())


def _contracts(contracts):
    """A, B, C, plus a distinct count and a per-metric filter under compare."""
    return {
        **contracts,
        "order_count_compare": mutated(contracts["B"], lambda c: c.update(metrics=[{"name": "order_count"}])),
        "filtered_compare": mutated(contracts["B"], lambda c: c["metrics"][0].update(
            filters=[{"field": "channel", "op": "=", "value": "Online"}])),
    }


@pytest.mark.parametrize("key", ["A", "B", "C", "order_count_compare", "filtered_compare"])
def test_ir_is_identical_across_dialects(key, semantic_model, contracts, with_case_when, monkeypatch):
    seen = {}
    for name, dialect in sorted(DIALECTS.items()):
        def spy(query, _name=name, _render=dialect.render):
            seen[_name] = query
            return _render(query)
        monkeypatch.setattr(dialect, "render", spy)
    for name in sorted(DIALECTS):
        compile_sql(semantic_model, _contracts(contracts)[key], name)
    assert sorted(seen) == ["case_when_duckdb", "duckdb", "postgres"]
    first = seen["duckdb"]
    assert all(query == first for query in seen.values())


@pytest.mark.parametrize("module", CONTRACT_STAGES)
def test_contract_stages_never_import_the_dialect_package(module):
    tree = ast.parse((PACKAGE / module).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert "dialects" not in (node.module or ""), f"{module} imports {node.module}"
        elif isinstance(node, ast.Import):
            assert all("dialects" not in a.name for a in node.names), f"{module} imports dialects"


def _run(con, sql):
    cursor = con.execute(sql)
    return [d[0] for d in cursor.description], cursor.fetchall()


@pytest.mark.parametrize("key", ["A", "B", "C", "order_count_compare", "filtered_compare"])
def test_case_when_dialect_gives_the_same_results(key, semantic_model, contracts, spec_db, with_case_when):
    contract = _contracts(contracts)[key]
    filter_sql = compile_sql(semantic_model, contract, "duckdb")
    case_sql = compile_sql(semantic_model, contract, "case_when_duckdb")
    if "FILTER" in filter_sql:
        assert case_sql != filter_sql and "FILTER" not in case_sql
    assert _run(spec_db, case_sql) == _run(spec_db, filter_sql)


def test_case_when_dialect_keeps_the_empty_sum_rules(semantic_model, contracts, spec_db, with_case_when):
    """The empty-sum rule under CASE WHEN: a period with no rows → 0 (not NULL), and a row with NULL revenue stays NULL."""
    spec_db.execute("INSERT INTO dim_store VALUES ('S6','Test S6','East'), ('S5','Test S5','Central');"
                    "INSERT INTO fact_sales VALUES ('O-500','2025-03-10','2025-03-10','S6','Retail',40),"
                    "('O-400','2026-06-20','2026-06-20','S5','Retail',NULL)")
    rows = _run(spec_db, compile_sql(semantic_model, contracts["B"], "case_when_duckdb"))[1]
    by_region = {r[0]: r[1:-1] for r in rows if not r[-1]}
    assert by_region["East"] == (40, 0, -40, -100)
    assert by_region["Central"] == (0, None, None, None)
    assert rows == _run(spec_db, compile_sql(semantic_model, contracts["B"], "duckdb"))[1]
