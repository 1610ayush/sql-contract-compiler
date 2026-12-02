"""Interpreter discovery for `make`. Each test runs against a PATH of fake interpreters in a temp dir."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "find_python.sh"
NAMES = ("python3.14", "python3.13", "python3.12", "python3")
TOO_OLD = "#!/bin/sh\nexit 1\n"  # answers the version check with "too old"


def fake_bin(tmp_path: Path, good: tuple[str, ...] = (), uv: bool = False) -> Path:
    """Every name in NAMES is a too-old fake, except those in `good`, which run this (>= 3.12) interpreter."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in NAMES:
        path = bin_dir / name
        if name in good:
            path.symlink_to(sys.executable)
        else:
            path.write_text(TOO_OLD)
            path.chmod(0o755)
    uv_path = bin_dir / "uv"
    # `uv python find '>=3.12'` prints the interpreter's path; a uv that finds nothing exits non-zero.
    uv_path.write_text(f"#!/bin/sh\necho {sys.executable}\n" if uv else TOO_OLD)
    uv_path.chmod(0o755)
    return bin_dir


def find(bin_dir: Path) -> subprocess.CompletedProcess:
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    return subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True)


def test_newest_good_interpreter_wins(tmp_path):
    result = find(fake_bin(tmp_path, good=("python3.13", "python3.12")))
    assert (result.returncode, result.stdout.strip()) == (0, "python3.13")


def test_old_python3_is_skipped_for_python312(tmp_path):
    result = find(fake_bin(tmp_path, good=("python3.12",)))
    assert (result.returncode, result.stdout.strip()) == (0, "python3.12")


def test_plain_python3_is_used_when_it_is_new_enough(tmp_path):
    result = find(fake_bin(tmp_path, good=("python3",)))
    assert (result.returncode, result.stdout.strip()) == (0, "python3")


def test_uv_is_the_fallback(tmp_path):
    result = find(fake_bin(tmp_path, uv=True))
    assert (result.returncode, result.stdout.strip()) == (0, sys.executable)


def test_nothing_found_exits_non_zero(tmp_path):
    result = find(fake_bin(tmp_path))
    assert (result.returncode, result.stdout) == (1, "")


@pytest.mark.parametrize("override, expected", [(None, "python3.13"), ("/explicit/python", "/explicit/python")])
def test_make_uses_the_probe_unless_python_is_given(tmp_path, override, expected):
    """`make print-python` shows what `make setup` would use; PYTHON= wins over the probe."""
    bin_dir = fake_bin(tmp_path, good=("python3.13",))
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    args = ["make", "-s", "-C", str(ROOT), "print-python"] + ([f"PYTHON={override}"] if override else [])
    result = subprocess.run(args, env=env, capture_output=True, text=True)
    assert (result.returncode, result.stdout.strip()) == (0, expected), result.stderr


def test_make_explains_when_nothing_is_found(tmp_path):
    env = {"PATH": f"{fake_bin(tmp_path)}:/usr/bin:/bin"}
    result = subprocess.run(["make", "-s", "-C", str(ROOT), "print-python"], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert "need Python >= 3.12" in result.stdout + result.stderr
    assert "PYTHON=" in result.stdout + result.stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX shell and make")
def test_script_is_posix_sh():
    assert SCRIPT.read_text().startswith("#!/bin/sh\n")
