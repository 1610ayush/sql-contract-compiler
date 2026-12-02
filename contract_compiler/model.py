"""Stage 1: validate the semantic model and index it once for reuse."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .errors import (InvalidSemanticModel, UnknownDimension, UnknownMetric, UnsupportedAggregation,
                     UnsupportedMetricExpression)
from .shape import IDENTIFIER, check_identifier, check_list, check_object, check_str, quote_list

ROOT = "semantic_model"
CARDINALITIES = ("many_to_many", "many_to_one", "one_to_many", "one_to_one")
# Each supported agg and the only measure_class it is correct for.
AGG_MEASURE_CLASS = {"count_distinct": "distinct_count", "sum": "additive"}


@dataclass(frozen=True)
class Dataset:
    """A declared dataset."""
    name: str
    grain: str | None  # documentation only; nothing is computed from it


@dataclass(frozen=True)
class Relationship:
    """A declared join edge."""
    from_dataset: str
    from_column: str
    to_dataset: str
    to_column: str
    cardinality: str


@dataclass(frozen=True)
class Metric:
    """A declared metric over one column of `dataset`."""
    name: str
    agg: str
    column: str
    dataset: str
    measure_class: str


@dataclass(frozen=True)
class Dimension:
    """A dimension's name is also its column in `dataset`."""
    name: str
    dataset: str

    @property
    def column(self) -> str:
        return self.name


@dataclass(frozen=True, eq=False)
class ModelIndex:
    """The validated model, with name lookups."""
    datasets: Mapping[str, Dataset]
    metrics: Mapping[str, Metric]
    dimensions: Mapping[str, Dimension]
    relationships: tuple[Relationship, ...]

    def metric(self, name: str, path: str) -> Metric:
        """Resolve a metric name; `path` is where the contract used it."""
        found = self.metrics.get(name)
        if found is None:
            hint = " (that is a dimension)" if name in self.dimensions else ""
            raise UnknownMetric(path, f"unknown metric {name!r}{hint}. Known metrics: {quote_list(self.metrics)}")
        return found

    def dimension(self, name: str, path: str) -> Dimension:
        """Resolve a group_by entry, filter field or compare dimension."""
        found = self.dimensions.get(name)
        if found is None:
            hint = " (that is a metric)" if name in self.metrics else ""
            raise UnknownDimension(
                path, f"unknown dimension {name!r}{hint}. Known dimensions: {quote_list(self.dimensions)}")
        return found


def build_model_index(raw: Any) -> ModelIndex:
    """Validate a semantic model dict and index it."""
    obj = check_object(raw, ROOT, ("datasets", "dimensions", "metrics", "relationships"), (), InvalidSemanticModel)
    datasets = _parse_datasets(obj["datasets"])
    relationships = _parse_relationships(obj["relationships"], datasets)
    metrics = _parse_metrics(obj["metrics"], datasets)
    dimensions = _parse_dimensions(obj["dimensions"], datasets)
    return ModelIndex(datasets=datasets, metrics=metrics, dimensions=dimensions, relationships=relationships)


def _items(raw: Any, section: str) -> list[tuple[str, Any]]:
    """(path, item) pairs for one top-level list of the model."""
    path = f"{ROOT}.{section}"
    return [(f"{path}[{i}]", item) for i, item in enumerate(check_list(raw, path, InvalidSemanticModel))]


def _by_name(entries: list[tuple[str, Any]], kind: str) -> Mapping[str, Any]:
    """Read-only name -> entry map in sorted order. Names must be unique case-insensitively: DuckDB treats even
    quoted identifiers that way."""
    seen: dict[str, str] = {}
    for path, entry in entries:
        first = seen.setdefault(entry.name.lower(), path)
        if first != path:
            raise InvalidSemanticModel(f"{path}.name", f"duplicate {kind} name {entry.name!r} (also at {first})")
    return MappingProxyType({e.name: e for _, e in sorted(entries, key=lambda pe: pe[1].name)})


def _declared(datasets: Mapping[str, Dataset], value: Any, path: str) -> str:
    check_identifier(value, path, InvalidSemanticModel)
    if value not in datasets:
        raise InvalidSemanticModel(path, f"dataset {value!r} is not declared. Known datasets: {quote_list(datasets)}")
    return value


def _parse_datasets(raw: Any) -> Mapping[str, Dataset]:
    entries = []
    for path, item in _items(raw, "datasets"):
        check_object(item, path, ("name",), ("grain",), InvalidSemanticModel)
        grain = item.get("grain")
        if grain is not None:
            check_str(grain, f"{path}.grain", InvalidSemanticModel)
        entries.append((path, Dataset(check_identifier(item["name"], f"{path}.name", InvalidSemanticModel), grain)))
    return _by_name(entries, "dataset")


def _parse_relationships(raw: Any, datasets: Mapping[str, Dataset]) -> tuple[Relationship, ...]:
    rels = []
    for path, item in _items(raw, "relationships"):
        check_object(item, path, ("cardinality", "from", "from_column", "to", "to_column"), (), InvalidSemanticModel)
        cardinality = check_str(item["cardinality"], f"{path}.cardinality", InvalidSemanticModel)
        if cardinality not in CARDINALITIES:
            raise InvalidSemanticModel(f"{path}.cardinality",
                                       f"unknown cardinality {cardinality!r} (known: {quote_list(CARDINALITIES)})")
        rels.append(Relationship(
            from_dataset=_declared(datasets, item["from"], f"{path}.from"),
            from_column=check_identifier(item["from_column"], f"{path}.from_column", InvalidSemanticModel),
            to_dataset=_declared(datasets, item["to"], f"{path}.to"),
            to_column=check_identifier(item["to_column"], f"{path}.to_column", InvalidSemanticModel),
            cardinality=cardinality,
        ))
    # Sorted so the model's list order cannot influence join discovery.
    return tuple(sorted(rels, key=lambda r: (r.from_dataset, r.to_dataset, r.from_column, r.to_column,
                                             r.cardinality)))


def _parse_metrics(raw: Any, datasets: Mapping[str, Dataset]) -> Mapping[str, Metric]:
    entries = []
    for path, item in _items(raw, "metrics"):
        check_object(item, path, ("agg", "expression", "measure_class", "model", "name"), (), InvalidSemanticModel)
        name = check_identifier(item["name"], f"{path}.name", InvalidSemanticModel)
        agg = check_str(item["agg"], f"{path}.agg", InvalidSemanticModel)
        measure_class = check_str(item["measure_class"], f"{path}.measure_class", InvalidSemanticModel)
        if agg not in AGG_MEASURE_CLASS:
            raise UnsupportedAggregation(f"{path}.agg",
                                         f"agg {agg!r} is not supported (supported: {quote_list(AGG_MEASURE_CLASS)})")
        if measure_class != AGG_MEASURE_CLASS[agg]:
            raise UnsupportedAggregation(
                f"{path}.measure_class",
                f"agg {agg!r} needs measure_class {AGG_MEASURE_CLASS[agg]!r}, got {measure_class!r}")
        expression = check_str(item["expression"], f"{path}.expression", UnsupportedMetricExpression)
        if not IDENTIFIER.fullmatch(expression):
            raise UnsupportedMetricExpression(f"{path}.expression",
                                              f"{expression!r} is not a plain column name")
        dataset = _declared(datasets, item["model"], f"{path}.model")
        entries.append((path, Metric(name, agg, expression, dataset, measure_class)))
    return _by_name(entries, "metric")


def _parse_dimensions(raw: Any, datasets: Mapping[str, Dataset]) -> Mapping[str, Dimension]:
    entries = []
    for path, item in _items(raw, "dimensions"):
        check_object(item, path, ("model", "name"), (), InvalidSemanticModel)
        name = check_identifier(item["name"], f"{path}.name", InvalidSemanticModel)
        entries.append((path, Dimension(name, _declared(datasets, item["model"], f"{path}.model"))))
    return _by_name(entries, "dimension")
