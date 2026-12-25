"""Deterministic Markdown and JSON rendering for revision comparison."""

from __future__ import annotations

import json

from .compare import SIMILARITY_MARGIN, ComparisonReport, FindingChange, QueryMatch
from .models import QueryAnalysis
from .report import STATUS_LABELS, _cell, _sql_block

RESOLVED_MEANING = (
    "A resolved finding means the static rule that fired on the baseline query no longer fires on the matched "
    "revised query. It does not establish that the revised SQL is correct, equivalent to the baseline, or faster."
)

LIMITATIONS = [
    "Both files are parsed, never executed. All single-file analysis limitations apply to each side.",
    "Queries are matched by function/variable context and normalized SQL; line numbers are ignored. Normalization "
    "removes whitespace, comments, keyword case, and unquoted-identifier case, and keeps placeholder text and "
    "`/*+ ... */` hint comments.",
    "Edited queries without a unique context match are paired by text similarity of normalized SQL (threshold "
    f"{{threshold}}, required margin {SIMILARITY_MARGIN}, and at least one table in common). A similarity match is a "
    "heuristic, not proof that both versions serve the same purpose; edits that change most of a short query may "
    "fall below the threshold and appear as one removed and one added query.",
    "Ambiguous candidates are never paired. Findings on ambiguous queries, on either side, are undetermined: "
    "neither introduced nor resolved.",
    "Findings are compared by rule ID plus a rule-specific subject (for example the joined alias). Changing that "
    "subject, such as renaming an alias, shows as one resolved and one introduced finding.",
]


def _q(a: QueryAnalysis | None) -> str:
    return f"#{a.index}" if a else "—"


def _loc(a: QueryAnalysis | None) -> str:
    return _cell(a.query.location) if a else "—"


def _change_rows(changes: list[FindingChange], report: ComparisonReport, side: str) -> list[str]:
    rows = []
    for c in changes:
        query = report.revised.analyses[c.after_index - 1] if side == "after" else report.baseline.analyses[c.before_index - 1]
        sev = c.finding.severity.value.upper() if side == "after" else c.severity_before.value.upper()
        rows.append(
            f"| {_q(query)} | {_loc(query)} | `{c.finding.rule_id}` | {sev} | {_cell(c.finding.title)} | {_cell(c.origin)} |"
        )
    return rows


def render_comparison_markdown(report: ComparisonReport) -> str:
    counts = report.match_counts()
    intro, resolved, persisting = report.of("introduced"), report.of("resolved"), report.of("persisting")
    removed_q, undetermined = report.of("removed_with_query"), report.of("undetermined")
    newly, still = report.newly_unanalyzed(), report.still_unanalyzed()
    amb_r, amb_b = report.ambiguous_revised(), report.ambiguous_baseline()
    lines = [
        "# SQL Review Comparison",
        "",
        f"- **Baseline:** `{report.baseline.source}` ({len(report.baseline.analyses)} queries)",
        f"- **Revised:** `{report.revised.source}` ({len(report.revised.analyses)} queries)",
        f"- **Dialect:** {report.revised.dialect}",
        f"- **Similarity threshold:** {report.threshold}",
        f"- **Query matching:** {counts['exact']} exact · {counts['moved']} moved · {counts['modified']} modified · "
        f"{counts['similar']} similar · {counts['added']} added · {counts['removed']} removed · "
        f"{len(amb_r)} ambiguous revised · {len(amb_b)} ambiguous baseline",
        f"- **Findings:** {len(intro)} introduced · {len(resolved)} resolved · {len(persisting)} persisting · "
        f"{len(undetermined)} undetermined · {len(removed_q)} on removed queries",
        f"- **Revised queries not analyzed:** {len(newly)} new or newly unanalyzable · {len(still)} also unanalyzed "
        "in baseline",
        f"- **Comparison uncertainty:** {len(amb_r)} ambiguous revised · {len(newly)} new or newly unanalyzable "
        "revised. With `--fail-on`, these fail the run by default (`--on-uncertain fail`); see the README for the "
        "exact policy.",
        "",
        f"> {RESOLVED_MEANING}",
        "",
    ]
    header = ["| Query | Location | Rule | Severity | Finding | Basis |", "|---|---|---|---|---|---|"]

    lines += ["## Introduced findings", ""]
    if intro:
        lines += header + _change_rows(intro, report, "after") + [""]
        lines += ["Evidence:", ""]
        lines += [f"- Revised #{c.after_index} `{c.finding.rule_id}`: {c.finding.evidence}" for c in intro]
        lines.append("")
    else:
        lines += ["None.", ""]

    lines += ["## Resolved findings", ""]
    if resolved:
        lines += ["Listed against the baseline query; the matched revised query is shown under Query matching.", ""]
        lines += header + _change_rows(resolved, report, "before") + [""]
    else:
        lines += ["None.", ""]

    lines += ["## Persisting findings", ""]
    if persisting:
        lines += ["| Baseline → revised | Rule | Severity | Finding | Note |", "|---|---|---|---|---|"]
        for c in persisting:
            note = (f"severity {c.severity_before.value.upper()} → {c.finding.severity.value.upper()}"
                    if c.severity_changed else "")
            lines.append(
                f"| #{c.before_index} → #{c.after_index} | `{c.finding.rule_id}` | "
                f"{c.finding.severity.value.upper()} | {_cell(c.finding.title)} | {note} |"
            )
        lines.append("")
    else:
        lines += ["None.", ""]

    lines += ["## Undetermined findings", ""]
    if undetermined:
        lines += ["Whether these findings were introduced or resolved cannot be decided: the query is ambiguously "
                  "matched or no longer analyzable.", ""]
        lines += ["| Baseline | Revised | Rule | Severity | Finding | Basis |", "|---|---|---|---|---|---|"]
        for c in undetermined:
            b = f"#{c.before_index}" if c.before_index else "—"
            a = f"#{c.after_index}" if c.after_index else "—"
            lines.append(f"| {b} | {a} | `{c.finding.rule_id}` | {c.finding.severity.value.upper()} | "
                         f"{_cell(c.finding.title)} | {_cell(c.origin)} |")
        lines.append("")
    else:
        lines += ["None.", ""]

    if removed_q:
        lines += ["## Findings on removed queries", "",
                  "These queries have no match in the revised file; their findings are not counted as resolved.", ""]
        lines += header + _change_rows(removed_q, report, "before") + [""]

    lines += ["## Queries not analyzed", ""]
    unanalyzed = [m for m in report.matches if (m.after and not m.after.analyzed) or (m.before and not m.before.analyzed)]
    if unanalyzed:
        lines += [
            "For these queries, findings cannot be compared. Under `--fail-on`, revised queries that are new or newly "
            "unanalyzable are comparison uncertainty; queries already unanalyzed in the baseline never fail the run.",
            "",
            "| Baseline | Revised | Location | Baseline status | Revised status | Effect |",
            "|---|---|---|---|---|---|",
        ]
        for m in unanalyzed:
            effect = _unanalyzed_effect(m, report)
            lines.append(
                f"| {_q(m.before)} | {_q(m.after)} | {_loc(m.after or m.before)} | {_status(m.before)} | "
                f"{_status(m.after)} | {effect} |"
            )
        lines.append("")
    else:
        lines += ["None.", ""]

    lines += ["## Ambiguous matches", ""]
    if report.ambiguities:
        lines += ["| Revised query | Location | Candidate baseline queries | Reason |", "|---|---|---|---|"]
        for amb in report.ambiguities:
            cands = ", ".join(f"#{c}" for c in amb.candidates)
            loc = _loc(report.revised.analyses[amb.revised_index - 1])
            lines.append(f"| #{amb.revised_index} | {loc} | {cands} | {_cell(amb.reason)} |")
        lines += ["", "None of these queries is paired. Their findings, and those of unpaired baseline candidates, "
                  "are undetermined.", ""]
    else:
        lines += ["None.", ""]

    lines += [
        "## Query matching",
        "",
        "| Baseline | Revised | Baseline location | Revised location | Match | Similarity |",
        "|---|---|---|---|---|---|",
    ]
    for m in report.matches:
        kind = m.kind + (" (positional)" if m.positional else "")
        if m.kind == "ambiguous":
            kind += " (candidates " + ", ".join(f"#{c}" for c in m.candidates) + ")"
        sim = f"{m.similarity:.2f}" if m.similarity is not None else ""
        lines.append(f"| {_q(m.before)} | {_q(m.after)} | {_loc(m.before)} | {_loc(m.after)} | {kind} | {sim} |")
    lines.append("")

    changed = [m for m in report.matches if m.kind in ("modified", "similar")]
    if changed:
        lines += ["## Changed SQL", ""]
        for m in changed:
            lines += [f"### Baseline #{m.before.index} → revised #{m.after.index} ({m.kind})", ""]
            for label, a in (("Baseline", m.before), ("Revised", m.after)):
                if a.query.is_dynamic:
                    lines += [f"{label} (not analyzed: {a.query.dynamic_reason}; static text shown is incomplete):", ""]
                else:
                    lines += [f"{label}:", ""]
                lines += [_sql_block(_shown_sql(a)), ""]

    lines += ["## Comparison limitations", ""]
    lines += [f"- {item.format(threshold=report.threshold)}" for item in LIMITATIONS]
    lines.append("")
    return "\n".join(lines)


def _shown_sql(a: QueryAnalysis) -> str:
    return a.query.sql if not a.query.is_dynamic else (a.query.source_fragment or "")


def _status(a: QueryAnalysis | None) -> str:
    return _cell(STATUS_LABELS.get(a.status, a.status)) if a else "—"


def _unanalyzed_effect(m: QueryMatch, report: ComparisonReport) -> str:
    if m.after is None:
        return "removed"
    if m.after.analyzed:
        return "now analyzed; findings counted as introduced"
    if m in report.newly_unanalyzed():
        prefix = "new query" if m.before is None else "coverage lost"
        return f"{prefix}; uncertainty under `--fail-on`"
    return "unchanged; does not fail"


def _ref(a: QueryAnalysis | None) -> dict | None:
    if a is None:
        return None
    q = a.query
    return {"index": a.index, "line": q.line, "function": q.function, "variable": q.variable, "status": a.status}


def render_comparison_json(report: ComparisonReport) -> str:
    def change(c: FindingChange) -> dict:
        return {
            "rule_id": c.finding.rule_id,
            "subject": c.finding.subject,
            "title": c.finding.title,
            "severity": c.finding.severity.value,
            "severity_before": c.severity_before.value if c.severity_before else None,
            "baseline_query": c.before_index,
            "revised_query": c.after_index,
            "basis": c.origin,
            "evidence": c.finding.evidence,
        }

    data = {
        "baseline": report.baseline.source,
        "revised": report.revised.source,
        "dialect": report.revised.dialect,
        "similarity_threshold": report.threshold,
        "match_counts": report.match_counts(),
        "matches": [
            {"kind": m.kind, "positional": m.positional, "similarity": m.similarity,
             "candidates": m.candidates, "baseline": _ref(m.before), "revised": _ref(m.after)}
            for m in report.matches
        ],
        "ambiguities": [
            {"revised_query": a.revised_index, "candidate_baseline_queries": a.candidates, "reason": a.reason}
            for a in report.ambiguities
        ],
        "findings": {
            kind: [change(c) for c in report.of(kind)]
            for kind in ("introduced", "resolved", "persisting", "undetermined", "removed_with_query")
        },
        "newly_unanalyzed_revised_queries": [m.after.index for m in report.newly_unanalyzed()],
        "ambiguous_revised_queries": [m.after.index for m in report.ambiguous_revised()],
        "ambiguous_baseline_queries": [m.before.index for m in report.ambiguous_baseline()],
        "resolved_meaning": RESOLVED_MEANING,
    }
    return json.dumps(data, indent=2)
