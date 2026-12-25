# SQL Review Report

- **Source:** `examples/orders_app/reporting.py`
- **Dialect:** snowflake
- **Queries found:** 16 (13 analyzed, 3 not fully analyzed)
- **Findings:** 3 high · 2 medium · 3 low · 4 info

## Summary

| # | Location | Statement | Status | Highest severity | Issues |
|---|----------|-----------|--------|------------------|--------|
| 1 | ACTIVE_ACCOUNTS_SQL (line 12) | SELECT (read-only) | analyzed | MEDIUM | SELECT * reads every column |
| 2 | REGION_TOTALS_SQL (line 18) | SELECT (read-only) | analyzed | INFO | SELECT * over CTE or derived table |
| 3 | orders_with_customers / sql (line 41) | SELECT (read-only) | analyzed | LOW | Comma join with predicate in WHERE |
| 4 | orders_by_day / query (line 52) | SELECT (read-only) | analyzed | MEDIUM | Function applied to a filtered column |
| 5 | accidental_product (line 63) | SELECT (read-only) | analyzed | HIGH | Comma join with no linking predicate (Cartesian product) |
| 6 | bare_join (line 68) | SELECT (read-only) | analyzed | HIGH | JOIN without ON or USING |
| 7 | calendar_grid (line 74) | SELECT (read-only) | analyzed | LOW | Explicit CROSS JOIN |
| 8 | share_of_total (line 86) | SELECT (read-only) | analyzed | INFO | Explicit CROSS JOIN |
| 9 | latest_payment_per_order (line 98) | SELECT (read-only) | analyzed | LOW | Correlated subquery |
| 10 | all_regions (line 109) | SELECT (read-only) | analyzed | INFO | Query reads a table without a filter |
| 11 | customers_by_segment (line 115) | SELECT (read-only) | analyzed | — | No findings |
| 12 | purge_staging (line 121) | DELETE (mutating) | analyzed | HIGH | DELETE without WHERE affects every row |
| 13 | purge_cancelled (line 127) | DELETE (mutating) | analyzed | — | No findings |
| 14 | filtered_orders / sql (line 136) | — | NOT ANALYZED — dynamic SQL | — | NOT ANALYZED — dynamic SQL |
| 15 | run_report / report_sql (line 144) | — | NOT ANALYZED — dynamic SQL | — | NOT ANALYZED — dynamic SQL |
| 16 | call_procedure (line 149) | COMMAND (unknown) | NOT ANALYZED — unsupported syntax | — | NOT ANALYZED — unsupported syntax |

## Query 1 — ACTIVE_ACCOUNTS_SQL (line 12)

- **Construction:** literal
- **Executed at:** line 30 (`cursor.execute`), line 35 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT *
FROM demo_accounts
WHERE status = 'active'
```

### Findings

#### 1. [MEDIUM] SELECT * reads every column (confidence: high)

- **Evidence:** A SELECT reading from `demo_accounts` projects `*`.
- **Why it can matter:** All columns of the source are returned, including any the caller does not use. On columnar engines such as Snowflake the cost grows with the number of columns scanned, and the result shape changes whenever the table schema changes.
- **Context / may be intentional:** Table width and which columns the Python code reads afterwards are not known statically.
- **Recommendation:** Replace `*` with the columns the caller needs. The required column list cannot be determined from this file, so no rewrite is suggested.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 2 — REGION_TOTALS_SQL (line 18)

- **Construction:** literal
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
WITH order_totals AS (
    SELECT o.region_id, SUM(o.amount) AS total_amount
    FROM demo_orders o
    GROUP BY o.region_id
)
SELECT *
FROM order_totals
```

### Findings

#### 1. [INFO] SELECT * over CTE or derived table (confidence: high)

- **Evidence:** A SELECT reading from `order_totals` projects `*`.
- **Why it can matter:** The star reads from CTEs/derived tables defined in this statement, so the returned columns are bounded by those inner projections rather than by a base table's full schema.
- **Context / may be intentional:** Often intentional as the final step of a CTE pipeline.
- **Recommendation:** Usually fine. List columns explicitly if the consumer depends on a stable column order.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 3 — orders_with_customers / sql (line 41)

- **Construction:** literal
- **Executed at:** line 47 (`conn.execute(text(...))`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT o.order_id, o.amount, c.customer_name
FROM demo_orders o, demo_customers c
WHERE o.customer_id = c.customer_id
  AND o.amount > 100
```

### Findings

#### 1. [LOW] Comma join with predicate in WHERE (confidence: high)

- **Evidence:** `c` is joined with a comma; WHERE links it via `o.customer_id = c.customer_id`.
- **Why it can matter:** This is an inner join written in implicit syntax. Results are correct as written, but the join condition is easy to lose when the WHERE clause is edited, which would silently turn it into a Cartesian product.
- **Recommendation:** Use explicit `JOIN ... ON` syntax.

### Suggested SQL (not applied)

Implicit comma join(s) rewritten as explicit `JOIN ... ON`.

```sql
SELECT
  o.order_id,
  o.amount,
  c.customer_name
FROM demo_orders AS o
JOIN demo_customers AS c
  ON o.customer_id = c.customer_id
WHERE
  o.amount > 100
```

**Equivalence basis:** For inner joins, moving AND-connected predicates from WHERE into ON does not change the result: σ[p∧q](A × B) = σ[q](A ⋈[p] B). ON and WHERE both keep only rows where the predicate is TRUE, so NULL handling, duplicate rows, and aggregation over the joined rows are unchanged. Preconditions verified on the parsed statement: every join in the rewritten SELECT is a comma join (no mixing with explicit JOIN, whose precedence differs); no `(+)` outer-join markers; only top-level AND conjuncts are moved; moved predicates use only alias-qualified columns, reference only tables already in scope, and contain no subqueries; every comma-joined table receives at least one linking predicate.

**Limitations:**

- Suggested SQL is regenerated by the parser: comments and formatting are not preserved, and some functions may be printed in a normalized form (e.g. `DATE(x)` as `TO_DATE(x)`). Review the diff before adopting it.
- Not executed against your schema or data. The test suite compares original and rewritten queries on synthetic DuckDB fixtures, which supports but does not prove equivalence for your tables.
- No performance improvement is claimed; optimizers usually plan both forms the same way. The benefit is that the join condition can no longer be dropped by editing the WHERE clause.

## Query 4 — orders_by_day / query (line 52)

- **Construction:** f-string
- **Placeholders:** `{run_date}`
- **Executed at:** line 57 (`session.sql`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT order_id, amount
FROM demo_orders
WHERE TO_DATE(created_at) = '{run_date}'
```

### Findings

#### 1. [MEDIUM] Function applied to a filtered column (confidence: medium)

- **Evidence:** `TO_DATE(created_at) = '{run_date}'` wraps `created_at` in `TO_DATE(created_at)` (expression shown as normalized by the parser).
- **Why it can matter:** The filter compares a computed value instead of the stored column. Depending on the engine this can limit index use or, on Snowflake, micro-partition pruning, so more data may be read.
- **Context / may be intentional:** Whether pruning or index use is actually affected depends on table size, clustering, and the engine's optimizer, none of which is visible here.
- **Recommendation:** Where semantics allow, compare the raw column to a range, e.g. `ts >= '2024-01-01' AND ts < '2024-01-02'` instead of `DATE(ts) = '2024-01-01'`. Check data types, time zones, NULL handling, and collation before changing it; no automatic rewrite is suggested.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

### Notes

- Interpolation placeholders were treated as single values or identifiers during parsing. If a placeholder injects a larger SQL fragment (a whole clause or condition), the findings may not reflect the executed query.

## Query 5 — accidental_product (line 63)

- **Construction:** literal
- **Executed at:** line 62 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT o.order_id, r.region_name FROM demo_orders o, demo_regions r WHERE o.amount > 0
```

### Findings

#### 1. [HIGH] Comma join with no linking predicate (Cartesian product) (confidence: high)

- **Evidence:** `r` is joined with a comma and no WHERE predicate references both `r` and another source (o).
- **Why it can matter:** Every row of one side is paired with every row of the other. All columns in WHERE are qualified, so no hidden link through an unqualified column is possible.
- **Recommendation:** Add the join predicate, or write CROSS JOIN explicitly if the product is intended.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 6 — bare_join (line 68)

- **Construction:** literal
- **Executed at:** line 68 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT o.order_id, s.shipment_id FROM demo_orders o JOIN demo_shipments s
```

### Findings

#### 1. [HIGH] JOIN without ON or USING (confidence: high)

- **Evidence:** `CROSS JOIN demo_shipments AS s` has no join condition.
- **Why it can matter:** The parser treats a JOIN with no condition as a cross join. Depending on the engine this is either rejected or returns every combination of rows, which is rarely what a bare JOIN intends.
- **Recommendation:** Add the intended ON condition, or write CROSS JOIN if a Cartesian product is intended.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 7 — calendar_grid (line 74)

- **Construction:** literal
- **Executed at:** line 73 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT d.day, r.region_id
FROM demo_calendar d
CROSS JOIN demo_regions r
WHERE d.day >= '2024-01-01'
```

### Findings

#### 1. [LOW] Explicit CROSS JOIN (confidence: high)

- **Evidence:** `CROSS JOIN demo_regions AS r`.
- **Why it can matter:** A CROSS JOIN returns every combination of rows. The keyword states that this is deliberate.
- **Context / may be intentional:** Commonly intentional: attaching a one-row parameter/aggregate CTE, or building a grid such as dates × entities. Output size is the product of both inputs' row counts.
- **Recommendation:** Keep it if a Cartesian product is intended; otherwise use an INNER JOIN with a predicate.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 8 — share_of_total (line 86)

- **Construction:** literal
- **Executed at:** line 85 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
WITH grand AS (SELECT SUM(amount) AS total FROM demo_orders)
SELECT o.order_id, o.amount / grand.total AS share
FROM demo_orders o
CROSS JOIN grand
WHERE o.amount IS NOT NULL
```

### Findings

#### 1. [INFO] Explicit CROSS JOIN (confidence: high)

- **Evidence:** `CROSS JOIN grand` — the joined relation is structurally at most one row.
- **Why it can matter:** A CROSS JOIN returns every combination of rows. The keyword states that this is deliberate.
- **Context / may be intentional:** Commonly intentional: attaching a one-row parameter/aggregate CTE, or building a grid such as dates × entities. Output size is the product of both inputs' row counts.
- **Recommendation:** Keep it if a Cartesian product is intended; otherwise use an INNER JOIN with a predicate.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 9 — latest_payment_per_order (line 98)

- **Construction:** literal
- **Executed at:** line 97 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT o.order_id,
       (SELECT MAX(p.paid_at) FROM demo_payments p WHERE p.order_id = o.order_id) AS last_paid
FROM demo_orders o
WHERE EXISTS (SELECT * FROM demo_refunds r WHERE r.order_id = o.order_id)
```

### Findings

#### 1. [LOW] Correlated subquery (confidence: high)

- **Evidence:** `SELECT MAX(p.paid_at) FROM demo_payments AS p WHERE p.order_id = o.order_id` references outer column(s) `o.order_id`.
- **Why it can matter:** A scalar subquery in the SELECT list is logically evaluated per outer row. Many optimizers decorrelate it, but support varies (Snowflake restricts some correlated forms).
- **Context / may be intentional:** Context-dependent: actual cost depends on the optimizer and execution plan.
- **Recommendation:** Consider a LEFT JOIN to a pre-aggregated CTE. Not rewritten automatically: equivalence requires the subquery to return at most one row per key, and COUNT-style aggregates return 0 instead of NULL for missing keys only in the subquery form.

#### 2. [INFO] Correlated subquery (confidence: high)

- **Evidence:** `SELECT * FROM demo_refunds AS r WHERE r.order_id = o.order_id` references outer column(s) `o.order_id`.
- **Why it can matter:** A correlated EXISTS / NOT EXISTS is the idiomatic semi-join form; optimizers commonly execute it as a join.
- **Context / may be intentional:** Context-dependent: actual cost depends on the optimizer and execution plan.
- **Recommendation:** No change needed unless profiling shows a problem.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 10 — all_regions (line 109)

- **Construction:** literal
- **Executed at:** line 109 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT region_id, region_name FROM demo_regions
```

### Findings

#### 1. [INFO] Query reads a table without a filter (confidence: low)

- **Evidence:** The outer SELECT reads `demo_regions` with no WHERE, LIMIT, GROUP BY, or QUALIFY.
- **Why it can matter:** All rows are returned. That is correct for small lookup tables, full exports, or when the caller needs every row, and expensive when the table is large.
- **Context / may be intentional:** Context-dependent: table size and the caller's intent are not visible in the source file.
- **Recommendation:** If only a subset is needed, filter in SQL rather than in Python.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 11 — customers_by_segment (line 115)

- **Construction:** literal
- **Executed at:** line 114 (`cursor.execute`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT c.customer_id, c.customer_name FROM demo_customers c WHERE c.segment = %(segment)s
```

### Findings

No findings from the implemented rules.

### Notes

- Interpolation placeholders were treated as single values or identifiers during parsing. If a placeholder injects a larger SQL fragment (a whole clause or condition), the findings may not reflect the executed query.

## Query 12 — purge_staging (line 121)

- **Construction:** literal
- **Executed at:** line 121 (`cursor.execute`)
- **Statement:** DELETE — mutating
- **Status:** analyzed

### Original SQL

```sql
DELETE FROM demo_orders_staging
```

### Findings

#### 1. [HIGH] DELETE without WHERE affects every row (confidence: high)

- **Evidence:** `DELETE` on `demo_orders_staging` has no WHERE clause.
- **Why it can matter:** Every row of the target table is modified or removed.
- **Context / may be intentional:** May be intentional for staging-table resets or full reloads.
- **Recommendation:** Confirm this is intended. If it is a full refresh, consider making that explicit (e.g. TRUNCATE or a documented comment); otherwise add the intended filter.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 13 — purge_cancelled (line 127)

- **Construction:** literal
- **Executed at:** line 126 (`cursor.execute`)
- **Statement:** DELETE — mutating
- **Status:** analyzed

### Original SQL

```sql
WITH cancelled AS (SELECT order_id FROM demo_orders WHERE status = 'cancelled')
DELETE FROM demo_order_items WHERE order_id IN (SELECT order_id FROM cancelled)
```

### Findings

No findings from the implemented rules.

## Query 14 — filtered_orders / sql (line 136)

- **Construction:** dynamic
- **Executed at:** line 139 (`cursor.execute`)
- **Status:** NOT ANALYZED — dynamic SQL

### Source expression (not analyzed)

```python
SELECT order_id FROM demo_orders WHERE 1 = 1
```

**Why it was not analyzed:** `sql` is extended with `+=` on line(s) 138; the final SQL depends on runtime control flow.

**Recommendation:** Review the runtime SQL manually, or log the final query text in a test run and analyze it separately.

## Query 15 — run_report / report_sql (line 144)

- **Construction:** dynamic
- **Executed at:** line 144 (`cursor.execute`)
- **Status:** NOT ANALYZED — dynamic SQL

### Source expression (not analyzed)

```python
report_sql
```

**Why it was not analyzed:** `report_sql` has no assignment visible in this file (for example, a function parameter or an imported name); its SQL is decided at runtime.

**Recommendation:** Review the runtime SQL manually, or log the final query text in a test run and analyze it separately.

## Query 16 — call_procedure (line 149)

- **Construction:** literal
- **Executed at:** line 149 (`cursor.execute`)
- **Statement:** COMMAND — unknown
- **Status:** NOT ANALYZED — unsupported syntax

### Original SQL

```sql
CALL demo_refresh_rollups(7)
```

**Not analyzed:** The snowflake parser could not fully parse this statement (it fell back to an opaque command), so no rules were applied.

No rules were applied, so the absence of findings says nothing about this query.

## Severity and confidence

- **HIGH** — likely correctness or row-multiplication risk (Cartesian products, unfiltered UPDATE/DELETE).
- **MEDIUM** — pattern that commonly increases work as data grows.
- **LOW** — clarity or maintainability concern that can lead to future defects.
- **INFO** — context-dependent observation; frequently intentional.
- **Confidence** reflects how certain the tool is that the pattern is present as described, not how certain it is that the pattern is a problem.

## Analysis limitations

- Static analysis only: the Python file is parsed, never executed or imported. SQL assembled at runtime (function parameters, `+=` in loops, imported constants, attribute lookups) is listed as not analyzed.
- Findings describe patterns in the SQL text. Table sizes, indexes, clustering, statistics, and execution plans are not available, so no finding is a measured performance result.
- Interpolation placeholders are assumed to stand for single values or identifiers.
- Rules were developed and tested against the snowflake dialect via sqlglot; other dialects are parsed but untested.
- Suggested SQL is never applied to the source file.

