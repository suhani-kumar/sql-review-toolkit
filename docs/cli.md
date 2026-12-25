# CLI reference

Installation options, commands, and exit codes.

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
- `1`: the `--fail-on` threshold was reached. Without `--baseline`, that means any finding at or above the severity, or any query that could not be analyzed. With `--baseline`, see [Comparing revisions](comparing-revisions.md).
- `2`: invalid input or arguments. This covers:
  - an input file that is missing, a directory, not a `.py` file, not UTF-8, or not valid Python;
  - an unknown `--dialect`;
  - an unwritable `-o` path;
  - invalid option values or combinations, such as `--similarity-threshold` without `--baseline` or outside (0, 1], or `--on-uncertain` without both `--baseline` and `--fail-on`.
- `3`: an unexpected internal error. The message starts with `internal error:`. It is deliberately not `1`, so a crash can never look like "findings found" to a CI step.

Without `--fail-on`, a successful run exits `0`, even when there are findings.

`--dialect` accepts any sqlglot dialect name, but the rules are only tested with `snowflake`, the default.
