"""Exact SQL strings, so any change to generated SQL is a reviewed diff; each also matches ARCHITECTURE.md §5."""
from pathlib import Path

import pytest

from contract_compiler import compile_sql

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden"


def _architecture_block(key: str) -> str:
    section = (ROOT / "docs" / "ARCHITECTURE.md").read_text().split(f"**{key}** →")[1]
    return section.split("```sql\n")[1].split("```")[0]


@pytest.mark.parametrize("dialect", ["duckdb", "postgres"])
@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_golden(key, dialect, semantic_model, contracts):
    sql = compile_sql(semantic_model, contracts[key], dialect)
    assert sql + "\n" == (GOLDEN / dialect / f"contract_{key.lower()}.sql").read_text()


@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_postgres_spells_the_spec_contracts_like_duckdb(key, semantic_model, contracts):
    """A, B and C render identically on both dialects; a new Postgres-only spelling must update this."""
    assert compile_sql(semantic_model, contracts[key], "postgres") == compile_sql(semantic_model, contracts[key], "duckdb")


@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_matches_architecture_doc(key, semantic_model, contracts):
    assert compile_sql(semantic_model, contracts[key], "duckdb") + "\n" == _architecture_block(key)
