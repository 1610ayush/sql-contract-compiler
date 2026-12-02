# Contract → SQL compiler

`compile_sql(semantic_model, contract, dialect) -> str` turns a JSON query contract into SQL for **DuckDB** and **Postgres**.
Contracts A, B and C return the spec's numbers on both databases, including B's total 57.8% and C's total 8.
Warm compiles take 24.9–50.5 µs at p50 and 96.2 µs at worst; the slowest cold first call takes 135.8 µs. The budget is 10,000 µs.

## 1. Run it

```sh
make test    # creates .venv, installs pinned dev deps, runs 332 tests
make demo    # compiles A, B, C for both dialects, runs them on DuckDB, then shows three refusals
make bench   # prints the timing report; `make bench WRITE=1` rewrites docs/BENCHMARK.md
```

- **Python ≥ 3.12.** The Makefile uses the first of `python3.14`, `python3.13`, `python3.12`, `python3` that is
  3.12+, then falls back to `uv python find '>=3.12'`. `make PYTHON=/path/to/python test` overrides both.
- **Without make:** `python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest -q`
- **Docker is optional.** If it is running, the demo and 12 tests also execute the SQL on `postgres:16`.

## 2. How it works

```
model dict    ──1. model.py──────────────▶ ModelIndex
contract dict ──2. contract.py───────────▶ Contract
                3. planner.py + joins.py ─▶ ir.Query     (what to compute)
                4. dialects/ ────────────▶ SQL string   (how to spell it)
```

**The dialect line** is between stages 3 and 4. Stages 1–3 never produce SQL text and never import `dialects`;
`tests/test_dialect_boundary.py` checks this with an AST scan. Dialects override small hooks (`quote`, `literal`,
`conditional_aggregate`, `pct_change`, …). To prove the line holds, a test-only dialect rewrites `FILTER (WHERE …)`
as `CASE WHEN`, receives the same IR, and returns the same rows on DuckDB (decision 1).

**No SQL library** (decision 2). sqlglot parses and transpiles a full SQL AST, and would do the dialect work the
brief wants to see. The compiler emits about ten constructs, so a small printer is enough.

The compiler is standard library only, with no network, no LLM and no clock. `duckdb` and `pytest` are used only
by the tests and the demo.

## 3. Correctness

**Joins.** Every join is `LEFT JOIN` from the fact (decision 3). A sale whose store is missing from `dim_store` is
kept with a NULL region, because "a sale whose store is missing from dim_store is still revenue". Filters go in
`WHERE` or inside an aggregate, where a NULL fails the comparison, so a filter "genuinely restricts". The join path
comes from the declared relationships: exactly one many → one path is joined; two paths, or a path that could
duplicate fact rows, are refused (decision 4).

**Conditional aggregation.** Contract A's per-metric filter goes inside that metric's aggregate; the global filter
goes in `WHERE`. That is why `online_rev = 420` sits next to `total_revenue = 710` (decision 5):

```sql
... ELSE SUM("fact_sales"."revenue") FILTER (WHERE "fact_sales"."channel" = 'Online') END AS "online_rev",
... ELSE SUM("fact_sales"."revenue") END AS "total_revenue"
...
WHERE "dim_calendar"."fiscal_year" = 2026
```

**Why B's Total pct is 57.8%.** Totals come from `GROUP BY GROUPING SETS ((region), ())` (decision 6). The `()` set
sums all base rows into one row: 450 and 710. Delta and pct are computed in an outer SELECT that has no aggregate,
so it can only read cells of its own row (decision 7):

```sql
  GROUP BY GROUPING SETS (("dim_store"."region"), ())
)
SELECT ..., 100.0 * ("total_revenue_2026" - "total_revenue_2025") / NULLIF(ABS("total_revenue_2025"), 0) ...
FROM "base"
```

100 × (710 − 450) / 450 = 57.8. The SQL has no way to produce 195% (the sum of the column) or 65% (its average).

**Why C's Total is 8.** `COUNT(DISTINCT "fact_sales"."order_id")` over the `()` set counts all base rows once.
Order O-203 has lines in North and South, so it counts once: 8. The groups 4 + 3 + 2 = 9 are never added.

**Empty sums** (decision 9). A SUM over no rows is 0, and over rows whose values are all NULL it stays NULL.

## 4. Honest failure

Every refusal is a subclass of `ContractCompileError` with a JSON path to the bad input; there are 19 classes
(listed in `docs/ARCHITECTURE.md` §8). Unknown keys are refused at every level, so an LLM typo cannot silently drop a
filter (decision 11). Most refusals replace SQL that would have run and returned a wrong number: a second path
to `dim_calendar` would quietly pick order date or ship date, and `= NULL` would return nothing. Real messages:

```
InvalidContract   contract: unknown key 'filter' (allowed: compare, filters, group_by, metrics, totals)
UnknownMetric     metrics[0].name: unknown metric 'revenue'. Known metrics: order_count, total_revenue
UnknownDimension  group_by[0]: unknown dimension 'country'. Known dimensions: channel, fiscal_year, region
AmbiguousJoinPath filters[0].field: more than one join path from 'fact_sales' to 'dim_calendar' (fact_sales.order_date -> dim_calendar.date; fact_sales.ship_date -> dim_calendar.date); picking one would be a guess
```

## 5. Determinism

Every function on the generation path is pure; nothing iterates over a set, joins are sorted by (depth, name),
and each literal has one spelling (decision 12). `tests/test_determinism.py` checks 1,000 repeated calls, six subprocesses with different
`PYTHONHASHSEED` values, and shuffled dict key order; every result must equal the golden SQL files in
`tests/golden/`.

## 6. Tests

332 tests, 99% line and branch coverage of `contract_compiler/` (`make coverage`). They cover the spec results on
DuckDB and Postgres, golden SQL per dialect, one triggering input for every named error, join semantics (including
a sale at an unknown store), empty sums, determinism, and adversarial inputs such as quotes, hostile identifiers and
deep join graphs. The 12 Postgres tests skip cleanly when Docker is not running.

## 7. Generation time

Warm `compile_sql`, including model indexing, on an Apple M5 with CPython 3.12 (µs):

| Contract | Dialect | p50 | p99 | max |
|---|---|---:|---:|---:|
| A | duckdb | 31.9 | 40.2 | 85.8 |
| A | postgres | 33.2 | 42.2 | 88.8 |
| B | duckdb | 43.2 | 52.5 | 91.0 |
| B | postgres | 50.5 | 61.6 | 96.2 |
| C | duckdb | 24.9 | 31.1 | 81.5 |
| C | postgres | 28.2 | 36.6 | 90.6 |

`import contract_compiler` costs about 8.9 ms once per process, not per contract. Method and the cold first call
are in [docs/BENCHMARK.md](docs/BENCHMARK.md).

## 8. Adding a feature

A feature adds a contract key (`contract.py`), an IR field (`ir.py`, filled by `planner.py`) and a render method
(`dialects/base.py`). Existing features are not rewritten.

**HAVING.** Add `having: [{field, op, value}]` in `contract.py`, where `field` names an output column. `planner.py`
resolves it against the output names and puts it on `ir.Query`; `dialects/base.py` renders it, as an outer filter
when it targets a derived column. The trap is totals: a naive HAVING also runs on the total row, and the `()` set
still sums the groups HAVING removed, so the Total no longer matches the rows shown. The total must be
re-aggregated over the surviving groups only. Until the contract says which meaning it wants, `having` + `totals`
should be refused.

**Month-by-month trend.** The model has no month attribute, so first `model.py` must accept a time-grain dimension
(e.g. `order_month` over `dim_calendar.date`). Then `ir.py` gets a `TimeBucket` group column and `dialects/base.py`
a `time_bucket` hook (`date_trunc('month', …)`). Two traps: GROUP BY drops months with no sales, so a date spine
(bounds from the contract) must be LEFT JOINed for them to show 0; and rows must sort by the date, not a text label.
`contract.py` and `joins.py` don't change.

## 9. What breaks first at 10×

- **The single `plan()` in `planner.py`.** Features are checked against each other pairwise, so rules grow
  quadratically. I'd move to one pass per feature and refuse any combination not marked as tested.
- **The two-layer IR.** HAVING with totals, date spines and drill-across each need more layers. `ir.Query`
  becomes an ordered list of CTEs.
- **Hand-written validation in `contract.py`.** It is 215 lines for 5 keys. A declarative schema table would drive
  parsing, error paths and the schema the LLM sees.
- **Golden-file tests.** Three contracts can't cover the combinations; generated contracts checked against a small
  Python reference evaluator would.

## 10. Choices where the brief was open

| The brief leaves open | Choice | # |
|---|---|---|
| Join types, and which path | all LEFT; exactly one safe path or a named error | 3, 4 |
| How the total row is marked | NULL group columns and an `is_total` flag, not a `'Total'` label | 8 |
| How totals are computed | `GROUPING SETS`, re-aggregated from base rows | 6 |
| SUM when no rows match | 0; all-NULL values stay NULL | 9 |
| pct_change units and base | percent, unrounded, NULL on a zero base, divided by `ABS(base)` | 10 |
| Unknown contract keys | refused at every level | 11 |
| What "generation time" includes | the whole call, model indexing included | 12 |
| Which second dialect | Postgres, because the tests can execute it | 1 |

## 11. Cut and next

- **A second fact table (drill-across) first.** Joining two facts through a shared dimension multiplies both sums,
  so I'd plan one base CTE per fact at the shared grain and FULL OUTER JOIN them on the group keys and `is_total`.
- Ratio metrics with totals recomputed as `sum(num) / sum(den)`, the same way pct_change is.
- Snowflake: override `conditional_aggregate` with `CASE WHEN`. Not done because I couldn't execute it.
- Declared column types in the model, so the compiler can cast or refuse up front.

## Docs

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): stages, module map, IR, dialect hooks, SQL shape, error classes.
- [docs/DECISIONS.md](docs/DECISIONS.md): the twelve decisions, each with the alternative rejected.
- [docs/BENCHMARK.md](docs/BENCHMARK.md): machine, method and full timing results.
