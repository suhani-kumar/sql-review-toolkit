# Rules and rewrite

What each rule reports, and when the one rewrite is offered.

## Supported patterns

| Rule | Severity | Notes |
|---|---|---|
| `select-star` | MEDIUM on base tables; INFO when every source is a CTE or derived table | Ignored inside `EXISTS` and in `COUNT(*)`. Never rewritten, because the needed columns are unknown. |
| `join-without-predicate` | HIGH | `a JOIN b` with no `ON`/`USING`. sqlglot parses this the same as `CROSS JOIN`, so the tool checks the original tokens to tell them apart. |
| `explicit-cross-join` | LOW; INFO when the joined side is structurally ≤ 1 row | Labelled as commonly intentional (date grids, one-row parameter or aggregate CTEs). |
| `implicit-cross-join` | HIGH when every column is qualified and nothing links the tables; MEDIUM / low confidence when unqualified columns make it undecidable | Comma joins. |
| `implicit-join-syntax` | LOW | Comma join whose predicate is in `WHERE`. A rewrite is suggested. |
| `join-predicate-not-linking` | HIGH / MEDIUM | `ON TRUE`, `ON 1 = 1`, or an `ON` that filters only one side. |
| `function-on-filter-column` | MEDIUM, medium confidence | e.g. `DATE(ts) = '…'`, `UPPER(name) LIKE …`, `CAST(code AS INT) IN (…)` in `WHERE`. Skipped when both sides reference columns or the function is on the constant side. |
| `no-where-clause` | INFO, low confidence | Outer SELECT on a base table with no `WHERE`, `LIMIT`, `GROUP BY`, `QUALIFY`, or aggregate. Context-dependent. |
| `unfiltered-mutation` | HIGH | `UPDATE` or `DELETE` without `WHERE`, labelled as possibly intentional (staging reset). |
| `correlated-subquery` | LOW in the SELECT list; INFO in `EXISTS` and `WHERE` | Only columns explicitly qualified with an outer alias count. sqlglot's own scope analysis treats any unqualified column as external, which would misreport `IN (SELECT y FROM z)`. |

The tool makes no claims about table size, indexes, clustering, or execution plans, because it has no evidence for them.

### Rewrite: comma join → explicit `JOIN ... ON`

This is the only transformation. It is produced only when all of these hold:
- every join in that SELECT is a comma join,
- there are no `(+)` outer-join markers,
- the moved predicates are top-level `AND` conjuncts that use only alias-qualified columns and contain no subqueries,
- every comma-joined table receives at least one linking predicate.

**Equivalence basis:** for inner joins, σ[p∧q](A × B) = σ[q](A ⋈[p] B). `ON` and `WHERE` both keep only rows where the predicate is TRUE, so NULLs, duplicate rows, and aggregation see the same input.

**What the fixture comparison establishes:** [tests/test_rewrite_equivalence.py](../tests/test_rewrite_equivalence.py) runs six original/rewritten pairs in DuckDB on synthetic tables with NULL keys, unmatched keys, NULL amounts, and duplicate rows. It compares the result multisets, and they matched in every case. This supports, but does not prove, equivalence on other data, and it was not run on Snowflake. A control test confirms the harness tells an inner join from a left join on the same fixtures.

The rewrite is printed by sqlglot, so comments and formatting are lost and some functions are printed in normalized form (e.g. `DATE` → `TO_DATE`). No performance gain is claimed. The benefit is that the join condition can no longer be dropped by editing `WHERE`.

## Example report

[examples/orders_app/reporting.py](../examples/orders_app/reporting.py) is a synthetic module that mixes problematic and intentional patterns. The full generated report is in [examples/orders_app/REPORT.md](../examples/orders_app/REPORT.md). Its summary:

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

A few rows worth noting:
- Query 1 is executed from two functions and appears once, listing both call sites.
- Query 13 starts with `WITH` and is correctly classified as mutating.
- Query 11 keeps its `%(segment)s` bind placeholder, and query 4 keeps its `{run_date}` f-string placeholder, in the report.
