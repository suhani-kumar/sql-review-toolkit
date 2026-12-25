# Comparing revisions

How `--baseline` matches queries, classifies findings, and sets the exit status. The original spec is in [revision-comparison.md](revision-comparison.md).

## Revision comparison

`sql-review AFTER.py --baseline BEFORE.py` analyzes both files with the same pipeline and reports each finding as one of:

- **introduced**: fires on the revised query but not on its matched baseline query; or the query is new; or the baseline query was not analyzable.
- **resolved**: fired on the baseline query and does not fire on the matched revised query.
- **persisting**: fires on both. A severity change, such as LOW → INFO, is noted.
- **undetermined**: whether the finding was introduced or resolved cannot be decided. Either the query is ambiguously matched (on either side), or the baseline query was analyzed but the revised one is not (coverage lost).
- **on removed queries**: the baseline query has no match. These findings are listed separately and **not** counted as resolved.

**What "resolved" means:** the static rule no longer fires on the matched query. It does not show that the revised SQL is correct, equivalent to the baseline, or faster, and the report says so.

**Query matching.** Line numbers are ignored. Passes run in this order, each on the queries still unmatched:

1. **exact**: same normalized SQL in the same function/variable context. Identical queries in one context are paired in order and marked *positional*.
2. **moved**: same normalized SQL in a different context, unique on both sides, e.g. a renamed function.
3. **modified**: the same context on both sides, unique on each, but with different SQL.
4. **similar**: no context match, but the two queries share at least one table and have text similarity ≥ the threshold (default 0.8). Each must be the other's best candidate by a margin of 0.1.
5. Remaining queries are **ambiguous**, **added**, or **removed**:
   - A revised query is **ambiguous** if its plausible baseline candidates could not be paired confidently. That covers identical SQL in several unmatched contexts (pass 2), and similarity candidates at or above the threshold that are not a clear mutual best (pass 4). The baseline candidates left unpaired are ambiguous too.
   - A revised query with no plausible unpaired candidate is **added**, even if a similar baseline query exists that was confidently paired with something else. A baseline query with no counterpart is **removed**.

Ambiguous queries are never paired. Their findings are **undetermined**, not introduced, resolved, or removed.

**Normalized SQL.** sqlglot regenerates the SQL with `normalize=True, comments=False`. This was checked on sqlglot 30.35.0:
- whitespace, `--` and `/* */` comments, keyword case, and unquoted-identifier case are ignored;
- quoted-identifier case, string literals (including `--` inside them), and placeholder text are kept;
- Snowflake `/*+ ... */` hints are read as plain comments, so the tool adds them back to keep them significant.

**Finding identity.** Findings are compared by rule ID plus a `subject`. The subject is set only on rules that can fire more than once in a query: the joined alias, the SELECT's sources, the wrapped function and columns, or the outer columns of a correlated subquery. It is not shown in single-file Markdown or JSON, so that output is unchanged byte for byte.

**`--fail-on` with `--baseline`.** The command exits 1 if any **introduced** finding is at or above the severity.

**Comparison uncertainty** is a revised query for which the tool cannot rule out a newly introduced finding at that severity. That is either:
- an **ambiguous** revised query with a finding at or above the severity; or
- a **new or newly unanalyzable** revised query: a new query that cannot be analyzed, a matched query that lost coverage, or an ambiguous query that cannot be analyzed.

`--on-uncertain` sets how uncertainty affects the exit status:
- `fail` (default): uncertainty also exits 1. A comparison that cannot rule out a new problem does not pass.
- `report`: uncertainty is listed in the report but does not affect the exit status.

The command never fails on:
- persisting findings;
- findings on removed queries;
- undetermined findings on ambiguous *baseline* queries;
- queries that were unanalyzed in both versions.

Without `--fail-on`, comparison always exits 0.

**Change from the previous version.** Findings on ambiguous queries used to be reported as introduced (revised side) or as on removed queries (baseline side). They are now undetermined. Under the default `--on-uncertain fail`, every input that failed before still fails, now as uncertainty rather than as an introduced finding. The one exception is an ambiguous revised query whose only candidates were confidently paired with other queries. That is now classified as added, so its findings are introduced and it still fails.

**Example.** [examples/revision/before.py](../examples/revision/before.py) → [after.py](../examples/revision/after.py). The full output is in [examples/revision/REPORT.md](../examples/revision/REPORT.md). Summary of the verified run:

- Query matching: 3 exact · 1 moved · 4 modified · 1 similar · 1 added · 1 removed · 1 ambiguous revised · 2 ambiguous baseline
- Findings: 2 introduced · 1 resolved · 2 persisting · 1 undetermined · 2 on removed queries
- Exit status:
  - `0` without `--fail-on`;
  - `1` with `--fail-on high`, because of a new Cartesian-product query and a query that became dynamic;
  - still `1` with `--on-uncertain report`, because the introduced HIGH finding alone fails.

[examples/revision/after_clean.py](../examples/revision/after_clean.py) is a clean revision of the same baseline. It reformats one query, fixes the Cartesian join, and removes one query. It exits `0` under `--fail-on high`: 0 introduced, 1 resolved, and 3 persisting findings, one of them a pre-existing HIGH.

Notable cases in this example:
- `daily_totals` was reformatted and commented, and still matches exactly.
- `open_orders_north` and `open_orders_south` share the same SQL; only the edited copy is *modified*.
- Two identical `DELETE`s were merged into one new function, which is reported as ambiguous.

**Similarity threshold, measured.** Score for each pair of queries in [tests/test_compare.py](../tests/test_compare.py), each executed from a renamed function:

| Pair | Score | Paired at 0.8? |
|---|---|---|
| WHERE condition added | 0.85 | yes |
| column added to SELECT | 0.92 | yes |
| comma join fixed to `JOIN ... ON` | 0.86 | yes |
| `SELECT a, b` → `SELECT *` | 0.74 | no |
| aggregate with added `AS` alias and `WHERE` | 0.79 | no |
| `SELECT a FROM t WHERE x = 1` vs `SELECT b FROM u WHERE y = 1` (unrelated) | 0.89 | no: no common table |

Short queries share most of their SQL skeleton, which is why the shared-table requirement exists. The score also depends on identifier length: the same aggregate edit scored 0.80 with longer table names.

These thresholds only apply when the function/variable context also changed. An edit inside an unchanged function is matched by context (pass 3) without any threshold.
