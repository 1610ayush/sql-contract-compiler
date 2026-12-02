"""Stage 3: resolve contract names against the model and build the dialect-free IR.

Global filters go to WHERE; per-metric filters stay inside their aggregate. Compare is a pivot of conditional
aggregates plus row-local derived columns; totals are a flag the renderer turns into GROUPING SETS.
"""
from .contract import Compare, Contract, Filter, MetricRef
from .errors import (CompareConflict, DuplicateOutputColumn, FilterModelMismatch, InvalidOutputName,
                     MixedFactDatasets)
from .ir import Aggregate, ColumnRef, Condition, Derived, GroupColumn, Predicate, Query
from .joins import plan_joins
from .model import Dimension, Metric, ModelIndex
from .shape import IDENTIFIER

TOTAL_FLAG = "is_total"


def plan(index: ModelIndex, contract: Contract) -> Query:
    """Build the IR for one contract."""
    metrics = [(ref, index.metric(ref.name, f"{ref.path}.name")) for ref in contract.metrics]
    fact = _fact_dataset([m for _, m in metrics])

    # (dataset, contract path) in contract order, so a join refusal names the first field that needed it.
    needed: list[tuple[str, str]] = []

    group_by = []
    for i, name in enumerate(contract.group_by):
        dim = index.dimension(name, f"group_by[{i}]")
        needed.append((dim.dataset, f"group_by[{i}]"))
        group_by.append(GroupColumn(dim.name, ColumnRef(dim.dataset, dim.column)))

    where = _condition(index, contract.filters, needed)

    compare_dim = None
    if contract.compare is not None:
        compare_dim = index.dimension(contract.compare.dimension, "compare.dimension")
        _check_compare_conflict(contract)
        needed.append((compare_dim.dataset, "compare.dimension"))
        # Read only the compared periods, so groups with data in neither period don't appear.
        where += (Predicate(_ref(compare_dim), "in", contract.compare.periods),)

    group_names = tuple(g.output_name for g in group_by)
    # (name, path, label) for every column produced, hidden ones included.
    produced: list[tuple[str, str, str]] = [(name, f"group_by[{i}]", f"group_by[{i}]")
                                            for i, name in enumerate(group_names)]
    aggregates: list[Aggregate] = []
    derived: list[Derived] = []
    outputs: list[str] = list(group_names)

    for ref, metric in metrics:
        if ref.alias is not None and not IDENTIFIER.fullmatch(ref.alias):
            raise InvalidOutputName(f"{ref.path}.as", f"{ref.alias!r} is not a valid column name "
                                                      f"(letters, digits, '_'; not starting with a digit)")
        name = ref.alias if ref.alias is not None else metric.name
        condition = _condition(index, ref.filters, needed)
        if contract.compare is None:
            aggregates.append(_aggregate(name, metric, condition, visible=True))
            produced.append((name, ref.path, ref.path))
            outputs.append(name)
            continue
        cols = _compare_columns(contract.compare, compare_dim, ref, metric, name, condition)
        aggregates += cols.aggregates
        derived += cols.derived
        produced += cols.produced
        outputs += cols.outputs

    total_flag = None
    if contract.totals is not None:
        total_flag = TOTAL_FLAG
        produced.append((TOTAL_FLAG, "totals", "the total-row flag"))
        outputs.append(TOTAL_FLAG)

    _check_unique_outputs(produced)

    return Query(
        fact=fact,
        joins=plan_joins(index, fact, tuple(needed)),
        where=where,
        group_by=tuple(group_by),
        aggregates=tuple(aggregates),
        outputs=tuple(outputs),
        order_by=group_names,
        derived=tuple(derived),
        total_flag=total_flag,
    )


class _CompareColumns:
    """What one metric contributes under compare."""

    def __init__(self) -> None:
        self.aggregates: list[Aggregate] = []
        self.derived: list[Derived] = []
        self.produced: list[tuple[str, str, str]] = []
        self.outputs: list[str] = []


def _compare_columns(compare: Compare, dim: Dimension, ref: MetricRef, metric: Metric, name: str,
                     condition: Condition) -> _CompareColumns:
    cols = _CompareColumns()
    show_values = "values" in compare.outputs  # always computed, shown only when asked
    by_period: dict[int, str] = {}
    for j, period in enumerate(compare.periods):
        column = f"{name}_{period}"
        if not IDENTIFIER.fullmatch(column):
            raise InvalidOutputName(f"compare.periods[{j}]", f"column {column!r} is not a valid name "
                                                             f"(letters, digits, '_'; not starting with a digit)")
        by_period[j] = column
        period_condition = condition + (Predicate(_ref(dim), "=", period),)
        cols.aggregates.append(_aggregate(column, metric, period_condition, visible=show_values))
        cols.produced.append((column, ref.path, f"{ref.path} period {period!r}"))
        if show_values:
            cols.outputs.append(column)

    # "2026" and 2026 are different periods, as in stage 2.
    primary_j = next(j for j, p in enumerate(compare.periods)
                     if type(p) is type(compare.primary) and p == compare.primary)
    primary, other = by_period[primary_j], by_period[1 - primary_j]
    for kind in ("delta", "pct_change"):
        if kind in compare.outputs:
            column = f"{name}_{kind}"
            cols.derived.append(Derived(column, kind, primary, other))
            cols.produced.append((column, ref.path, f"{ref.path} {kind}"))
            cols.outputs.append(column)
    return cols


def _aggregate(name: str, metric: Metric, condition: Condition, visible: bool) -> Aggregate:
    return Aggregate(
        output_name=name,
        func=metric.agg,
        column=ColumnRef(metric.dataset, metric.column),
        condition=condition,
        zero_if_no_rows=metric.measure_class == "additive",
        visible=visible,
    )


def _ref(dim: Dimension) -> ColumnRef:
    return ColumnRef(dim.dataset, dim.column)


def _check_compare_conflict(contract: Contract) -> None:
    """Grouping or filtering on the compare dimension would blank or split the period columns."""
    name = contract.compare.dimension
    places = [f"group_by[{i}]" for i, g in enumerate(contract.group_by) if g == name]
    places += [f"{f.path}.field" for f in contract.filters if f.field == name]
    places += [f"{f.path}.field" for ref in contract.metrics for f in ref.filters if f.field == name]
    if places:
        raise CompareConflict("compare.dimension", f"{name!r} is also in {places[0]}; the compare dimension may "
                                                   f"not be grouped by or filtered on")


def _fact_dataset(metrics: list[Metric]) -> str:
    """One fact dataset per query."""
    datasets = sorted({m.dataset for m in metrics})
    if len(datasets) > 1:
        raise MixedFactDatasets("metrics", f"metrics use datasets {', '.join(datasets)}; one fact dataset per query")
    return datasets[0]


def _condition(index: ModelIndex, filters: tuple[Filter, ...], needed: list[tuple[str, str]]) -> Condition:
    predicates = []
    for f in filters:
        dim = index.dimension(f.field, f"{f.path}.field")
        if f.model is not None and f.model != dim.dataset:
            raise FilterModelMismatch(f"{f.path}.model", f"{f.model!r}, but {f.field!r} belongs to {dim.dataset!r}")
        needed.append((dim.dataset, f"{f.path}.field"))
        predicates.append(Predicate(_ref(dim), f.op, f.value))
    return tuple(predicates)


def _check_unique_outputs(produced: list[tuple[str, str, str]]) -> None:
    """Case-insensitive, because DuckDB treats even quoted identifiers that way."""
    seen: dict[str, str] = {}
    for name, path, label in produced:
        first = seen.get(name.lower())
        if first is not None:
            raise DuplicateOutputColumn(path, f"output column {name!r} is produced twice ({first}, {label})")
        seen[name.lower()] = label
