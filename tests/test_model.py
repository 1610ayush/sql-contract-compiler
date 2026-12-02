"""Stage 1: the spec's model indexes cleanly; malformed models are refused with a named error."""
import pytest

from contract_compiler import build_model_index
from contract_compiler.errors import (InvalidSemanticModel, UnknownDimension, UnknownMetric, UnsupportedAggregation,
                                      UnsupportedMetricExpression)
from contract_compiler.model import Dimension, Metric, Relationship

from helpers import assert_refused, mutated


def test_spec_model_indexes(semantic_model):
    index = build_model_index(semantic_model)
    assert list(index.datasets) == ["dim_calendar", "dim_store", "fact_sales"]
    assert index.metric("total_revenue", "x") == Metric("total_revenue", "sum", "revenue", "fact_sales", "additive")
    assert index.metric("order_count", "x").agg == "count_distinct"
    assert index.dimension("region", "x") == Dimension("region", "dim_store")
    assert index.dimension("fiscal_year", "x").column == "fiscal_year"
    assert index.relationships == (
        Relationship("fact_sales", "order_date", "dim_calendar", "date", "many_to_one"),
        Relationship("fact_sales", "store_id", "dim_store", "store_id", "many_to_one"),
    )


def test_list_order_does_not_change_the_index(semantic_model):
    """ARCHITECTURE.md §6: permuting the model's lists must not change anything downstream."""
    reversed_model = {k: list(reversed(v)) for k, v in semantic_model.items()}
    a, b = build_model_index(semantic_model), build_model_index(reversed_model)
    assert (list(a.metrics.items()), list(a.dimensions.items()), a.relationships) == \
           (list(b.metrics.items()), list(b.dimensions.items()), b.relationships)


def test_index_is_read_only(semantic_model):
    index = build_model_index(semantic_model)
    with pytest.raises(TypeError):
        index.metrics["x"] = None  # type: ignore[index]


def test_unknown_metric_lists_known_metrics(semantic_model):
    index = build_model_index(semantic_model)
    assert_refused(lambda: index.metric("revnue", "metrics[1].name"), UnknownMetric, "metrics[1].name",
                   "'revnue'", "Known metrics: order_count, total_revenue")


def test_unknown_metric_that_is_a_dimension_says_so(semantic_model):
    index = build_model_index(semantic_model)
    assert_refused(lambda: index.metric("region", "metrics[0].name"), UnknownMetric, "metrics[0].name",
                   "that is a dimension")


def test_unknown_dimension_lists_known_dimensions(semantic_model):
    index = build_model_index(semantic_model)
    assert_refused(lambda: index.dimension("country", "group_by[0]"), UnknownDimension, "group_by[0]",
                   "'country'", "Known dimensions: channel, fiscal_year, region")


MODEL_REFUSALS = [
    # (id, change, error, path, fragments)
    ("not an object", None, InvalidSemanticModel, "semantic_model", ["expected an object, got array"]),
    ("unknown top key", lambda m: m.update(measures=[]), InvalidSemanticModel, "semantic_model",
     ["unknown key 'measures'", "allowed: datasets, dimensions, metrics, relationships"]),
    ("missing top key", lambda m: m.pop("dimensions"), InvalidSemanticModel, "semantic_model",
     ["missing required key 'dimensions'"]),
    ("section not a list", lambda m: m.update(metrics={}), InvalidSemanticModel, "semantic_model.metrics",
     ["expected an array, got object"]),
    ("unknown dataset key", lambda m: m["datasets"][1].update(schema="x"), InvalidSemanticModel,
     "semantic_model.datasets[1]", ["unknown key 'schema'"]),
    ("bad dataset identifier", lambda m: m["datasets"][0].update(name="fact sales"), InvalidSemanticModel,
     "semantic_model.datasets[0].name", ["'fact sales' is not a valid identifier"]),
    ("grain not a string", lambda m: m["datasets"][0].update(grain=1), InvalidSemanticModel,
     "semantic_model.datasets[0].grain", ["expected a string, got number"]),
    ("duplicate dataset, other case", lambda m: m["datasets"].append({"name": "Dim_Store"}), InvalidSemanticModel,
     "semantic_model.datasets[3].name", ["duplicate dataset name 'Dim_Store'", "semantic_model.datasets[1]"]),
    ("relationship to undeclared dataset", lambda m: m["relationships"][0].update(to="dim_shop"),
     InvalidSemanticModel, "semantic_model.relationships[0].to",
     ["'dim_shop' is not declared", "Known datasets: dim_calendar, dim_store, fact_sales"]),
    ("unknown cardinality", lambda m: m["relationships"][1].update(cardinality="many-to-one"), InvalidSemanticModel,
     "semantic_model.relationships[1].cardinality", ["unknown cardinality 'many-to-one'", "many_to_one"]),
    ("bad join column", lambda m: m["relationships"][0].update(from_column="store id"), InvalidSemanticModel,
     "semantic_model.relationships[0].from_column", ["not a valid identifier"]),
    ("metric on undeclared dataset", lambda m: m["metrics"][0].update(model="fact_returns"), InvalidSemanticModel,
     "semantic_model.metrics[0].model", ["'fact_returns' is not declared"]),
    ("duplicate metric", lambda m: m["metrics"].append(dict(m["metrics"][0])), InvalidSemanticModel,
     "semantic_model.metrics[2].name", ["duplicate metric name 'total_revenue'", "semantic_model.metrics[0]"]),
    ("duplicate dimension", lambda m: m["dimensions"].append({"name": "region", "model": "dim_store"}),
     InvalidSemanticModel, "semantic_model.dimensions[3].name", ["duplicate dimension name 'region'"]),
    ("dimension missing model", lambda m: m["dimensions"][0].pop("model"), InvalidSemanticModel,
     "semantic_model.dimensions[0]", ["missing required key 'model'"]),
    ("unsupported agg", lambda m: m["metrics"][0].update(agg="avg"), UnsupportedAggregation,
     "semantic_model.metrics[0].agg", ["'avg' is not supported", "supported: count_distinct, sum"]),
    ("agg/measure_class mismatch", lambda m: m["metrics"][1].update(measure_class="additive"),
     UnsupportedAggregation, "semantic_model.metrics[1].measure_class",
     ["'count_distinct' needs measure_class 'distinct_count'", "got 'additive'"]),
    ("expression not a column", lambda m: m["metrics"][0].update(expression="revenue * 2"),
     UnsupportedMetricExpression, "semantic_model.metrics[0].expression", ["'revenue * 2' is not a plain column"]),
    ("expression not a string", lambda m: m["metrics"][0].update(expression=None),
     UnsupportedMetricExpression, "semantic_model.metrics[0].expression", ["expected a string, got null"]),
]


@pytest.mark.parametrize("change, error, path, fragments", [r[1:] for r in MODEL_REFUSALS],
                         ids=[r[0] for r in MODEL_REFUSALS])
def test_model_refusals(semantic_model, change, error, path, fragments):
    model = [semantic_model] if change is None else mutated(semantic_model, change)
    assert_refused(lambda: build_model_index(model), error, path, *fragments)
