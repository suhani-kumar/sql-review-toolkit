# SQL Review Report

- **Source:** `examples/demo/cleanup.py`
- **Dialect:** snowflake
- **Queries found:** 3 (2 analyzed, 1 not fully analyzed)
- **Findings:** 2 high · 0 medium · 0 low · 0 info

## Summary

| # | Location | Statement | Status | Highest severity | Issues |
|---|----------|-----------|--------|------------------|--------|
| 1 | purge_staging (line 2) | DELETE (mutating) | analyzed | HIGH | DELETE without WHERE affects every row |
| 2 | revenue_by_customer (line 6) | SELECT (read-only) | analyzed | HIGH | Comma join with no linking predicate (Cartesian product) |
| 3 | search_orders (line 14) | — | NOT ANALYZED — dynamic SQL | — | NOT ANALYZED — dynamic SQL |

## Query 1 — purge_staging (line 2)

- **Construction:** literal
- **Executed at:** line 2 (`cursor.execute`)
- **Statement:** DELETE — mutating
- **Status:** analyzed

### Original SQL

```sql
DELETE FROM staging_orders
```

### Findings

#### 1. [HIGH] DELETE without WHERE affects every row (confidence: high)

- **Evidence:** `DELETE` on `staging_orders` has no WHERE clause.
- **Why it can matter:** Every row of the target table is modified or removed.
- **Context / may be intentional:** May be intentional for staging-table resets or full reloads.
- **Recommendation:** Confirm this is intended. If it is a full refresh, consider making that explicit (e.g. TRUNCATE or a documented comment); otherwise add the intended filter.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 2 — revenue_by_customer (line 6)

- **Construction:** literal
- **Executed at:** line 6 (`session.sql`)
- **Statement:** SELECT — read-only
- **Status:** analyzed

### Original SQL

```sql
SELECT c.name, o.amount
FROM orders o, customers c
WHERE o.status = 'paid'
```

### Findings

#### 1. [HIGH] Comma join with no linking predicate (Cartesian product) (confidence: high)

- **Evidence:** `c` is joined with a comma and no WHERE predicate references both `c` and another source (o).
- **Why it can matter:** Every row of one side is paired with every row of the other. All columns in WHERE are qualified, so no hidden link through an unqualified column is possible.
- **Recommendation:** Add the join predicate, or write CROSS JOIN explicitly if the product is intended.

### Suggested SQL

No safe rewrite could be established from the available context; the original SQL above is preserved. Apply the recommendations manually.

## Query 3 — search_orders (line 14)

- **Construction:** dynamic
- **Executed at:** line 14 (`cursor.execute`)
- **Status:** NOT ANALYZED — dynamic SQL

### Source expression (not analyzed)

```python
'SELECT id FROM orders ' + where_clause
```

**Why it was not analyzed:** `where_clause` is not bound to a string literal visible in this file.

**Recommendation:** Review the runtime SQL manually, or log the final query text in a test run and analyze it separately.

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

