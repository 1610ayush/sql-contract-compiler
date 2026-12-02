"""The error taxonomy matches ARCHITECTURE.md §8, and every class has an input that raises exactly it."""
import pickle
import re
from pathlib import Path

import pytest

from contract_compiler import errors
from contract_compiler import compile_sql
from contract_compiler.errors import ContractCompileError, UnknownMetric

from helpers import mutated

ARCHITECTURE = Path(__file__).resolve().parent.parent / "docs" / "ARCHITECTURE.md"


def _documented_classes() -> list[str]:
    section = ARCHITECTURE.read_text().split("## 8. Error taxonomy")[1].split("\n## ")[0]
    return sorted(n for n in re.findall(r"^\| ([A-Z][A-Za-z]+) \|", section, flags=re.M) if n != "Error")


def _defined_classes() -> list[str]:
    return sorted(name for name, obj in vars(errors).items()
                  if isinstance(obj, type) and issubclass(obj, ContractCompileError) and obj is not ContractCompileError)


def test_taxonomy_matches_architecture():
    documented = _documented_classes()
    assert len(documented) == 19
    assert _defined_classes() == documented


def test_message_is_path_then_detail_and_survives_pickling():
    err = UnknownMetric("metrics[1].name", "unknown metric 'x'")
    assert str(err) == "metrics[1].name: unknown metric 'x'"
    copy = pickle.loads(pickle.dumps(err))
    assert (type(copy), copy.path, copy.detail) == (UnknownMetric, err.path, err.detail)


def _edge(frm, frm_col, to, to_col, cardinality="many_to_one"):
    return {"from": frm, "from_column": frm_col, "to": to, "to_column": to_col, "cardinality": cardinality}


def _add_dim(dataset, *edges):
    def change(m):
        m["datasets"].append({"name": dataset})
        m["dimensions"].append({"name": "x", "model": dataset})
        m["relationships"].extend(edges)
    return change


def _group_by_x(c):
    c["group_by"] = ["x"]


def _add_returns(m):
    m["datasets"].append({"name": "fact_returns"})
    m["metrics"].append({"name": "refunds", "agg": "sum", "expression": "amount", "model": "fact_returns",
                         "measure_class": "additive"})


def _nothing(_):
    pass


REFUSALS = [
    ("InvalidSemanticModel", lambda m: m.update(extra=1), _nothing, "duckdb"),
    ("UnsupportedAggregation", lambda m: m["metrics"][0].update(agg="avg"), _nothing, "duckdb"),
    ("UnsupportedMetricExpression", lambda m: m["metrics"][0].update(expression="revenue * 2"), _nothing, "duckdb"),
    ("InvalidContract", _nothing, lambda c: c.update(filter=c.pop("filters")), "duckdb"),
    ("UnsupportedFilterOperator", _nothing, lambda c: c["filters"][0].update(op="like"), "duckdb"),
    ("InvalidFilterValue", _nothing, lambda c: c["filters"][0].update(value=None), "duckdb"),
    ("UnsupportedTotals", _nothing, lambda c: c.update(totals="grand"), "duckdb"),
    ("InvalidCompare", _nothing, lambda c: c.update(compare={"dimension": "fiscal_year", "periods": ["2025"],
                                                             "primary": "2025", "outputs": ["values"]}), "duckdb"),
    ("UnknownMetric", _nothing, lambda c: c["metrics"][0].update(name="revenue"), "duckdb"),
    ("UnknownDimension", _nothing, lambda c: c.update(group_by=["country"]), "duckdb"),
    ("FilterModelMismatch", _nothing, lambda c: c["filters"][0].update(model="fact_sales"), "duckdb"),
    ("CompareConflict", _nothing, lambda c: c.update(compare={"dimension": "fiscal_year", "periods": [2025, 2026],
                                                              "primary": 2026, "outputs": ["delta"]}), "duckdb"),
    ("DuplicateOutputColumn", _nothing, lambda c: c["metrics"].append(dict(c["metrics"][0])), "duckdb"),
    ("InvalidOutputName", _nothing, lambda c: c["metrics"][0].update({"as": "r" * 64}), "postgres"),
    ("MixedFactDatasets", _add_returns, lambda c: c["metrics"].append({"name": "refunds"}), "duckdb"),
    ("NoJoinPath", _add_dim("dim_x"), _group_by_x, "duckdb"),
    ("AmbiguousJoinPath", lambda m: m["relationships"].append(_edge("fact_sales", "ship_date", "dim_calendar", "date")),
     _nothing, "duckdb"),
    ("FanOutJoinPath", _add_dim("dim_x", _edge("fact_sales", "order_id", "dim_x", "order_id", "many_to_many")),
     _group_by_x, "duckdb"),
    ("UnknownDialect", _nothing, _nothing, "mysql"),
]


def test_every_class_has_a_refusal_case():
    assert sorted(name for name, *_ in REFUSALS) == _defined_classes()


@pytest.mark.parametrize("name, change_model, change_contract, dialect", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_refusal_raises_exactly_its_class(semantic_model, contracts, name, change_model, change_contract, dialect):
    model, contract = mutated(semantic_model, change_model), mutated(contracts["A"], change_contract)
    with pytest.raises(ContractCompileError) as info:
        compile_sql(model, contract, dialect)
    assert type(info.value).__name__ == name, str(info.value)
