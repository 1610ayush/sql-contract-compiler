"""Static purity check of the generation path: an import allowlist plus banned builtins."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "contract_compiler"
ALLOWED_MODULES = {"collections", "dataclasses", "math", "re", "types", "typing"}
BANNED_BUILTINS = {"__import__", "compile", "eval", "exec", "hash", "id", "input", "open", "globals", "vars"}


def _modules():
    for path in sorted(PACKAGE.rglob("*.py")):
        yield path.relative_to(PACKAGE.parent), ast.parse(path.read_text())


def test_imports_are_on_the_allowlist():
    found = []
    for name, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found += [(name, a.name) for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:  # relative imports stay inside the package
                found.append((name, node.module))
    bad = [f"{n}: {m}" for n, m in found if m.split(".")[0] not in ALLOWED_MODULES]
    assert bad == []


def test_no_banned_builtins_are_called():
    bad = [f"{name}:{node.lineno} {node.func.id}" for name, tree in _modules() for node in ast.walk(tree)
           if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in BANNED_BUILTINS]
    assert bad == []


def test_the_check_would_catch_a_clock_import():
    """The allowlist test is only convincing if it can fail."""
    tree = ast.parse("import time\nfrom datetime import datetime\nimport random")
    mods = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    mods += [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert {m for m in mods if m.split(".")[0] not in ALLOWED_MODULES} == {"time", "datetime", "random"}
