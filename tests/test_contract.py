"""Stage 2: the spec's contracts parse; malformed contracts are refused with a named error."""
import math

import pytest

from contract_compiler.contract import Compare, Filter, MetricRef, parse_contract
from contract_compiler.errors import (InvalidCompare, InvalidContract, InvalidFilterValue, UnsupportedFilterOperator,
                                      UnsupportedTotals)

from helpers import assert_refused, mutated


def test_contract_a_parses(contracts):
    c = parse_contract(contracts["A"])
    assert c.metrics == (
        MetricRef("total_revenue", "online_rev",
                  (Filter("channel", "=", "Online", "fact_sales", "metrics[0].filters[0]"),), "metrics[0]"),
        MetricRef("total_revenue", None, (), "metrics[1]"),
    )
    assert c.group_by == ()
    assert c.filters == (Filter("fiscal_year", "=", 2026, "dim_calendar", "filters[0]"),)
    assert (c.compare, c.totals) == (None, None)


def test_contract_b_parses(contracts):
    c = parse_contract(contracts["B"])
    assert c.group_by == ("region",)
    assert c.compare == Compare("fiscal_year", ("2025", "2026"), "2026", ("values", "delta", "pct_change"))
    assert c.totals == "grand"
    assert c.filters == ()


def test_contract_c_parses(contracts):
    c = parse_contract(contracts["C"])
    assert c.metrics == (MetricRef("order_count", None, (), "metrics[0]"),)
    assert (c.group_by, c.totals, c.compare) == (("region",), "grand", None)


def test_defaults_when_optional_keys_are_omitted():
    c = parse_contract({"metrics": [{"name": "total_revenue"}]})
    assert (c.group_by, c.filters, c.compare, c.totals) == ((), (), None, None)


def test_supported_values_are_kept_with_their_json_type():
    """Literals keep their JSON type; `in` becomes a tuple."""
    filters = [{"field": "f", "op": "in", "value": [1, 2.5]}, {"field": "f", "op": "!=", "value": 7},
               {"field": "f", "op": ">=", "value": "it's"}]
    c = parse_contract({"metrics": [{"name": "m"}], "filters": filters})
    assert [f.value for f in c.filters] == [(1, 2.5), 7, "it's"]


def _filter(value, op="="):
    return {"metrics": [{"name": "total_revenue"}], "filters": [{"field": "channel", "op": op, "value": value}]}


B_COMPARE = lambda change: lambda c: change(c["compare"])  # noqa: E731  (apply a change to contract B's compare)

CONTRACT_REFUSALS = [
    # (id, base, change, error, path, fragments)
    ("typo'd top key", "A", lambda c: c.update(filter=c.pop("filters")), InvalidContract, "contract",
     ["unknown key 'filter'", "allowed: compare, filters, group_by, metrics, totals"]),
    ("missing metrics", "C", lambda c: c.pop("metrics"), InvalidContract, "contract",
     ["missing required key 'metrics'"]),
    ("empty metrics", "C", lambda c: c.update(metrics=[]), InvalidContract, "metrics", ["at least one metric"]),
    ("metric name not a string", "A", lambda c: c["metrics"][1].update(name=5), InvalidContract,
     "metrics[1].name", ["expected a string, got number"]),
    ("unknown metric key", "A", lambda c: c["metrics"][0].update(alias=c["metrics"][0].pop("as")), InvalidContract,
     "metrics[0]", ["unknown key 'alias'", "allowed: as, filters, name"]),
    ("alias null", "A", lambda c: c["metrics"][0].update({"as": None}), InvalidContract, "metrics[0].as",
     ["expected a string, got null"]),
    ("group_by not a list", "C", lambda c: c.update(group_by="region"), InvalidContract, "group_by",
     ["expected an array, got string"]),
    ("group_by entry not a string", "C", lambda c: c.update(group_by=["region", 1]), InvalidContract,
     "group_by[1]", ["expected a string"]),
    ("filter missing value", "A", lambda c: c["filters"][0].pop("value"), InvalidContract, "filters[0]",
     ["missing required key 'value'"]),
    ("per-metric filter unknown key", "A", lambda c: c["metrics"][0]["filters"][0].update(dataset="x"),
     InvalidContract, "metrics[0].filters[0]", ["unknown key 'dataset'"]),
    ("compare missing key", "B", B_COMPARE(lambda k: k.pop("outputs")), InvalidContract, "compare",
     ["missing required key 'outputs'"]),
    ("compare null", "B", lambda c: c.update(compare=None), InvalidContract, "compare",
     ["expected an object, got null"]),
    ("totals not a string", "C", lambda c: c.update(totals=True), InvalidContract, "totals",
     ["expected a string, got boolean"]),
    ("filter op unsupported", "A", lambda c: c["filters"][0].update(op="like"), UnsupportedFilterOperator,
     "filters[0].op", ["'like' is not supported", "supported: !=, <, <=, =, >, >=, in"]),
    ("per-metric op unsupported", "A", lambda c: c["metrics"][0]["filters"][0].update(op="=="),
     UnsupportedFilterOperator, "metrics[0].filters[0].op", ["'==' is not supported"]),
    ("totals unsupported", "C", lambda c: c.update(totals="rollup"), UnsupportedTotals, "totals",
     ["'rollup' is not supported", "supported: grand"]),
    ("grand without group_by", "C", lambda c: c.update(group_by=[]), UnsupportedTotals, "totals",
     ["needs a non-empty group_by"]),
    ("three periods", "B", B_COMPARE(lambda k: k.update(periods=["2024", "2025", "2026"])), InvalidCompare,
     "compare.periods", ["exactly 2 periods, got 3"]),
    ("duplicate period", "B", B_COMPARE(lambda k: k.update(periods=["2026", "2026"])), InvalidCompare,
     "compare.periods", ["'2026' is listed twice"]),
    ("mixed period types", "B", B_COMPARE(lambda k: k.update(periods=[2025, "2026"])), InvalidCompare,
     "compare.periods", ["mix strings and numbers"]),
    ("period is a float", "B", B_COMPARE(lambda k: k["periods"].__setitem__(0, 2025.0)), InvalidCompare,
     "compare.periods[0]", ["string or an integer, got number"]),
    ("primary not a period", "B", B_COMPARE(lambda k: k.update(primary="2027")), InvalidCompare,
     "compare.primary", ["'2027' is not one of the periods ['2025', '2026']"]),
    ("primary has the wrong type", "B", B_COMPARE(lambda k: k.update(primary=2026)), InvalidCompare,
     "compare.primary", ["2026 is not one of the periods"]),
    ("empty outputs", "B", B_COMPARE(lambda k: k.update(outputs=[])), InvalidCompare, "compare.outputs",
     ["at least one of: delta, pct_change, values"]),
    ("unknown output", "B", B_COMPARE(lambda k: k.update(outputs=["values", "ratio"])), InvalidCompare,
     "compare.outputs[1]", ["'ratio' is not supported"]),
    ("duplicate output", "B", B_COMPARE(lambda k: k.update(outputs=["delta", "delta"])), InvalidCompare,
     "compare.outputs[1]", ["'delta' is listed twice"]),
]


@pytest.mark.parametrize("base, change, error, path, fragments", [r[1:] for r in CONTRACT_REFUSALS],
                         ids=[r[0] for r in CONTRACT_REFUSALS])
def test_contract_refusals(contracts, base, change, error, path, fragments):
    contract = mutated(contracts[base], change)
    assert_refused(lambda: parse_contract(contract), error, path, *fragments)


def test_contract_root_must_be_an_object():
    assert_refused(lambda: parse_contract([]), InvalidContract, "contract", "expected an object, got array")


VALUE_REFUSALS = [
    # (id, value, op, path, fragments)
    ("null", None, "=", "filters[0].value", ["null is not allowed"]),
    ("NaN", math.nan, "=", "filters[0].value", ["not a finite number"]),
    ("infinity", math.inf, "<", "filters[0].value", ["not a finite number"]),
    ("object", {"a": 1}, "=", "filters[0].value", ["got object"]),
    ("NUL character", "On\x00line", "=", "filters[0].value", ["NUL character"]),
    ("list with scalar op", ["Online"], "=", "filters[0].value", ["needs a single value", "use op 'in'"]),
    ("scalar with in", "Online", "in", "filters[0].value", ["needs a non-empty array, got string"]),
    ("empty in", [], "in", "filters[0].value", ["got an empty array"]),
    ("mixed in", ["Online", 1], "in", "filters[0].value", ["mixes types (number, string)"]),
    ("null inside in", ["Online", None], "in", "filters[0].value[1]", ["null is not allowed"]),
    # DuckDB silently matches nothing on `fiscal_year = TRUE`.
    ("boolean", True, "=", "filters[0].value", ["boolean values are not supported", "no boolean dimensions",
                                                "DuckDB silently coerces"]),
    ("boolean false", False, "!=", "filters[0].value", ["boolean values are not supported"]),
    ("boolean inside in", [True, False], "in", "filters[0].value[0]", ["boolean values are not supported"]),
]


@pytest.mark.parametrize("value, op, path, fragments", [r[1:] for r in VALUE_REFUSALS],
                         ids=[r[0] for r in VALUE_REFUSALS])
def test_filter_value_refusals(value, op, path, fragments):
    assert_refused(lambda: parse_contract(_filter(value, op)), InvalidFilterValue, path, *fragments)


def _periods(first, second):
    return {"metrics": [{"name": "m"}], "compare": {"dimension": "d", "periods": [first, second], "primary": second,
                                                     "outputs": ["values"]}}


@pytest.mark.parametrize("period", ["02025", " 2025", "2025 ", "+2025", "-02025", "2025.0", "2e3", "2_025", "２０２５"])
def test_non_canonical_numeric_period_is_refused(period):
    """"2025" and "02025" would name the same period, making every delta 0."""
    assert_refused(lambda: parse_contract(_periods("2025", period)), InvalidCompare, "compare.periods[1]",
                   f"{period!r} looks numeric but is not in canonical form")


@pytest.mark.parametrize("period", ["2026", "0", "-5", "2025-01", "2025-Q1", "Q1", "FY26", "a", ""])
def test_canonical_and_non_numeric_periods_are_kept(period):
    assert parse_contract(_periods("2025", period)).compare.periods == ("2025", period)
