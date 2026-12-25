# CLAUDE.md

## Purpose
`sql-review-toolkit` statically reviews SQL embedded in a Python file and writes a Markdown or JSON report with severity- and confidence-rated findings and cautious suggested SQL. All checks are deterministic, with no LLM and no network.

## Architecture (`src/sql_review/`)
- `extract.py`: Python `ast` → `ExtractedQuery` (lines, function, variable, call sites, placeholders, dynamic reason)
- `placeholders.py`: swaps `{x}`/`%s` for parser tokens and back
- `analyze.py`: sqlglot parse (default dialect `snowflake`), statement classification, runs rules
- `rules.py`: rules, each with a stable `rule_id`
- `rewrite.py`: the only rewrite (comma join → `JOIN ... ON`)
- `report.py`, `cli.py`: output and entry point
- `compare.py`, `compare_report.py`: `--baseline` revision comparison over two `FileReport`s
- `models.py`: shared dataclasses

## Commands (verified)
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/sql-review examples/orders_app/reporting.py                 # exit 0
.venv/bin/sql-review examples/orders_app/reporting.py --fail-on high  # exit 1
.venv/bin/sql-review examples/revision/after.py --baseline examples/revision/before.py  # exit 0
.venv/bin/pytest -q
.venv/bin/ruff check .   # rules configured in pyproject.toml
SQL_REVIEW=.venv/bin/sql-review bash scripts/ci_examples.sh  # exact exit codes, as CI runs them
```

## Rules
- Never import, exec, or run submitted Python. Analyze it with `ast` only.
- Preserve existing CLI arguments, output, and exit codes (0 ok, 1 fail-on, 2 bad input/args, 3 internal error) unless the task explicitly changes them.
- Report unparseable, unsupported, or dynamic SQL as not analyzed, never as clean.
- Claim nothing about table size, indexes, plans, or runtime performance without evidence.
- If example output changes, regenerate `examples/*/REPORT.md`, `docs/assets/demo.svg` (`scripts/render_demo.py`), and the summaries in `docs/rules.md` and `docs/comparing-revisions.md`.
- "Resolved" means a rule stopped firing; never claim correctness or speed.

## Working method
- Read `TASK.md` at the start of every task.
- Read specs in `docs/` only when the task needs them, e.g. `docs/revision-comparison.md`.
- Use targeted reads (`grep`, line ranges) and concise output (`pytest -q`, `--output-format concise`).
- Update `TASK.md` before ending a session.
- End with a short summary of changes, verification actually run, and remaining limitations.
- Do not commit or push unless asked.
