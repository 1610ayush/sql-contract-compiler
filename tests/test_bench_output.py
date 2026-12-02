"""`make bench` prints only; `make bench WRITE=1` rewrites docs/BENCHMARK.md."""
import pytest

from scripts import bench

FAKE = {"p50": 1.0, "p95": 2.0, "p99": 3.0, "max": 4.0}


@pytest.fixture
def stubbed(monkeypatch, tmp_path):
    monkeypatch.setattr(bench, "time_calls", lambda fn: FAKE)
    monkeypatch.setattr(bench, "cold", lambda key, dialect: (5.0, 6.0, 7.0))
    monkeypatch.setattr(bench, "OUT", tmp_path / "BENCHMARK.md")
    monkeypatch.delenv("WRITE", raising=False)
    return tmp_path / "BENCHMARK.md"


def test_bench_prints_and_leaves_the_file_alone_by_default(stubbed, capsys):
    assert bench.main() == 0
    assert not stubbed.exists()
    assert "# Benchmark: contract in → SQL string out" in capsys.readouterr().out


def test_bench_writes_the_file_with_write_1(stubbed, monkeypatch, capsys):
    monkeypatch.setenv("WRITE", "1")
    assert bench.main() == 0
    assert "| A | duckdb | 1.0 | 2.0 | 3.0 | 4.0 |" in stubbed.read_text()
