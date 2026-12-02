"""Shared fixtures: the spec's semantic model, contracts and data (guarded by test_fixtures.py)."""
import json
from pathlib import Path

import duckdb
import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def semantic_model() -> dict:
    return load_json("semantic_model.json")


@pytest.fixture
def contracts() -> dict[str, dict]:
    return {key: load_json(f"contract_{key.lower()}.json") for key in ("A", "B", "C")}


@pytest.fixture
def spec_db():
    """A fresh in-memory DuckDB per test, so no test can leak rows into another."""
    con = duckdb.connect(":memory:")
    con.execute((FIXTURES / "spec_data.sql").read_text())
    yield con
    con.close()
