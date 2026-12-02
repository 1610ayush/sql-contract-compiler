# Architecture

Decision numbers (1–12) refer to `docs/DECISIONS.md`.

## 1. Pipeline

`compile_sql(semantic_model, contract, dialect) -> str` runs four stages. Stages 1–3 return frozen dataclasses.

| Stage | Module | Input → output |
|---|---|---|
| 1. Index model | `model.py` | model `dict` → `ModelIndex` (validated; lookups by name; relationship list) |
| 2. Parse contract | `contract.py` | contract `dict` → `Contract` (typed; knows no model and no SQL) |
| 3. Plan | `planner.py` + `joins.py` | `Contract` + `ModelIndex` → `ir.Query` |
| 4. Render | `dialects/` | `ir.Query` → SQL `str` |

Stages 1–3 never produce SQL text and never import `dialects` (decision 1).

## 2. Module map

All under `contract_compiler/`, standard library only.

- `__init__.py` — public API; chains the stages.
- `errors.py` — `ContractCompileError` and 19 subclasses.
- `shape.py` — JSON shape checks shared by both parsers.
- `model.py` — stage 1: validate the model, build `ModelIndex`.
- `contract.py` — stage 2: validate the contract, build `Contract`.
- `planner.py` — stage 3: aggregates, compare columns, totals, output order.
- `joins.py` — stage 3: the one safe join path to each needed dataset.
- `ir.py` — the dialect-free IR.
- `dialects/__init__.py` — registry: name → renderer.
- `dialects/base.py` — renderer and hooks; spells DuckDB.
- `dialects/duckdb.py` — adds nothing to the base.
- `dialects/postgres.py` — refuses identifiers over 63 bytes (Postgres would truncate them).

## 3. The IR (`ir.py`)

`Query` is one base CTE plus one outer projection:

- `fact`, `joins` (`Join`: LEFT, with a `depth` for ordering), `where` (ANDed `Predicate`s);
- `group_by` (`GroupColumn`), `aggregates` (`Aggregate`: output name, func, column, condition, `zero_if_no_rows`, `visible`);
- `derived` (`Derived`: delta or pct_change of two base columns), `outputs`, `order_by`, `total_flag`.

It says *what* to compute. It contains no SQL text.

## 4. The dialect layer

`Dialect` in `dialects/base.py` renders the one query shape and spells each construct through a hook:

| Hook | Base spelling |
|---|---|
| `quote` | `"name"`, `"` doubled |
| `literal` | int `str()`, float `repr()`, string `'…'` with `'` doubled |
| `conditional_aggregate` | `SUM(x) FILTER (WHERE …)` |
| `delta` | `a - b` |
| `pct_change` | `100.0 * (a - b) / NULLIF(ABS(b), 0)` |
| `grouping_flag` | `GROUPING(col) = 1` |
| `sort_key` | `col ASC NULLS LAST` |

A new dialect subclasses `Dialect` and overrides only what differs. `render` refuses an outer SELECT holding an
aggregate (`_check_outer_select`, decision 7). `tests/test_dialect_boundary.py` proves the line: a test-only dialect
writing `CASE WHEN` gets the same IR and returns the same rows.

## 5. The SQL shape

Every query is `WITH "base" AS (SELECT … GROUP BY …) SELECT … FROM "base"`. Contract B (DuckDB and Postgres
output are identical):

**B** → North 100/250/150/150, South 200/370/170/85, West 150/90/−60/−40, total 450/710/260/57.78
```sql
WITH "base" AS (
  SELECT
    "dim_store"."region" AS "region",
    CASE WHEN COUNT(*) FILTER (WHERE "dim_calendar"."fiscal_year" = '2025') = 0 THEN 0 ELSE SUM("fact_sales"."revenue") FILTER (WHERE "dim_calendar"."fiscal_year" = '2025') END AS "total_revenue_2025",
    CASE WHEN COUNT(*) FILTER (WHERE "dim_calendar"."fiscal_year" = '2026') = 0 THEN 0 ELSE SUM("fact_sales"."revenue") FILTER (WHERE "dim_calendar"."fiscal_year" = '2026') END AS "total_revenue_2026",
    GROUPING("dim_store"."region") = 1 AS "is_total"
  FROM "fact_sales"
  LEFT JOIN "dim_calendar" ON "fact_sales"."order_date" = "dim_calendar"."date"
  LEFT JOIN "dim_store" ON "fact_sales"."store_id" = "dim_store"."store_id"
  WHERE "dim_calendar"."fiscal_year" IN ('2025', '2026')
  GROUP BY GROUPING SETS (("dim_store"."region"), ())
)
SELECT
  "region",
  "total_revenue_2025",
  "total_revenue_2026",
  "total_revenue_2026" - "total_revenue_2025" AS "total_revenue_delta",
  100.0 * ("total_revenue_2026" - "total_revenue_2025") / NULLIF(ABS("total_revenue_2025"), 0) AS "total_revenue_pct_change",
  "is_total"
FROM "base"
ORDER BY "is_total" ASC, "region" ASC NULLS LAST
```

- **`CASE WHEN COUNT(*) … = 0 THEN 0 ELSE SUM(…) …`** — the compare period is a conditional aggregate; the CASE is the empty-sum rule (decisions 5, 9).
- **`GROUPING(…) = 1 AS "is_total"`** — marks the total row (decision 8).
- **`LEFT JOIN`** — only the datasets the query needs, ordered by (depth, name) (decisions 3, 4).
- **`WHERE … IN ('2025', '2026')`** — read only the compared periods.
- **`GROUPING SETS (…, ())`** — `()` re-aggregates all base rows into the total (decision 6).
- **Outer SELECT** — delta and pct_change read only their own row (decisions 7, 10).

<details><summary>Contracts A and C (exact output; <code>tests/test_golden_sql.py</code> checks these blocks)</summary>

**A** → `online_rev = 420`, `total_revenue = 710`
```sql
WITH "base" AS (
  SELECT
    CASE WHEN COUNT(*) FILTER (WHERE "fact_sales"."channel" = 'Online') = 0 THEN 0 ELSE SUM("fact_sales"."revenue") FILTER (WHERE "fact_sales"."channel" = 'Online') END AS "online_rev",
    CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM("fact_sales"."revenue") END AS "total_revenue"
  FROM "fact_sales"
  LEFT JOIN "dim_calendar" ON "fact_sales"."order_date" = "dim_calendar"."date"
  WHERE "dim_calendar"."fiscal_year" = 2026
)
SELECT "online_rev", "total_revenue"
FROM "base"
```

**C** → North 4, South 3, West 2, total 8
```sql
WITH "base" AS (
  SELECT
    "dim_store"."region" AS "region",
    COUNT(DISTINCT "fact_sales"."order_id") AS "order_count",
    GROUPING("dim_store"."region") = 1 AS "is_total"
  FROM "fact_sales"
  LEFT JOIN "dim_store" ON "fact_sales"."store_id" = "dim_store"."store_id"
  GROUP BY GROUPING SETS (("dim_store"."region"), ())
)
SELECT "region", "order_count", "is_total"
FROM "base"
ORDER BY "is_total" ASC, "region" ASC NULLS LAST
```

</details>

## 6. How join paths are found (`joins.py`)

1. The fact is the metrics' dataset. Needed datasets: those of group-by, filter and compare fields.
2. Each relationship becomes safe steps, whichever side declared it: many → one; `one_to_one` both ways; `many_to_many` none.
3. Breadth-first search from the fact, edges sorted, finds the shortest safe path P. A second safe path exists
   exactly when the target is still reachable with one step of P removed: |P| searches, no enumeration.
4. One safe path → LEFT joins along it; two → `AmbiguousJoinPath`; only unsafe → `FanOutJoinPath`; none → `NoJoinPath`.

`ModelIndex` sorts what it stores, so permuting the model's lists must not change anything downstream.

## 7. Public API

- `compile_sql(model, contract, dialect)` — the brief's one function.
- `build_model_index(model)` — stage 1 alone, to reuse across calls.
- `compile_with_index(index, contract, dialect)` — stages 2–4 with a prebuilt index.

## 8. Error taxonomy

All subclass `ContractCompileError` and carry `.path`; `str(e)` is `"<path>: <detail>"`.

| Error | Raised when |
|---|---|
| InvalidSemanticModel | model malformed: unknown/missing key, bad or duplicate name, undeclared dataset |
| UnsupportedAggregation | `agg` is not `sum` or `count_distinct`, or disagrees with `measure_class` |
| UnsupportedMetricExpression | a metric expression is not a plain column name |
| InvalidContract | contract malformed: unknown/missing key, wrong JSON type, empty `metrics` |
| UnsupportedFilterOperator | `op` outside `= != < <= > >= in` |
| InvalidFilterValue | null, boolean, NaN/inf, out-of-range int, bad `in` list |
| UnsupportedTotals | `totals` is not `"grand"`, or `"grand"` with no group_by |
| InvalidCompare | not 2 periods, primary not a period, bad `outputs`, `'02025'`-style period |
| UnknownMetric | metric name not in the model |
| UnknownDimension | group-by, filter or compare field not in the model |
| FilterModelMismatch | a filter's `model` is not the field's dataset |
| CompareConflict | the compare dimension is also grouped by or filtered on |
| DuplicateOutputColumn | two output columns share a name (case-insensitive) |
| InvalidOutputName | an output name is not `[A-Za-z_][A-Za-z0-9_]*`, or over 63 bytes on Postgres |
| MixedFactDatasets | metrics come from more than one dataset |
| NoJoinPath | no relationship path from the fact to a needed dataset |
| AmbiguousJoinPath | more than one safe path |
| FanOutJoinPath | connected only through a one → many or `many_to_many` step |
| UnknownDialect | dialect name not registered |
