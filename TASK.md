# TASK.md

## Implemented (v0.1.0, on GitHub `main`, repo private)
- Single-file CLI (output unchanged byte for byte) and `--baseline` revision comparison.
- Ambiguous matches give undetermined findings, under the `--on-uncertain fail|report` policy (default `fail`).
- Exit codes 0/1/2/3. Unknown `--dialect` and unwritable `-o` now exit 2; internal errors exit 3.
- CI: `.github/workflows/ci.yml` (Python 3.11, 3.14) running `scripts/ci_examples.sh`.

## Verified 2026-11-26 (this project only)
- Local: Python 3.14.8, sqlglot 30.35.0, pytest 9.2.0, duckdb 2.0.1, ruff 0.17.6.
- `pytest -q`: 128 passed. `ruff check .`: passed.
- `scripts/ci_examples.sh`: 9/9 checks with exact exit codes.
- Fresh venv installs (`.[dev]` and plain `.`) work; `pip check` clean.
- Comparison example: 1 ambiguous revised, 2 ambiguous baseline; findings 2 introduced, 1 resolved, 2 persisting, 1 undetermined.

## Verified 2026-12-25
- GitHub Actions: first run passed on Python 3.11 and 3.14 (tests, ruff, example checks).

## README rework (2026-12-25, uncommitted)
- README shortened to a landing page; detail moved to `docs/cli.md`, `docs/rules.md`, `docs/comparing-revisions.md`, `docs/design.md`.
- Added `examples/demo/` and `docs/assets/demo.svg`, generated from a real run by `scripts/render_demo.py`.
- Next, on GitHub: description, topics, social preview, `v0.1.0` release, make public.

## Limitations
- Static analysis; only Snowflake is tested.
- Similarity is length-sensitive: some real edits score 0.74–0.79.
- A renamed alias shows as one resolved plus one introduced finding.

## Historical context (separate)
No internship-era metrics or internal documents are in the working tree. The README mentions the internship only as background.

## Open decisions
- License: MIT (added 2026-12-25).
- No blockers.
