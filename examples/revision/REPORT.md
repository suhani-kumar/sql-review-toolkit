# SQL Review Comparison

- **Baseline:** `examples/revision/before.py` (12 queries)
- **Revised:** `examples/revision/after.py` (11 queries)
- **Dialect:** snowflake
- **Similarity threshold:** 0.8
- **Query matching:** 3 exact · 1 moved · 4 modified · 1 similar · 1 added · 1 removed · 1 ambiguous revised · 2 ambiguous baseline
- **Findings:** 2 introduced · 1 resolved · 2 persisting · 1 undetermined · 2 on removed queries
- **Revised queries not analyzed:** 1 new or newly unanalyzable · 0 also unanalyzed in baseline
- **Comparison uncertainty:** 1 ambiguous revised · 1 new or newly unanalyzable revised. With `--fail-on`, these fail the run by default (`--on-uncertain fail`); see the README for the exact policy.

> A resolved finding means the static rule that fired on the baseline query no longer fires on the matched revised query. It does not establish that the revised SQL is correct, equivalent to the baseline, or faster.

## Introduced findings

| Query | Location | Rule | Severity | Finding | Basis |
|---|---|---|---|---|---|
| #3 | region_names (line 23) | `select-star` | MEDIUM | SELECT * reads every column | query text changed |
| #11 | customers_with_segments (line 70) | `implicit-cross-join` | HIGH | Comma join with no linking predicate (Cartesian product) | new query |

Evidence:

- Revised #3 `select-star`: A SELECT reading from `demo_regions` projects `*`.
- Revised #11 `implicit-cross-join`: `s` is joined with a comma and no WHERE predicate references both `s` and another source (c).

## Resolved findings

Listed against the baseline query; the matched revised query is shown under Query matching.

| Query | Location | Rule | Severity | Finding | Basis |
|---|---|---|---|---|---|
| #2 | orders_with_customers (line 15) | `implicit-cross-join` | HIGH | Comma join with no linking predicate (Cartesian product) | query text changed |

## Persisting findings

| Baseline → revised | Rule | Severity | Finding | Note |
|---|---|---|---|---|
| #4 → #4 | `function-on-filter-column` | MEDIUM | Function applied to a filtered column |  |
| #7 → #7 | `join-without-predicate` | HIGH | JOIN without ON or USING |  |

## Undetermined findings

Whether these findings were introduced or resolved cannot be decided: the query is ambiguously matched or no longer analyzable.

| Baseline | Revised | Rule | Severity | Finding | Basis |
|---|---|---|---|---|---|
| #12 | #10 | `select-star` | MEDIUM | SELECT * reads every column | revised query not analyzed (dynamic) |

## Findings on removed queries

These queries have no match in the revised file; their findings are not counted as resolved.

| Query | Location | Rule | Severity | Finding | Basis |
|---|---|---|---|---|---|
| #9 | legacy_export (line 51) | `select-star` | MEDIUM | SELECT * reads every column | query removed |
| #9 | legacy_export (line 51) | `no-where-clause` | INFO | Query reads a table without a filter | query removed |

## Queries not analyzed

For these queries, findings cannot be compared. Under `--fail-on`, revised queries that are new or newly unanalyzable are comparison uncertainty; queries already unanalyzed in the baseline never fail the run.

| Baseline | Revised | Location | Baseline status | Revised status | Effect |
|---|---|---|---|---|---|
| #12 | #10 | open_orders / sql (line 62) | analyzed | NOT ANALYZED — dynamic SQL | coverage lost; uncertainty under `--fail-on` |

## Ambiguous matches

| Revised query | Location | Candidate baseline queries | Reason |
|---|---|---|---|
| #9 | archive_all (line 58) | #10, #11 | identical SQL appears in 2 unmatched baseline and 1 unmatched revised queries with different function/variable context |

None of these queries is paired. Their findings, and those of unpaired baseline candidates, are undetermined.

## Query matching

| Baseline | Revised | Baseline location | Revised location | Match | Similarity |
|---|---|---|---|---|---|
| #1 | #1 | ACTIVE_ACCOUNTS_SQL (line 6) | ACTIVE_ACCOUNTS_SQL (line 8) | exact |  |
| #2 | #2 | orders_with_customers (line 15) | orders_with_customers (line 17) | modified | 0.83 |
| #3 | #3 | region_names (line 20) | region_names (line 23) | modified | 0.77 |
| #4 | #4 | daily_totals (line 25) | daily_totals (line 28) | exact |  |
| #5 | #5 | open_orders_north (line 29) | open_orders_north (line 39) | exact |  |
| #6 | #6 | open_orders_south (line 34) | open_orders_south (line 43) | modified | 0.85 |
| #7 | #7 | shipment_report (line 39) | shipments_by_order (line 47) | moved |  |
| #8 | #8 | refund_summary (line 45) | approved_refunds (line 52) | similar | 0.90 |
| — | #9 | — | archive_all (line 58) | ambiguous (candidates #10, #11) |  |
| #12 | #10 | open_orders / sql (line 64) | open_orders / sql (line 62) | modified | 0.91 |
| — | #11 | — | customers_with_segments (line 70) | added |  |
| #9 | — | legacy_export (line 51) | — | removed |  |
| #10 | — | archive_orders (line 55) | — | ambiguous (candidates #9) |  |
| #11 | — | archive_refunds (line 60) | — | ambiguous (candidates #9) |  |

## Changed SQL

### Baseline #2 → revised #2 (modified)

Baseline:

```sql
SELECT o.order_id, c.customer_name FROM demo_orders o, demo_customers c WHERE o.amount > 100
```

Revised:

```sql
SELECT o.order_id, c.customer_name FROM demo_orders o JOIN demo_customers c ON o.customer_id = c.customer_id WHERE o.amount > 100
```

### Baseline #3 → revised #3 (modified)

Baseline:

```sql
SELECT region_id, region_name FROM demo_regions WHERE active
```

Revised:

```sql
SELECT * FROM demo_regions WHERE active
```

### Baseline #6 → revised #6 (modified)

Baseline:

```sql
SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'
```

Revised:

```sql
SELECT o.order_id FROM demo_orders o WHERE o.status = 'open' AND o.region = 'south'
```

### Baseline #8 → revised #8 (similar)

Baseline:

```sql
SELECT r.order_id, r.amount, r.status FROM demo_refunds r WHERE r.amount > 0 AND r.status = 'approved'
```

Revised:

```sql
SELECT r.order_id, r.amount, r.status FROM demo_refunds r WHERE r.amount > 0 AND r.status = 'approved' AND r.region = 'south'
```

### Baseline #12 → revised #10 (modified)

Baseline:

```sql
SELECT * FROM demo_orders WHERE status = 'open'
```

Revised (not analyzed: `sql` is extended with `+=` on line(s) 64; the final SQL depends on runtime control flow; static text shown is incomplete):

```sql
SELECT * FROM demo_orders WHERE status = 'open'
```

## Comparison limitations

- Both files are parsed, never executed. All single-file analysis limitations apply to each side.
- Queries are matched by function/variable context and normalized SQL; line numbers are ignored. Normalization removes whitespace, comments, keyword case, and unquoted-identifier case, and keeps placeholder text and `/*+ ... */` hint comments.
- Edited queries without a unique context match are paired by text similarity of normalized SQL (threshold 0.8, required margin 0.1, and at least one table in common). A similarity match is a heuristic, not proof that both versions serve the same purpose; edits that change most of a short query may fall below the threshold and appear as one removed and one added query.
- Ambiguous candidates are never paired. Findings on ambiguous queries, on either side, are undetermined: neither introduced nor resolved.
- Findings are compared by rule ID plus a rule-specific subject (for example the joined alias). Changing that subject, such as renaming an alias, shows as one resolved and one introduced finding.

