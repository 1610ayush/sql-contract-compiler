"""Stage 2: check a contract's shape and type it; knows neither the model nor any dialect."""
import math
import re
from dataclasses import dataclass
from typing import Any, Union

from .errors import (InvalidCompare, InvalidContract, InvalidFilterValue, UnsupportedFilterOperator,
                     UnsupportedTotals)
from .shape import check_list, check_object, check_str, json_type, quote_list

FILTER_OPS = ("!=", "<", "<=", "=", ">", ">=", "in")
COMPARE_OUTPUTS = ("delta", "pct_change", "values")
TOTALS = ("grand",)

Scalar = Union[str, int, float, bool]
Period = Union[str, int]

# Past signed 64-bit, DuckDB and Postgres read an integer literal as different types.
INT_MIN, INT_MAX = -(2 ** 63), 2 ** 63 - 1
JSON_TYPES = (bool, dict, float, int, list, str, type(None))
# A string the database could read as a number must be canonical, or "2025" and "02025" name one period.
NUMERIC_LOOKING = re.compile(r"\s*[+-]?(\d[\d_]*(\.\d*)?|\.\d+)([eE][+-]?\d+)?\s*")
CANONICAL_INTEGER = re.compile(r"-?(0|[1-9][0-9]*)")


@dataclass(frozen=True)
class Filter:
    """One parsed filter; `path` locates it in the contract."""
    field: str
    op: str
    value: Union[Scalar, tuple[Scalar, ...]]  # a tuple only for op "in"
    model: str | None                         # checked against the model in stage 3
    path: str


@dataclass(frozen=True)
class MetricRef:
    """A requested metric, with its alias and per-metric filters."""
    name: str
    alias: str | None  # the contract's "as"
    filters: tuple[Filter, ...]
    path: str


@dataclass(frozen=True)
class Compare:
    """A two-period comparison."""
    dimension: str
    periods: tuple[Period, ...]
    primary: Period
    outputs: tuple[str, ...]


@dataclass(frozen=True)
class Contract:
    """A shape-checked contract; names are resolved in stage 3."""
    metrics: tuple[MetricRef, ...]
    group_by: tuple[str, ...]
    filters: tuple[Filter, ...]
    compare: Compare | None
    totals: str | None


def parse_contract(raw: Any) -> Contract:
    """Validate a contract dict's shape and return it typed, with defaults filled in."""
    obj = check_object(raw, "contract", ("metrics",), ("compare", "filters", "group_by", "totals"), InvalidContract)

    metrics_raw = check_list(obj["metrics"], "metrics", InvalidContract)
    if not metrics_raw:
        raise InvalidContract("metrics", "needs at least one metric")
    metrics = tuple(_parse_metric(m, f"metrics[{i}]") for i, m in enumerate(metrics_raw))

    group_by = tuple(check_str(g, f"group_by[{i}]", InvalidContract)
                     for i, g in enumerate(check_list(obj.get("group_by", []), "group_by", InvalidContract)))
    filters = _parse_filters(obj.get("filters", []), "filters")
    compare = _parse_compare(obj["compare"]) if "compare" in obj else None
    totals = _parse_totals(obj["totals"], group_by) if "totals" in obj else None
    return Contract(metrics=metrics, group_by=group_by, filters=filters, compare=compare, totals=totals)


def _parse_metric(raw: Any, path: str) -> MetricRef:
    check_object(raw, path, ("name",), ("as", "filters"), InvalidContract)
    alias = check_str(raw["as"], f"{path}.as", InvalidContract) if "as" in raw else None
    return MetricRef(name=check_str(raw["name"], f"{path}.name", InvalidContract), alias=alias,
                     filters=_parse_filters(raw.get("filters", []), f"{path}.filters"), path=path)


def _parse_filters(raw: Any, path: str) -> tuple[Filter, ...]:
    return tuple(_parse_filter(f, f"{path}[{i}]") for i, f in enumerate(check_list(raw, path, InvalidContract)))


def _parse_filter(raw: Any, path: str) -> Filter:
    check_object(raw, path, ("field", "op", "value"), ("model",), InvalidContract)
    field = check_str(raw["field"], f"{path}.field", InvalidContract)
    op = check_str(raw["op"], f"{path}.op", InvalidContract)
    if op not in FILTER_OPS:
        raise UnsupportedFilterOperator(f"{path}.op", f"{op!r} is not supported (supported: {quote_list(FILTER_OPS)})")
    model = check_str(raw["model"], f"{path}.model", InvalidContract) if "model" in raw else None
    return Filter(field=field, op=op, value=_parse_value(raw["value"], op, f"{path}.value"), model=model, path=path)


def _parse_value(value: Any, op: str, path: str) -> Union[Scalar, tuple[Scalar, ...]]:
    """`in` takes a non-empty array of one JSON type; every other op takes one scalar."""
    if op != "in":
        if isinstance(value, list):
            raise InvalidFilterValue(path, f"op {op!r} needs a single value, got an array (use op 'in' for a list)")
        return _scalar(value, path)
    if not isinstance(value, list) or not value:
        got = "an empty array" if value == [] else json_type(value)
        raise InvalidFilterValue(path, f"op 'in' needs a non-empty array, got {got}")
    items = tuple(_scalar(v, f"{path}[{i}]") for i, v in enumerate(value))
    kinds = sorted({json_type(v) for v in items})
    if len(kinds) > 1:
        # Mixed types would rely on implicit casts that differ between databases.
        raise InvalidFilterValue(path, f"array mixes types ({', '.join(kinds)}); use one type")
    return items


def _scalar(value: Any, path: str) -> Scalar:
    """A value that has exactly one safe SQL literal."""
    if value is None:
        raise InvalidFilterValue(path, "null is not allowed: '= NULL' is never true in SQL, and there is no "
                                       "is-null operator")
    if type(value) is bool:
        # DuckDB silently matches nothing on `fiscal_year = TRUE`; Postgres raises.
        raise InvalidFilterValue(path, "boolean values are not supported: the semantic model declares no boolean "
                                       "dimensions, and DuckDB silently coerces TRUE/FALSE against a non-boolean "
                                       "column (fiscal_year = TRUE matches nothing)")
    _check_plain_json(value, (int, float, str), path, InvalidFilterValue,
                      "a filter value must be a string or a number")
    if type(value) is int:
        _check_int_range(value, path, InvalidFilterValue)
    if type(value) is float and not math.isfinite(value):
        raise InvalidFilterValue(path, f"{value!r} is not a finite number")
    if type(value) is str:
        _check_text(value, path, InvalidFilterValue)
    return value


def _check_plain_json(value: Any, allowed: tuple[type, ...], path: str, error: type, what: str) -> None:
    """Exactly the builtin types json.loads produces: a subclass can override the repr/str the renderer uses."""
    if type(value) not in allowed:
        got = json_type(value) if type(value) in JSON_TYPES else type(value).__name__
        raise error(path, f"{what}, got {got}")


def _check_int_range(value: int, path: str, error: type) -> None:
    if not INT_MIN <= value <= INT_MAX:
        raise error(path, "integer is outside the signed 64-bit range; databases read larger literals as "
                          "different types")


def _check_text(value: str, path: str, error: type) -> None:
    """Refuse NUL (truncates in some drivers) and lone surrogates (cannot be sent as UTF-8)."""
    if "\x00" in value:
        raise error(path, "string contains a NUL character")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise error(path, "string is not valid Unicode (it contains a lone surrogate)") from None


def _parse_compare(raw: Any) -> Compare:
    path = "compare"
    check_object(raw, path, ("dimension", "outputs", "periods", "primary"), (), InvalidContract)
    dimension = check_str(raw["dimension"], f"{path}.dimension", InvalidContract)

    periods_raw = check_list(raw["periods"], f"{path}.periods", InvalidContract)
    periods = tuple(_period(p, f"{path}.periods[{i}]") for i, p in enumerate(periods_raw))
    if len(periods) != 2:
        raise InvalidCompare(f"{path}.periods", f"needs exactly 2 periods, got {len(periods)}")
    if type(periods[0]) is not type(periods[1]):
        raise InvalidCompare(f"{path}.periods", f"periods mix strings and numbers {list(periods)!r}; use one type")
    if periods[0] == periods[1]:
        raise InvalidCompare(f"{path}.periods", f"period {periods[0]!r} is listed twice")

    primary = _period(raw["primary"], f"{path}.primary")
    # Type-aware: "2026" is not the period 2026.
    if not any(type(p) is type(primary) and p == primary for p in periods):
        raise InvalidCompare(f"{path}.primary", f"{primary!r} is not one of the periods {list(periods)!r}")

    outputs_raw = check_list(raw["outputs"], f"{path}.outputs", InvalidContract)
    if not outputs_raw:
        raise InvalidCompare(f"{path}.outputs", f"needs at least one of: {quote_list(COMPARE_OUTPUTS)}")
    outputs = []
    for i, out in enumerate(outputs_raw):
        out_path = f"{path}.outputs[{i}]"
        check_str(out, out_path, InvalidContract)
        if out not in COMPARE_OUTPUTS:
            raise InvalidCompare(out_path, f"{out!r} is not supported (supported: {quote_list(COMPARE_OUTPUTS)})")
        if out in outputs:
            raise InvalidCompare(out_path, f"{out!r} is listed twice")
        outputs.append(out)
    return Compare(dimension=dimension, periods=periods, primary=primary, outputs=tuple(outputs))


def _period(value: Any, path: str) -> Period:
    """A string or integer period; it becomes both a literal and part of a column name."""
    _check_plain_json(value, (int, str), path, InvalidCompare, "a period must be a string or an integer")
    if type(value) is int:
        _check_int_range(value, path, InvalidCompare)
    elif NUMERIC_LOOKING.fullmatch(value) and not CANONICAL_INTEGER.fullmatch(value):
        raise InvalidCompare(path, f"{value!r} looks numeric but is not in canonical form (like '2025' or '-5'); "
                                   f"the database reads it as a number, so it could name the same period as another "
                                   f"string")
    return value


def _parse_totals(raw: Any, group_by: tuple[str, ...]) -> str:
    totals = check_str(raw, "totals", InvalidContract)
    if totals not in TOTALS:
        raise UnsupportedTotals("totals", f"{totals!r} is not supported (supported: {quote_list(TOTALS)})")
    if not group_by:
        raise UnsupportedTotals("totals", "'grand' needs a non-empty group_by; omit totals for an ungrouped query")
    return totals
