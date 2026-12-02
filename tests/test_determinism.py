"""Same input -> byte-identical SQL: repeated calls, different PYTHONHASHSEED values, and equal to the goldens."""
import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from contract_compiler import compile_sql

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden"
DIALECTS = ("duckdb", "postgres")
KEYS = ("a", "b", "c")
SEEDS = ("0", "1", "2", "3", "42", "4294967295")  # 4294967295 is the largest seed Python accepts
SNIPPET = """
import hashlib, json
from contract_compiler import compile_sql
f = "tests/fixtures/"
model = json.load(open(f + "semantic_model.json"))
for dialect in ("duckdb", "postgres"):
    for key in "abc":
        sql = compile_sql(model, json.load(open(f + f"contract_{key}.json")), dialect)
        print(dialect, key, hashlib.sha256((sql + "\\n").encode()).hexdigest())
"""


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_thousand_calls_are_byte_identical(key, dialect, semantic_model, contracts):
    first = compile_sql(semantic_model, contracts[key], dialect)
    assert all(compile_sql(semantic_model, contracts[key], dialect) == first for _ in range(1000))


def _golden_hashes() -> str:
    return "".join(f"{d} {k} {hashlib.sha256((GOLDEN / d / f'contract_{k}.sql').read_bytes()).hexdigest()}\n"
                   for d in DIALECTS for k in KEYS)


def test_identical_across_hash_seeds_and_equal_to_golden():
    golden = _golden_hashes()
    for seed in SEEDS:
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run([sys.executable, "-c", SNIPPET], cwd=ROOT, env=env, capture_output=True, text=True,
                              check=True)
        assert done.stdout == golden, f"PYTHONHASHSEED={seed}"


def _reordered(value):
    """Every dict, at any depth, with keys reversed; list order is meaning, so it is kept."""
    if isinstance(value, dict):
        return {k: _reordered(value[k]) for k in reversed(list(value))}
    if isinstance(value, list):
        return [_reordered(v) for v in value]
    return value


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("key", ["A", "B", "C"])
def test_key_and_model_list_order_do_not_matter(key, dialect, semantic_model, contracts):
    model = {k: [_reordered(item) for item in reversed(v)] for k, v in reversed(list(semantic_model.items()))}
    sql = compile_sql(model, _reordered(contracts[key]), dialect)
    assert sql + "\n" == (GOLDEN / dialect / f"contract_{key.lower()}.sql").read_text()
