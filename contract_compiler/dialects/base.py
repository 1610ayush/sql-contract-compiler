"""Shared renderer: IR -> SQL text. Anything a warehouse spells differently is a small overridable method."""
import math

from ..ir import Aggregate, Condition, Derived, Predicate, Query, Scalar

INDENT = "  "
COMPARISON = {"=": "=", "!=": "<>", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


class Dialect:
    """Base renderer; its spellings are DuckDB's."""
    name = "base"

    def quote(self, identifier: str) -> str:
        """Always quoted: `date` is reserved, and quoting keeps case."""
        return '"' + identifier.replace('"', '""') + '"'

    def literal(self, value: Scalar) -> str:
        """A literal of the value's JSON type."""
        if isinstance(value, bool):  # before int: bool subclasses int; refused upstream today
            return "TRUE" if value else "FALSE"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError(f"cannot render non-finite number {value!r}")
            return repr(value)
        if isinstance(value, str):
            return "'" + value.replace("'", "''") + "'"
        # No NULL literal: `x = NULL` is never true, so stage 2 refuses nulls.
        raise TypeError(f"cannot render a literal of type {type(value).__name__}")

    def conditional_aggregate(self, func: str, arg: str | None, distinct: bool, condition: str | None) -> str:
        """`FUNC([DISTINCT] arg)` over rows matching `condition`; `arg` None means `*`."""
        inner = "*" if arg is None else ("DISTINCT " if distinct else "") + arg
        call = f"{func}({inner})"
        return call if condition is None else f"{call} FILTER (WHERE {condition})"

    def sort_key(self, quoted_column: str) -> str:
        """NULLS LAST written out, never left to a dialect default."""
        return f"{quoted_column} ASC NULLS LAST"

    def delta(self, primary: str, other: str) -> str:
        """Primary minus other."""
        return f"{primary} - {other}"

    def pct_change(self, primary: str, other: str) -> str:
        """Percent change, unrounded; NULL on a 0/NULL base.

        `100.0 *` avoids integer division on Postgres. ABS(base) gives the result the sign of the change, so a loss
        going -100 -> -50 reads +50%."""
        return f"100.0 * ({primary} - {other}) / NULLIF(ABS({other}), 0)"

    def grouping_flag(self, quoted_column: str) -> str:
        """True only on the grand-total row; unlike `IS NULL`, it can't match a real NULL group."""
        return f"GROUPING({quoted_column}) = 1"

    def render(self, query: Query) -> str:
        """The one query shape: aggregate in CTE "base", project in an outer SELECT."""
        _check_outer_select(query)
        q = self.quote
        items = [f"{self.column(g.column)} AS {q(g.output_name)}" for g in query.group_by]
        items += [f"{self.aggregate(a)} AS {q(a.output_name)}" for a in query.aggregates]
        if query.total_flag is not None:
            items.append(f"{self.grouping_flag(self.column(query.group_by[0].column))} AS {q(query.total_flag)}")
        lines = ['WITH "base" AS (', f"{INDENT}SELECT"]
        lines += [f"{INDENT * 2}{item}{',' if i < len(items) - 1 else ''}" for i, item in enumerate(items)]
        lines.append(f"{INDENT}FROM {q(query.fact)}")
        lines += [f"{INDENT}LEFT JOIN {q(j.dataset)} ON {q(j.from_dataset)}.{q(j.from_column)} = "
                  f"{q(j.dataset)}.{q(j.to_column)}" for j in query.joins]
        if query.where:
            lines.append(f"{INDENT}WHERE {self.condition(query.where)}")
        if query.group_by:
            cols = ", ".join(self.column(g.column) for g in query.group_by)
            # The () set re-aggregates all base rows, so a distinct count is recounted, not summed.
            group = f"GROUPING SETS (({cols}), ())" if query.total_flag is not None else cols
            lines.append(f"{INDENT}GROUP BY {group}")
        lines.append(")")
        lines += self.outer_select(query)
        lines.append('FROM "base"')
        keys = [f"{q(query.total_flag)} ASC"] if query.total_flag is not None else []  # total row last
        keys += [self.sort_key(q(name)) for name in query.order_by]
        if keys:
            lines.append(f"ORDER BY {', '.join(keys)}")
        return "\n".join(lines)

    def outer_select(self, query: Query) -> list[str]:
        """Base columns and row-local arithmetic only, so a total row's pct uses its own cells."""
        derived = {d.output_name: d for d in query.derived}
        items = [self.derived(derived[name]) + f" AS {self.quote(name)}" if name in derived else self.quote(name)
                 for name in query.outputs]
        if not any(name in derived for name in query.outputs):
            return [f"SELECT {', '.join(items)}"]
        return ["SELECT"] + [f"{INDENT}{item}{',' if i < len(items) - 1 else ''}" for i, item in enumerate(items)]

    def derived(self, d: Derived) -> str:
        primary, other = self.quote(d.primary), self.quote(d.other)
        if d.kind == "delta":
            return self.delta(primary, other)
        if d.kind == "pct_change":
            return self.pct_change(primary, other)
        raise ValueError(f"unknown derived column kind {d.kind!r}")

    def column(self, ref) -> str:
        return f"{self.quote(ref.dataset)}.{self.quote(ref.column)}"

    def condition(self, condition: Condition) -> str:
        return " AND ".join(self.predicate(p) for p in condition)

    def predicate(self, p: Predicate) -> str:
        if p.op == "in":
            return f"{self.column(p.column)} IN ({', '.join(self.literal(v) for v in p.value)})"
        return f"{self.column(p.column)} {COMPARISON[p.op]} {self.literal(p.value)}"

    def aggregate(self, a: Aggregate) -> str:
        arg = self.column(a.column)
        cond = self.condition(a.condition) if a.condition else None
        if a.func == "count_distinct":
            return self.conditional_aggregate("COUNT", arg, True, cond)
        if a.func != "sum":
            raise ValueError(f"unsupported aggregate {a.func!r}")
        total = self.conditional_aggregate("SUM", arg, False, cond)
        if not a.zero_if_no_rows:
            return total
        # SUM over no rows is NULL, but an empty sum should be 0; all-NULL rows keep SUM's NULL.
        rows = self.conditional_aggregate("COUNT", None, False, cond)
        return f"CASE WHEN {rows} = 0 THEN 0 ELSE {total} END"


def _check_outer_select(query: Query) -> None:
    """No aggregate may appear outside the base CTE. A failure is a planner bug, so AssertionError
    (not `assert`, which `python -O` strips)."""
    base = {g.output_name for g in query.group_by} | {a.output_name for a in query.aggregates}
    if query.total_flag is not None:
        if not query.group_by:
            raise AssertionError("a grand total needs group columns to roll up")
        base.add(query.total_flag)
    for d in query.derived:
        for name in (d.primary, d.other):
            if name not in base:
                raise AssertionError(f"derived column {d.output_name!r} reads {name!r}, which the base does not produce")
    for name in query.outputs:
        if name not in base and name not in {d.output_name for d in query.derived}:
            raise AssertionError(f"outer SELECT names {name!r}, which the base CTE does not produce")
    for name in query.order_by:
        if name not in base:
            raise AssertionError(f"ORDER BY names {name!r}, which the base CTE does not produce")
