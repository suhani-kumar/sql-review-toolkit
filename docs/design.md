# Design

Principles, module responsibilities, testing, and limitations.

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

- **[extract.py](../src/sql_review/extract.py)** walks the Python AST and finds SQL in:
  - string assignments,
  - arguments to `execute`, `executemany`, `executescript`, `read_sql`, `read_sql_query`, `sql`, and `text`,
  - other string literals that look like SQL statements.

  For each query it records the line range, enclosing function (qualified, e.g. `Repo.load.inner`), variable name, and every call site. It reconstructs literals, f-strings, `.format()` and `%` templates, and concatenations of literals and literal-bound names. Interpolations stay visible as `{expr}` or `%(name)s`. A variable defined once and executed in several places is reported once, with all its call sites. SQL that comes from a function parameter, is extended with `+=`, or is concatenated with unknown values is reported as dynamic rather than guessed.
- **[placeholders.py](../src/sql_review/placeholders.py)** swaps placeholders for parser-safe tokens before parsing and restores them in any SQL the tool prints.
- **[analyze.py](../src/sql_review/analyze.py)** parses the SQL with [sqlglot](https://github.com/tobymao/sqlglot) using the Snowflake dialect, classifies each statement from its parse tree, and runs the rules. If sqlglot falls back to an opaque `Command` node for syntax it does not support, the query is marked *unsupported syntax* and no rules run on it.
- **[rules.py](../src/sql_review/rules.py)** holds the rules, documented in [rules.md](rules.md).
- **[rewrite.py](../src/sql_review/rewrite.py)** contains the one implemented rewrite.
- **[report.py](../src/sql_review/report.py)** renders the Markdown and JSON output.
- **[compare.py](../src/sql_review/compare.py)** and **[compare_report.py](../src/sql_review/compare_report.py)** implement revision comparison (`--baseline`). Both files go through the unchanged single-file pipeline, and only the two resulting reports are compared.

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

[.github/workflows/ci.yml](../.github/workflows/ci.yml) runs on pushes to `main` and on pull requests, using Python 3.11 and 3.14. It:
1. installs the package non-editably with `.[dev]`;
2. runs `pytest -q` and `ruff check .`;
3. runs [scripts/ci_examples.sh](../scripts/ci_examples.sh).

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
