"""Join path discovery over declared relationships.

A join is safe only if each fact row matches at most one joined row, so only many -> one steps are walked
(one_to_one both ways, many_to_many never). Two or more safe paths -> AmbiguousJoinPath; only unsafe paths ->
FanOutJoinPath; none -> NoJoinPath.
"""
from collections import deque

from .errors import AmbiguousJoinPath, FanOutJoinPath, NoJoinPath
from .ir import Join
from .model import ModelIndex, Relationship

Step = tuple[str, str, str, str]  # (from dataset, from column, to dataset, to column)
Path = tuple[Step, ...]

SAFE_FORWARDS = ("many_to_one", "one_to_one")
SAFE_BACKWARDS = ("one_to_many", "one_to_one")


def plan_joins(index: ModelIndex, fact: str, needed: tuple[tuple[str, str], ...]) -> tuple[Join, ...]:
    """LEFT joins that attach every needed (dataset, contract path) to `fact`, including intermediate hops."""
    steps_from = _safe_steps(index)
    joins: dict[str, Join] = {}
    for target, path in needed:
        if target == fact:
            continue
        for depth, (frm, frm_col, to, to_col) in enumerate(_unique_path(index, steps_from, fact, target, path),
                                                           start=1):
            join = Join(to, frm, frm_col, to_col, depth)
            # Unreachable: two unique paths cannot reach one dataset differently.
            if joins.setdefault(join.dataset, join) != join:
                raise AssertionError(f"{join.dataset!r} planned with two different joins")
    return tuple(sorted(joins.values(), key=lambda j: (j.depth, j.dataset)))


def _safe_steps(index: ModelIndex) -> dict[str, list[Step]]:
    """Outgoing safe steps per dataset, sorted. One join declared from both sides is one step, not two paths."""
    steps: dict[Step, None] = {}  # a dict, not a set, so the order is defined
    for rel in index.relationships:
        if rel.cardinality in SAFE_FORWARDS:
            steps[(rel.from_dataset, rel.from_column, rel.to_dataset, rel.to_column)] = None
        if rel.cardinality in SAFE_BACKWARDS:
            steps[(rel.to_dataset, rel.to_column, rel.from_dataset, rel.from_column)] = None
    steps_from: dict[str, list[Step]] = {}
    for step in sorted(steps):
        steps_from.setdefault(step[0], []).append(step)
    return steps_from


def _unique_path(index: ModelIndex, steps_from: dict[str, list[Step]], fact: str, target: str, path: str) -> Path:
    """The one safe path fact -> target, or a named refusal.

    A second path exists iff the target is still reachable after removing some step of the shortest path P,
    so |P| breadth-first searches decide uniqueness even on cyclic models."""
    first = _shortest(steps_from, fact, target, skip=None)
    if first is not None:
        for step in first:
            second = _shortest(steps_from, fact, target, skip=step)
            if second is not None:
                raise AmbiguousJoinPath(path, f"more than one join path from {fact!r} to {target!r} "
                                              f"({_describe(first)}; {_describe(second)}); picking one would be a guess")
        return first
    hop = _first_unsafe_hop(index, fact, target)
    if hop is None:
        raise NoJoinPath(path, f"no join path from {fact!r} to {target!r}: no declared relationship connects them")
    rel, forward = hop
    kind = "many_to_many" if rel.cardinality == "many_to_many" else "one_to_many"
    ends = [f"{rel.from_dataset}.{rel.from_column}", f"{rel.to_dataset}.{rel.to_column}"]
    walked = " -> ".join(ends if forward else reversed(ends))
    raise FanOutJoinPath(path, f"{target!r} is reachable from {fact!r} only via a {kind} step ({walked}, declared "
                               f"as {_describe_declared(rel)}); joining it could duplicate fact rows")


def _shortest(steps_from: dict[str, list[Step]], fact: str, target: str, skip: Step | None) -> Path | None:
    """Breadth-first over safe steps except `skip`; None when the target can't be reached."""
    previous: dict[str, Step] = {}
    seen = {fact}
    queue = deque((fact,))
    while queue:
        node = queue.popleft()
        if node == target:
            hops: list[Step] = []
            while node != fact:
                step = previous[node]
                hops.append(step)
                node = step[0]
            return tuple(reversed(hops))
        for step in steps_from.get(node, ()):
            if step != skip and step[2] not in seen:
                seen.add(step[2])
                previous[step[2]] = step
                queue.append(step[2])
    return None


def _first_unsafe_hop(index: ModelIndex, fact: str, target: str) -> tuple[Relationship, bool] | None:
    """The first unsafe hop (and its direction) on a path over all edges, or None if target is unreachable."""
    previous: dict[str, tuple[str, Relationship, bool]] = {}  # dataset -> (came from, edge, walked forwards?)
    queue = deque((fact,))
    while queue:
        node = queue.popleft()
        if node == target:
            hops = []
            while node != fact:
                node, rel, forward = previous[node]
                hops.append((rel, forward))
            return next(h for h in reversed(hops) if not _is_safe(*h))
        for rel in index.relationships:
            for here, there, forward in ((rel.from_dataset, rel.to_dataset, True),
                                         (rel.to_dataset, rel.from_dataset, False)):
                if here == node and there != fact and there not in previous:
                    previous[there] = (node, rel, forward)
                    queue.append(there)
    return None


def _is_safe(rel: Relationship, forward: bool) -> bool:
    return rel.cardinality in (SAFE_FORWARDS if forward else SAFE_BACKWARDS)


def _describe(path: Path) -> str:
    return " then ".join(f"{frm}.{frm_col} -> {to}.{to_col}" for frm, frm_col, to, to_col in path)


def _describe_declared(rel: Relationship) -> str:
    return f"{rel.from_dataset}.{rel.from_column} -> {rel.to_dataset}.{rel.to_column} {rel.cardinality}"
