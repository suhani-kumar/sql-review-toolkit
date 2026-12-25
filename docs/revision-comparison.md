# Spec: Revision comparison

Status: implemented in `src/sql_review/compare.py` and `compare_report.py`. [comparing-revisions.md](comparing-revisions.md) describes the actual behavior.

## Implementation differences from this spec
- **Fail option:** with `--baseline`, `--fail-on` applies to introduced findings and newly unanalyzed queries. There is no separate `--fail-on-new` option. The similarity threshold is set with `--similarity-threshold`.
- **Subject:** `subject` is set only on rules that can fire more than once per query: select-star, the join rules, function-on-filter-column, and correlated-subquery. It is not set on `no-where-clause` or `unfiltered-mutation`. It is omitted from single-file JSON, so that output is unchanged.
- **Placeholders:** the fingerprint keeps placeholder text instead of replacing it with one fixed token. A renamed placeholder is a text change; in the same context it is still matched by pass 3 (modified).
- **Comments and hints:** comments are removed with `comments=False`, after verifying that the default `.sql()` keeps them. Snowflake `/*+ ... */` hints are re-appended, because sqlglot tokenizes them as comments.
- **Shared-table guard:** the similarity pass also requires at least one table in common. Without it, short unrelated queries scored up to 0.89.
- **Rendering:** comparison rendering lives in `compare_report.py`, not `report.py`.
- **Baseline not analyzable:** when the baseline query was not analyzable but the revised one is, the revised findings are reported as introduced. They are not "undetermined".
- **Ambiguity (revised in the public-review pass):** ambiguous queries get match kind `ambiguous` and **undetermined** findings, on both sides. This replaces the earlier added/removed treatment. A revised query whose similarity candidates were all confidently paired elsewhere is `added`.
- **Uncertainty policy:** `--on-uncertain {fail,report}`, default `fail`, requires `--baseline` and `--fail-on`. Under `fail`, two kinds of revised query also exit 1: ambiguous ones with a finding at or above the threshold, and new or newly unanalyzable ones.
- **Exit codes:** `3` means an unexpected internal error, so a crash is never reported as `1`. An unknown `--dialect` or an unwritable `-o` path exits `2`.

## Goal
Given a *before* and an *after* version of one Python file, report which SQL findings were **introduced**, **resolved**, or **persisting**. Both files are analyzed statically with the existing pipeline. Neither is executed.

"Resolved" means only that **a deterministic rule that fired on the before version no longer fires on the matched after query**. It does not mean the SQL is now correct, equivalent, or faster, and reports must not say so.

## Reuse
- Use `analyze_source()` once per file and do not change it. Comparison operates only on the two `FileReport`s.
- New module `src/sql_review/compare.py` with the dataclasses `QueryMatch`, `FindingDelta`, and `ComparisonReport`.
- Rendering goes in `report.py` (`render_comparison_markdown` and `render_comparison_json`).

## Required model change: stable finding subject
`Finding.evidence` is prose containing regenerated SQL, and one query can produce the same `rule_id` more than once (e.g. two `correlated-subquery` findings). Add an optional field `Finding.subject: str | None`: a short, formatting-independent key set by each rule.

| rule_id | subject |
|---|---|
| select-star | sorted source names of that SELECT |
| join-without-predicate, explicit-cross-join, implicit-cross-join, implicit-join-syntax, join-predicate-not-linking | lower-cased joined alias/name |
| function-on-filter-column | function name + sorted column names |
| no-where-clause, unfiltered-mutation | target table |
| correlated-subquery | sorted outer column references |

The finding key is `(rule_id, subject)`. Compare findings as **multisets** of keys per matched query. Severity and confidence are not part of the key.

## Query fingerprint
For each analyzed query:
1. Tokenize placeholders with the existing `placeholders.prepare`, replacing every token with a single fixed token so placeholder names don't matter.
2. Parse and regenerate with `sql(dialect, normalize=True)`. This removes differences in whitespace, keyword case, and unquoted-identifier case (verified on sqlglot 30.35.0). Comments are dropped by the regeneration as well; verify this in the fingerprint test.
3. `fingerprint = sha256(canonical_sql)`.

For a dynamic or unparseable query, fingerprint the whitespace-collapsed visible text (or `source_fragment`), prefixed with its status.

Location key: `(function, variable)`. Line numbers are never used for matching. They are shown for information only.

## Matching algorithm (in order; each pass uses only unmatched queries)
1. **Exact:** same fingerprint and same location key. If several queries share both, for example identical literals in one function, pair them in order of appearance and mark the match `positional`.
2. **Moved:** same fingerprint, location differs, and exactly one candidate on each side. Example: a renamed function.
3. **Modified in place:** same location key, different fingerprint, and exactly one candidate on each side. Mark the match `text_changed` and show both SQL texts.
4. **Similar:** `difflib.SequenceMatcher` ratio of canonical SQL ≥ 0.8 (configurable). Accept only if the best match is unique and beats the runner-up by ≥ 0.1. Mark it `text_changed, heuristic`.
5. Anything left over is **added** (after only) or **removed** (before only). If pass 2 or 4 had multiple candidates, record an **ambiguous** note listing them instead of guessing.

Repeated identical queries in different functions stay distinct, because their location keys differ (pass 1). They are never merged by fingerprint alone.

## Classifying findings
For each matched pair where **both sides are `analyzed`**:
- introduced: key count higher in after
- resolved: key count higher in before
- persisting: key count present in both. Severity or confidence changes are listed as "persisting (severity changed)".

Special cases:
| Situation | Result |
|---|---|
| Added query | its findings are *introduced (new query)* |
| Removed query | its findings are *no longer present (query removed)*, not "resolved" |
| Either side not analyzed (dynamic, parse error, unsupported, partial) | *undetermined*: no introduced or resolved claims for that query; status change shown |
| Analyzed → not analyzed | explicitly flagged as **coverage lost** |

## CLI (backward compatible)
`sql-review AFTER.py --baseline BEFORE.py [--fail-on-new SEVERITY]`

- Without `--baseline`, behavior and output are unchanged.
- An option is used rather than a `compare` subcommand, because the existing positional `file` argument would otherwise be ambiguous.
- `--format`, `-o`, and `--dialect` apply to both files. The same dialect is required for both.
- `--fail-on` keeps its meaning (applied to the after file).
- `--fail-on-new {high,medium,low,info}`: exit 1 if any introduced finding (including in new queries) is at or above the threshold, or any query newly becomes undetermined or loses coverage.
- Exit 2 for invalid input in either file.

## Report contents
- Both file paths and the dialect.
- Match summary: counts of exact, moved, modified, heuristic, added, removed, ambiguous, and undetermined.
- One table each for introduced, resolved, and persisting findings: rule_id, severity, location before → after.
- For modified queries, before and after SQL shown separately.
- Limitations, including the "resolved" wording above.

## Tests (`tests/test_compare.py`) and examples
Synthetic pair: `examples/revision/before.py` and `after.py`, with a generated `REPORT.md`. The cases:
- Unchanged queries reformatted and shifted down by inserted lines → exact, no deltas.
- Function renamed → moved.
- Comma join fixed → `implicit-cross-join` resolved, rewritten text matched as modified.
- `SELECT *` added to an existing query → introduced.
- Same SQL in two functions, one changed → only that one modified.
- Query added and query removed.
- Two equally similar candidates → ambiguous, no match.
- Query becomes dynamic (`+=`) → coverage lost, undetermined, `--fail-on-new` exits 1.
- `--baseline` absent → existing CLI tests still pass unchanged.
- Fingerprint is unaffected by whitespace, keyword case, and placeholder names.
