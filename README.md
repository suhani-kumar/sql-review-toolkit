# sql-review-toolkit

[![CI](https://github.com/suhani-kumar/sql-review-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/suhani-kumar/sql-review-toolkit/actions/workflows/ci.yml)

Static analysis of SQL embedded in Python, with severity-rated findings and cautious rewrite recommendations.

`sql-review` reads a Python file, finds the SQL inside it, and writes a Markdown (or JSON) report. For each query, the report gives the source location, the original SQL, and findings with evidence, severity, and confidence. It also lists the context it could not see. The input file is parsed with Python's `ast` module and is never imported or executed. Everything runs locally and needs no API keys.

## The problem

Data code often keeps its SQL in Python strings: triple-quoted constants, f-strings passed to `session.sql()`, literals inside `cursor.execute()`. SQL linters do not see these queries, and Python linters do not understand them. A missing join predicate or an unfiltered `DELETE` can sit in a string for a long time before anyone reviews it as SQL.

## Background

Reviewing SQL embedded in Python came up in my internship work and stayed with me as an interesting problem. This repository is an independent implementation written from scratch. It uses only synthetic examples and contains no employer code, data, or internal documents.

## Design principles

| Principle | How the tool applies it |
|---|---|
| Separate severity from confidence | Each finding states how serious the pattern can be and how sure the tool is that it is present. Some rules are explicitly context-dependent. |
| Don't claim what static text can't show | Table size, indexes and plans aren't visible in a Python file. A SELECT without WHERE is INFO with low confidence; only an unfiltered `UPDATE`/`DELETE` is HIGH. |
| Classify statements from the parse tree | Read-only vs mutating comes from the parsed statement root, because `WITH ... DELETE`, `INSERT ... WITH` and `CREATE TABLE AS WITH` all start misleadingly. |
| Check equivalence, don't assert it | There is one rewrite, emitted only when stated preconditions hold, with its equivalence basis printed and tested on fixtures. |
| Never report unanalyzed SQL as clean | Parse errors, unsupported syntax and dynamic SQL are reported as **not analyzed**. |
| Report, don't modify | The tool never edits source; the CLI report is the reviewable unit. |

## Deterministic checks vs LLM-assisted analysis

**All analysis in this version is deterministic**: AST extraction plus rules over a sqlglot parse tree. The same input always produces the same report. There is no LLM component and no network access at runtime. If an optional LLM layer is added later, its output should be labelled separately from these rule findings.

## Architecture

```
reporting.py ──► extract.py ──► placeholders.py ──► analyze.py ──► rules.py ──► report.py ──► Markdown / JSON
  (input)        Python AST      {x}, %s → tokens    sqlglot parse    findings     rewrite.py
                 no execution                        (Snowflake)                  (suggested SQL only)
```

- **[extract.py](src/sql_review/extract.py)** walks the Python AST and finds SQL in:
  - string assignments,
  - arguments to `execute`, `executemany`, `executescript`, `read_sql`, `read_sql_query`, `sql`, and `text`,
  - other string literals that look like SQL statements.

  For each query it records the line range, enclosing function (qualified, e.g. `Repo.load.inner`), variable name, and every call site. It reconstructs literals, f-strings, `.format()` and `%` templates, and concatenations of literals and literal-bound names. Interpolations stay visible as `{expr}` or `%(name)s`. A variable defined once and executed in several places is reported once, with all its call sites. SQL that comes from a function parameter, is extended with `+=`, or is concatenated with unknown values is reported as dynamic rather than guessed.
- **[placeholders.py](src/sql_review/placeholders.py)** swaps placeholders for parser-safe tokens before parsing and restores them in any SQL the tool prints.
- **[analyze.py](src/sql_review/analyze.py)** parses the SQL with [sqlglot](https://github.com/tobymao/sqlglot) using the Snowflake dialect, classifies each statement from its parse tree, and runs the rules. If sqlglot falls back to an opaque `Command` node for syntax it does not support, the query is marked *unsupported syntax* and no rules run on it.
- **[rules.py](src/sql_review/rules.py)** holds the rules, listed below.
- **[rewrite.py](src/sql_review/rewrite.py)** contains the one implemented rewrite.
- **[report.py](src/sql_review/report.py)** renders the Markdown and JSON output.
- **[compare.py](src/sql_review/compare.py)** and **[compare_report.py](src/sql_review/compare_report.py)** implement revision comparison (`--baseline`). Both files go through the unchanged single-file pipeline, and only the two resulting reports are compared.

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

**What the fixture comparison establishes:** [tests/test_rewrite_equivalence.py](tests/test_rewrite_equivalence.py) runs six original/rewritten pairs in DuckDB on synthetic tables with NULL keys, unmatched keys, NULL amounts, and duplicate rows. It compares the result multisets, and they matched in every case. This supports, but does not prove, equivalence on other data, and it was not run on Snowflake. A control test confirms the harness tells an inner join from a left join on the same fixtures.

The rewrite is printed by sqlglot, so comments and formatting are lost and some functions are printed in normalized form (e.g. `DATE` → `TO_DATE`). No performance gain is claimed. The benefit is that the join condition can no longer be dropped by editing `WHERE`.

## Installation

Requires Python ≥ 3.11. Verified locally on Python 3.14.8 with sqlglot 30.35.0, pytest 9.2.0, duckdb 2.0.1, and ruff 0.17.6. CI runs on Python 3.11 (the minimum) and 3.14; the first run passed on both on 2026-12-25.

```bash
git clone https://github.com/suhani-kumar/sql-review-toolkit.git
cd sql-review-toolkit
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"      # runtime dependency is sqlglot; dev adds pytest, duckdb, and ruff
```

Other install options:
- `pip install .` installs the CLI with sqlglot only.
- `.[test]` adds just pytest and duckdb.

A non-editable `pip install ".[dev]"` into a fresh virtual environment was verified. It passes the full test suite, `ruff check .`, and `scripts/ci_examples.sh`, and `pip check` reports no broken requirements.

## CLI usage

```bash
sql-review examples/orders_app/reporting.py                    # Markdown report to stdout
sql-review examples/orders_app/reporting.py -o report.md       # write to a file
sql-review examples/orders_app/reporting.py --format json      # machine-readable
sql-review path/to/file.py --fail-on high                      # exit 1 on HIGH findings or any unanalyzed query
python -m sql_review path/to/file.py                           # equivalent module form

# revision comparison
sql-review examples/revision/after.py --baseline examples/revision/before.py
sql-review new.py --baseline old.py --fail-on high               # exit 1 on newly introduced HIGH findings or uncertainty
sql-review new.py --baseline old.py --fail-on high --on-uncertain report  # exit 1 only on introduced findings
sql-review new.py --baseline old.py --similarity-threshold 0.85  # stricter pairing of edited queries
```

Exit codes:
- `0`: report produced.
- `1`: the `--fail-on` threshold was reached. Without `--baseline`, that means any finding at or above the severity, or any query that could not be analyzed. With `--baseline`, see below.
- `2`: invalid input or arguments. This covers:
  - an input file that is missing, a directory, not a `.py` file, not UTF-8, or not valid Python;
  - an unknown `--dialect`;
  - an unwritable `-o` path;
  - invalid option values or combinations, such as `--similarity-threshold` without `--baseline` or outside (0, 1], or `--on-uncertain` without both `--baseline` and `--fail-on`.
- `3`: an unexpected internal error. The message starts with `internal error:`. It is deliberately not `1`, so a crash can never look like "findings found" to a CI step.

Without `--fail-on`, a successful run exits `0`, even when there are findings.

`--dialect` accepts any sqlglot dialect name, but the rules are only tested with `snowflake`, the default.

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

**Example.** [examples/revision/before.py](examples/revision/before.py) → [after.py](examples/revision/after.py). The full output is in [examples/revision/REPORT.md](examples/revision/REPORT.md). Summary of the verified run:

- Query matching: 3 exact · 1 moved · 4 modified · 1 similar · 1 added · 1 removed · 1 ambiguous revised · 2 ambiguous baseline
- Findings: 2 introduced · 1 resolved · 2 persisting · 1 undetermined · 2 on removed queries
- Exit status:
  - `0` without `--fail-on`;
  - `1` with `--fail-on high`, because of a new Cartesian-product query and a query that became dynamic;
  - still `1` with `--on-uncertain report`, because the introduced HIGH finding alone fails.

[examples/revision/after_clean.py](examples/revision/after_clean.py) is a clean revision of the same baseline. It reformats one query, fixes the Cartesian join, and removes one query. It exits `0` under `--fail-on high`: 0 introduced, 1 resolved, and 3 persisting findings, one of them a pre-existing HIGH.

Notable cases in this example:
- `daily_totals` was reformatted and commented, and still matches exactly.
- `open_orders_north` and `open_orders_south` share the same SQL; only the edited copy is *modified*.
- Two identical `DELETE`s were merged into one new function, which is reported as ambiguous.

**Similarity threshold, measured.** Score for each pair of queries in [tests/test_compare.py](tests/test_compare.py), each executed from a renamed function:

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

## Example report

[examples/orders_app/reporting.py](examples/orders_app/reporting.py) is a synthetic module that mixes problematic and intentional patterns. The full generated report is in [examples/orders_app/REPORT.md](examples/orders_app/REPORT.md). Its summary:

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

## Tests

```bash
pytest
```

128 tests, all passing at the time of writing. They cover:
- **Extraction:** line ranges, qualified function names, call-site deduplication, f-string, `.format`, and `%` placeholders, dynamic-SQL reporting, ignoring docstrings and non-SQL strings, and a check that the input file is never executed.
- **Rules:** each rule, plus false-positive cases (`EXISTS (SELECT *)`, `COUNT(*)`, functions on the constant side, aggregates without `WHERE`, uncorrelated `IN`), statement classification including `WITH ... DELETE`, and parse-error and unsupported-syntax reporting.
- **Rewrites:** placeholder round-trips, refusal cases, and the DuckDB equivalence comparison.
- **CLI:** output formats, exit codes, and invalid input.
- **Revision comparison:** line shifts, reformatting, comments, hints and string literals, edited, repeated, added, removed, and moved queries, ambiguous fingerprint and similarity matches, the threshold measurements above, finding subjects and severity changes, unanalyzed SQL, the uncertainty policy, deterministic output, and comparison exit codes.
- **Error exit codes:** non-UTF-8, directory, unknown dialect, unwritable output, invalid arguments, and internal errors (exit 3).

Lint, with the rules configured in `pyproject.toml` (pyflakes plus pycodestyle `E`/`W`, without line length):

```bash
ruff check .
```

### Continuous integration

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on pushes to `main` and on pull requests, using Python 3.11 and 3.14. It:
1. installs the package non-editably with `.[dev]`;
2. runs `pytest -q` and `ruff check .`;
3. runs [scripts/ci_examples.sh](scripts/ci_examples.sh).

The script runs the documented example commands and checks each **exact** exit code plus an output marker:
- a clean comparison exits 0;
- an introduced HIGH finding exits 1 under `--fail-on high`;
- a missing baseline, a non-Python baseline, and option misuse each exit 2;
- the single-file examples exit 0 and 1.

Requiring the exact code and the marker means a crash (3) or a usage error (2) cannot satisfy a check that expects 1. This was confirmed by running the script against stand-in commands that always exit 3, or always exit 1: both made it fail. The script also runs locally: `bash scripts/ci_examples.sh`.

## Limitations

- **Single file, static only.** Imported constants, parameters, and SQL built across functions are reported as dynamic, not analyzed. `self.X` / `cls.X` is resolved only to a single class-body constant that is never reassigned on the instance. When a name is assigned more than once in a scope, the latest assignment before the call is used, and the report says so.
- **Placeholders are treated as single values or identifiers.** If `{where_clause}` injects a whole clause, the findings may not match the executed SQL. Queries with placeholders carry a note to this effect.
- **Extraction heuristics.** Strings outside execution calls count as SQL only if they start with a statement keyword and contain a second SQL keyword. `DataFrame.query()` is deliberately excluded.
- **Dialect.** Only Snowflake is tested. Statements sqlglot cannot fully parse (e.g. `CALL` in sqlglot 30.35) are reported as not analyzed.
- **No schema.** Rules that need to resolve unqualified columns report lower confidence instead of guessing.
- **Revision comparison** matches queries heuristically:
  - Edits that change most of a short query, made together with a rename, can fall below the similarity threshold and appear as one removed and one added query.
  - A changed finding subject, such as a renamed alias, appears as one resolved and one introduced finding.
  - Only one file pair is compared at a time, and SQL that moves between files is not tracked.
- **Not implemented yet:** redundant CTEs, DISTINCT masking join duplication, ORDER BY in subqueries, implicit type conversion, parameterization advice, and any source modification or fix workflow.

## License

MIT. See [LICENSE](LICENSE).
