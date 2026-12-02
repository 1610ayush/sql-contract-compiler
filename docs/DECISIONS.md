# Decisions

The twelve choices that shape the compiler: what the brief left open, what I chose, what I rejected, and where it
lives in the code.

### 1. A four-stage pipeline; the dialect line sits between IR and renderer
- **Question:** "We want to see where you draw that line."
- **Choice:** model index → typed contract → dialect-free IR (`ir.Query`) → SQL. Stages 1–3 never import
  `dialects`. The second dialect is Postgres, because the tests can execute it in Docker.
- **Rejected:** building SQL while reading the contract: every dialect would fork the contract logic.
- **Code:** `__init__.py` `compile_with_index`; hooks on `Dialect` in `dialects/base.py`. A test-only `CASE WHEN`
  dialect returns the same rows (`tests/test_dialect_boundary.py`).

### 2. No SQL-building library
- **Question:** "what you reach for is itself a decision we will ask about."
- **Choice:** a small printer over the IR; standard library only.
- **Rejected:** sqlglot (parses and transpiles a full AST, doing the dialect work the brief wants to see);
  SQLAlchemy Core (its own dialect system).
- **Cost:** I own quoting and escaping, so both are tested and executed. **Code:** `Dialect.render`.

### 3. LEFT joins; filters still restrict
- **Question:** "must not drop facts", yet "a filter … genuinely restricts".
- **Choice:** every join is `LEFT JOIN` from the fact; filters sit in `WHERE` or an aggregate's `FILTER`, where a
  NULL dimension value fails the comparison.
- **Rejected:** INNER joins (drop a sale at an unknown store); adding `OR col IS NULL` to filters.
- **Example:** a test-only sale at store S9 is its own NULL-region group and counts in the total; `region = 'North'`
  drops it. **Code:** `joins.py` `plan_joins`.

### 4. Join paths: exactly one safe path, or refuse
- **Question:** "work out the join from the declared relationships": which, and what if there are two?
- **Choice:** relationships become many → one steps (`one_to_one` both ways, `many_to_many` never). One safe path →
  join; two → `AmbiguousJoinPath`; only unsafe → `FanOutJoinPath`; none → `NoJoinPath`.
- **Rejected:** first path found (silently picks `order_date` or `ship_date`); counting unsafe paths (two facts
  sharing `dim_store` would make it ambiguous). **Code:** `joins.py` `_safe_steps`, `_unique_path`.

### 5. Per-metric filters inside the aggregate
- **Question:** Contract A wants "two readings of the same metric in one query".
- **Choice:** global filters → `WHERE`; per-metric filters → `SUM(…) FILTER (WHERE …)`, ANDed with a compare period.
- **Rejected:** one subquery per metric (more scans, more join logic).
- **Example:** `online_rev = 420` beside `total_revenue = 710`. **Code:** `planner.py` `_condition`, `Dialect.aggregate`.

### 6. GROUPING SETS for totals
- **Question:** a totals row right for both additive and distinct-count metrics.
- **Choice:** `GROUP BY GROUPING SETS ((group cols), ())`; the `()` set re-aggregates every base row.
- **Rejected:** UNION ALL (same answer, two scans, duplicated FROM/WHERE); summing result rows (right for B, wrong
  for C: 9, not 8). **Code:** `Dialect.render`; `Query.total_flag` in `ir.py`.

### 7. Derived columns only in the outer SELECT
- **Question:** "a totals row rebuilds it from its own cells."
- **Choice:** every query is `WITH "base" AS (…) SELECT … FROM "base"`. Delta and pct_change live only in the outer
  SELECT, which has no GROUP BY, aggregate or window, so they can only read their own row.
- **Rejected:** a flat SELECT when nothing is derived (two code paths; the rule couldn't be enforced).
- **Example:** total pct = 100 × 260 / 450 = 57.8. **Code:** `dialects/base.py` `_check_outer_select`.

### 8. An `is_total` flag, not a 'Total' label
- **Question:** the spec table shows `Total` in the region cell.
- **Choice:** group columns are NULL on the total row, and `is_total` (`GROUPING(col) = 1`) is true.
- **Rejected:** a `'Total'` label: it collides with the S9 sale's real NULL region and a real value "Total", and
  fails on non-text columns. The demo prints "Total". **Code:** `Dialect.grouping_flag`.

### 9. Empty-sum rule
- **Question:** what a SUM shows when no rows match.
- **Choice:** `CASE WHEN COUNT(*) = 0 THEN 0 ELSE SUM(x) END`: no rows → 0; all-NULL values → NULL.
- **Rejected:** raw NULL (a region with no 2026 sales shows NULL delta and pct, not −value and −100%);
  `COALESCE(SUM, 0)` (hides unknown revenue as zero). **Code:** `Aggregate.zero_if_no_rows`, `Dialect.aggregate`.

### 10. pct_change: percent units, NULLIF, ABS
- **Question:** units, zero base and negative base are unstated.
- **Choice:** `100.0 * (primary - other) / NULLIF(ABS(other), 0)`, unrounded. `100.0` forces decimal division on
  Postgres; NULLIF gives NULL on a zero base; ABS makes the sign follow the change.
- **Rejected:** ratio units (the spec shows "150.0%"); `ROUND` in SQL (presentation); a signed base (−100 → −50
  would read −50%). **Code:** `Dialect.pct_change`.

### 11. Strict contracts and named errors
- **Question:** "a clear, named error — never silently-wrong SQL."
- **Choice:** unknown keys refused at every level; 19 classes under `ContractCompileError`, each with a JSON path;
  null, boolean, NaN and out-of-range values refused.
- **Rejected:** ignoring unknown keys (a typo `filter` would silently drop the filter); one generic error.
- **Code:** `errors.py`, `shape.py` `check_object`, `contract.py` `_scalar`.

### 12. Determinism, and what the timing measures
- **Question:** "byte for byte, every run"; "contract in to SQL string out."
- **Choice:** pure functions, no sets, joins sorted by (depth, name), one spelling per literal. The headline time
  is the whole `compile_sql`, model indexing included.
- **Rejected:** caching the index inside `compile_sql` (hidden state that flatters the number).
- **Code:** `Dialect.literal`; `scripts/bench.py`; `tests/test_determinism.py`.
