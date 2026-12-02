"""Stage 3 refusals, each asserted by class and JSON path."""
import pytest

from contract_compiler import compile_sql
from contract_compiler.errors import (DuplicateOutputColumn, FilterModelMismatch, InvalidOutputName,
                                      MixedFactDatasets, UnknownDialect, UnknownDimension, UnknownMetric)

from helpers import assert_refused, mutated


def refused(model, contract, error, path, *fragments, dialect="duckdb"):
    assert_refused(lambda: compile_sql(model, contract, dialect), error, path, *fragments)


def test_filter_model_mismatch(semantic_model, contracts):
    contract = mutated(contracts["A"], lambda c: c["filters"][0].update(model="fact_sales"))
    refused(semantic_model, contract, FilterModelMismatch, "filters[0].model",
            "'fact_sales', but 'fiscal_year' belongs to 'dim_calendar'")


def test_per_metric_filter_model_mismatch(semantic_model, contracts):
    contract = mutated(contracts["A"], lambda c: c["metrics"][0]["filters"][0].update(model="dim_store"))
    refused(semantic_model, contract, FilterModelMismatch, "metrics[0].filters[0].model", "'channel'")


def test_same_metric_twice_without_alias(semantic_model):
    refused(semantic_model, {"metrics": [{"name": "total_revenue"}, {"name": "total_revenue"}]},
            DuplicateOutputColumn, "metrics[1]", "'total_revenue' is produced twice (metrics[0], metrics[1])")


def test_alias_collides_with_group_by_case_insensitively(semantic_model):
    contract = {"metrics": [{"name": "total_revenue", "as": "Region"}], "group_by": ["region"]}
    refused(semantic_model, contract, DuplicateOutputColumn, "metrics[0]", "(group_by[0], metrics[0])")


def test_group_by_listed_twice(semantic_model):
    refused(semantic_model, {"metrics": [{"name": "total_revenue"}], "group_by": ["region", "region"]},
            DuplicateOutputColumn, "group_by[1]")


@pytest.mark.parametrize("alias", ["online rev", "1st", "", 'a"b'])
def test_invalid_alias(semantic_model, alias):
    refused(semantic_model, {"metrics": [{"name": "total_revenue", "as": alias}]},
            InvalidOutputName, "metrics[0].as", "not a valid column name")


def test_mixed_fact_datasets(semantic_model):
    def add_returns(m):
        m["datasets"].append({"name": "fact_returns"})
        m["metrics"].append({"name": "refund_total", "agg": "sum", "expression": "refund",
                             "model": "fact_returns", "measure_class": "additive"})
    model = mutated(semantic_model, add_returns)
    refused(model, {"metrics": [{"name": "total_revenue"}, {"name": "refund_total"}]}, MixedFactDatasets,
            "metrics", "fact_returns, fact_sales; one fact dataset per query")


@pytest.mark.parametrize("contract, error, path", [
    ({"metrics": [{"name": "revenue"}]}, UnknownMetric, "metrics[0].name"),
    ({"metrics": [{"name": "total_revenue"}], "group_by": ["country"]}, UnknownDimension, "group_by[0]"),
    ({"metrics": [{"name": "total_revenue"}], "filters": [{"field": "country", "op": "=", "value": "x"}]},
     UnknownDimension, "filters[0].field"),
    ({"metrics": [{"name": "total_revenue", "filters": [{"field": "total_revenue", "op": "=", "value": 1}]}]},
     UnknownDimension, "metrics[0].filters[0].field"),
])
def test_unknown_names_are_resolved_through_the_index(semantic_model, contract, error, path):
    refused(semantic_model, contract, error, path)


@pytest.mark.parametrize("dialect", ["mysql", "DuckDB", None])
def test_unknown_dialect(semantic_model, contracts, dialect):
    refused(semantic_model, contracts["A"], UnknownDialect, "dialect", "known: duckdb", dialect=dialect)


def test_literals_keep_their_json_type_and_strings_are_escaped(semantic_model):
    flt = [{"field": "channel", "op": "in", "value": ["O'Brien", "Retail"]},
           {"field": "fiscal_year", "op": ">=", "value": 2025.5},
           {"field": "region", "op": "!=", "value": 7}]
    sql = compile_sql(semantic_model, {"metrics": [{"name": "order_count"}], "filters": flt}, "duckdb")
    assert ('WHERE "fact_sales"."channel" IN (\'O\'\'Brien\', \'Retail\') AND "dim_calendar"."fiscal_year" >= 2025.5 '
            'AND "dim_store"."region" <> 7') in sql
