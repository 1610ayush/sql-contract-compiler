"""Dialect-free query IR: what to compute, never how to spell it."""
from dataclasses import dataclass
from typing import Union

Scalar = Union[str, int, float, bool]


@dataclass(frozen=True)
class ColumnRef:
    """A column of a dataset. The dataset name is also the table alias."""
    dataset: str
    column: str


@dataclass(frozen=True)
class Predicate:
    """`column op value`. `op` is a contract operator; `value` is a tuple only for `in`."""
    column: ColumnRef
    op: str
    value: Union[Scalar, tuple[Scalar, ...]]


Condition = tuple[Predicate, ...]  # ANDed; empty means "every row"


@dataclass(frozen=True)
class Join:
    """LEFT JOIN, so attaching a dimension never drops facts. `depth` orders joins."""
    dataset: str
    from_dataset: str
    from_column: str
    to_column: str
    depth: int


@dataclass(frozen=True)
class GroupColumn:
    output_name: str
    column: ColumnRef


@dataclass(frozen=True)
class Aggregate:
    """One aggregate over base fact rows; `condition` is per-metric, `zero_if_no_rows` makes an empty additive sum 0, not NULL."""
    output_name: str
    func: str
    column: ColumnRef
    condition: Condition
    zero_if_no_rows: bool
    visible: bool


@dataclass(frozen=True)
class Derived:
    """Row-local delta or pct_change over two base columns, so a total row's pct uses its own cells."""
    output_name: str
    kind: str
    primary: str
    other: str


@dataclass(frozen=True)
class Query:
    """One base CTE plus an outer projection; `total_flag` names the grand-total marker column."""
    fact: str
    joins: tuple[Join, ...]
    where: Condition
    group_by: tuple[GroupColumn, ...]
    aggregates: tuple[Aggregate, ...]
    outputs: tuple[str, ...]
    order_by: tuple[str, ...]
    derived: tuple[Derived, ...] = ()
    total_flag: str | None = None
