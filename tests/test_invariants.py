"""Compiler-bug guards must survive `python -O`, which strips `assert`."""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SNIPPET = """
import sys
from contract_compiler.dialects.duckdb import DuckDBDialect
from contract_compiler.ir import Query
assert False, "never seen: -O strips this line"
bad = Query(fact="f", joins=(), where=(), group_by=(), aggregates=(), outputs=("nope",), order_by=())
try:
    DuckDBDialect().render(bad)
except AssertionError as e:
    print("raised", sys.flags.optimize, e)
"""


def test_no_assert_statements_in_the_compiler():
    found = [f"{path.relative_to(ROOT)}:{node.lineno}"
             for path in sorted((ROOT / "contract_compiler").rglob("*.py"))
             for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Assert)]
    assert found == []


def test_outer_select_invariant_still_raises_under_python_O():
    done = subprocess.run([sys.executable, "-O", "-c", SNIPPET], cwd=ROOT, capture_output=True, text=True, check=True)
    assert done.stdout.startswith("raised 1 outer SELECT names 'nope'"), done.stdout + done.stderr
