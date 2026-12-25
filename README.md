# sql-review-toolkit

[![CI](https://github.com/suhani-kumar/sql-review-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/suhani-kumar/sql-review-toolkit/actions/workflows/ci.yml)

**Catches the `DELETE` without a `WHERE` hiding in your Python strings.**

`sql-review` finds the SQL inside a Python file, checks it for risky patterns, and reports each finding with its evidence, severity, and confidence. It never runs your code, and it needs no database, network, or API key.

![Terminal session: sql-review reads a Python file with three queries. It flags a DELETE without WHERE and an accidental Cartesian product as HIGH, reports a dynamically built query as NOT ANALYZED, and exits 1.](docs/assets/demo.svg)

<sub>Real output, colored for readability. See the [input](examples/demo/cleanup.py) and the [full report](examples/demo/REPORT.md).</sub>

## What makes it different

- **It admits what it can't see.** SQL built at runtime is reported as *not analyzed*, never as clean.
- **It separates severity from confidence.** How bad a pattern could be and how sure the tool is that it's there are two different questions.
- **It can gate CI on new problems only.** Compare two versions of a file and fail on what the change introduced, not on old findings.
- **It tests its own advice.** The one rewrite it suggests is checked by running original and rewritten queries in DuckDB, on data with NULLs, duplicates, and unmatched keys.

## Quick start

Requires Python 3.11 or later.

```bash
git clone https://github.com/suhani-kumar/sql-review-toolkit.git
cd sql-review-toolkit
python3 -m venv .venv && source .venv/bin/activate
pip install .

sql-review examples/demo/cleanup.py                    # Markdown report
sql-review examples/demo/cleanup.py --format json      # machine-readable
sql-review examples/demo/cleanup.py --fail-on high     # exit 1 on HIGH findings or unanalyzed SQL
```

## Review only what changed

```bash
sql-review examples/revision/after.py --baseline examples/revision/before.py --fail-on high
```

Queries are matched even if they were reformatted, moved, or edited. Each finding is then labelled **introduced**, **resolved**, **persisting**, or **undetermined**. "Resolved" means only that the rule stopped firing, not that the query is now correct or faster.

With `--fail-on`, the run fails on introduced findings. By default it also fails when the tool can't rule out a new problem; `--on-uncertain report` lists those cases without failing. The [full policy and matching rules](docs/comparing-revisions.md) are documented, along with a [sample comparison](examples/revision/REPORT.md).

## What it checks

| Area | Examples |
|---|---|
| Accidental row multiplication | Joins with no predicate, comma joins that link nothing, `ON 1 = 1` |
| Unfiltered changes | `UPDATE` or `DELETE` without `WHERE` |
| Patterns worth a second look | `SELECT *`, functions on filtered columns, correlated subqueries |

[All rules, severities, and the rewrite's preconditions →](docs/rules.md)

## How it works

```mermaid
flowchart LR
    A[Python file] --> B[Find SQL<br/>Python AST]
    B --> C[Protect placeholders]
    C --> D[Parse SQL<br/>sqlglot]
    D --> E[Run rules]
    E --> F[Markdown or JSON]
    B -. dynamic SQL .-> G[Not analyzed]
    D -. unsupported or invalid .-> G
    G --> F
```

Every check is deterministic, so the same input always gives the same report. There is no LLM involved.

## Tests

128 tests cover extraction, rules, false positives, rewrites, comparison, and exit codes. CI runs them on Python 3.11 and 3.14, along with the example commands and their exact exit codes.

```bash
pip install -e ".[dev]"
pytest -q
ruff check .
```

## Limitations

- It reads one file at a time (or one pair, when comparing), so SQL assembled across files is reported as not analyzed.
- Only the Snowflake dialect is tested.
- It has no schema, table sizes, or query plans, so it makes no performance claims.

[Full list of limitations →](docs/design.md#limitations)

## Documentation

- [CLI reference](docs/cli.md): options and exit codes
- [Rules and rewrite](docs/rules.md): what each rule reports, with a 16-query example
- [Comparing revisions](docs/comparing-revisions.md): matching, uncertainty, and CI behavior
- [Design](docs/design.md): principles, modules, and testing

## Background

Reviewing SQL embedded in Python came up in my internship work and stayed with me as an interesting problem. This repository is an independent implementation written from scratch. It uses only synthetic examples and contains no employer code, data, or internal documents.

## License

[MIT](LICENSE)
