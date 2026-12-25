"""Render a FileReport as Markdown or JSON."""

from __future__ import annotations

import json
from dataclasses import asdict
from enum import Enum

from .models import FileReport, QueryAnalysis

STATUS_LABELS = {
    "analyzed": "analyzed",
    "dynamic": "NOT ANALYZED — dynamic SQL",
    "parse_error": "NOT ANALYZED — parse error",
    "unsupported_syntax": "NOT ANALYZED — unsupported syntax",
    "partially_analyzed": "PARTIAL — a rule failed",
}

LIMITATIONS = [
    "Static analysis only: the Python file is parsed, never executed or imported. SQL assembled at runtime "
    "(function parameters, `+=` in loops, imported constants, attribute lookups) is listed as not analyzed.",
    "Findings describe patterns in the SQL text. Table sizes, indexes, clustering, statistics, and execution "
    "plans are not available, so no finding is a measured performance result.",
    "Interpolation placeholders are assumed to stand for single values or identifiers.",
    "Rules were developed and tested against the {dialect} dialect via sqlglot; other dialects are parsed but untested.",
    "Suggested SQL is never applied to the source file.",
]


def display_sql(sql: str) -> str:
    """Remove surrounding blank lines and common indentation; SQL text is otherwise unchanged.

    Triple-quoted SQL often starts right after the quotes, so the first line has
    no indentation while the rest do; the first line is excluded from the
    common-indent calculation in that case.
    """
    lines = sql.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return ""
    first = 1 if not lines[0][:1].isspace() else 0
    indents = [len(ln) - len(ln.lstrip()) for ln in lines[first:] if ln.strip()]
    cut = min(indents, default=0)
    return "\n".join(ln if i < first else ln[cut:] for i, ln in enumerate(lines)).rstrip()


def _sql_block(sql: str) -> str:
    fence = "````" if "```" in sql else "```"
    return f"{fence}sql\n{display_sql(sql)}\n{fence}"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _issues_cell(a: QueryAnalysis) -> str:
    if not a.analyzed and not a.findings:
        return _cell(STATUS_LABELS.get(a.status, a.status))
    if not a.findings:
        return "No findings"
    titles = list(dict.fromkeys(f.title for f in a.findings))
    return _cell("; ".join(titles))


def render_markdown(report: FileReport) -> str:
    counts = report.severity_counts()
    analyses = report.analyses
    lines = [
        "# SQL Review Report",
        "",
        f"- **Source:** `{report.source}`",
        f"- **Dialect:** {report.dialect}",
        f"- **Queries found:** {len(analyses)} "
        f"({len(analyses) - len(report.unanalyzed)} analyzed, {len(report.unanalyzed)} not fully analyzed)",
        f"- **Findings:** {counts['high']} high · {counts['medium']} medium · {counts['low']} low · {counts['info']} info",
        "",
    ]
    if not analyses:
        lines += [
            "No SQL was found. The file may use an ORM, a query builder, or SQL stored in external files.",
            "",
        ]
        lines += _limitations(report)
        return "\n".join(lines)

    lines += [
        "## Summary",
        "",
        "| # | Location | Statement | Status | Highest severity | Issues |",
        "|---|----------|-----------|--------|------------------|--------|",
    ]
    for a in analyses:
        sev = a.highest_severity.value.upper() if a.highest_severity else "—"
        stmt = f"{', '.join(a.statement_types)} ({a.classification})" if a.statement_types else "—"
        lines.append(
            f"| {a.index} | {_cell(a.query.location)} | {_cell(stmt)} | "
            f"{_cell(STATUS_LABELS.get(a.status, a.status))} | {sev} | {_issues_cell(a)} |"
        )
    lines.append("")

    for a in analyses:
        lines += _query_section(a)

    lines += [
        "## Severity and confidence",
        "",
        "- **HIGH** — likely correctness or row-multiplication risk (Cartesian products, unfiltered UPDATE/DELETE).",
        "- **MEDIUM** — pattern that commonly increases work as data grows.",
        "- **LOW** — clarity or maintainability concern that can lead to future defects.",
        "- **INFO** — context-dependent observation; frequently intentional.",
        "- **Confidence** reflects how certain the tool is that the pattern is present as described, "
        "not how certain it is that the pattern is a problem.",
        "",
    ]
    lines += _limitations(report)
    return "\n".join(lines)


def _query_section(a: QueryAnalysis) -> list[str]:
    q = a.query
    lines = [f"## Query {a.index} — {q.location}", ""]
    lines.append(f"- **Construction:** {q.construction}")
    if q.placeholders:
        lines.append(f"- **Placeholders:** {', '.join(f'`{p}`' for p in dict.fromkeys(q.placeholders))}")
    if q.call_sites:
        sites = ", ".join(f"line {s.line} (`{s.call}`)" for s in q.call_sites)
        lines.append(f"- **Executed at:** {sites}")
    if a.statement_types:
        lines.append(f"- **Statement:** {', '.join(a.statement_types)} — {a.classification}")
    lines.append(f"- **Status:** {STATUS_LABELS.get(a.status, a.status)}")
    lines.append("")

    if q.is_dynamic:
        lines += ["### Source expression (not analyzed)", "", "```python", (q.source_fragment or "").strip(), "```", ""]
        lines += [f"**Why it was not analyzed:** {q.dynamic_reason}.", ""]
        lines += [
            "**Recommendation:** Review the runtime SQL manually, or log the final query text in a test run "
            "and analyze it separately.",
            "",
        ]
        return lines

    lines += ["### Original SQL", "", _sql_block(q.sql), ""]
    if a.status in ("parse_error", "unsupported_syntax"):
        lines += [f"**Not analyzed:** {a.error}", ""]
        lines += ["No rules were applied, so the absence of findings says nothing about this query.", ""]

    if a.findings:
        lines += ["### Findings", ""]
        for i, f in enumerate(a.findings, start=1):
            lines += [
                f"#### {i}. [{f.severity.value.upper()}] {f.title} (confidence: {f.confidence.value})",
                "",
                f"- **Evidence:** {f.evidence}",
                f"- **Why it can matter:** {f.explanation}",
            ]
            if f.context:
                lines.append(f"- **Context / may be intentional:** {f.context}")
            lines += [f"- **Recommendation:** {f.recommendation}", ""]
    elif a.analyzed:
        lines += ["### Findings", "", "No findings from the implemented rules.", ""]

    if a.rewrite:
        r = a.rewrite
        lines += [
            "### Suggested SQL (not applied)",
            "",
            r.description,
            "",
            _sql_block(r.sql),
            "",
            f"**Equivalence basis:** {r.basis}",
            "",
            "**Limitations:**",
            "",
        ]
        lines += [f"- {item}" for item in r.limitations]
        lines.append("")
    elif a.findings:
        lines += [
            "### Suggested SQL",
            "",
            "No safe rewrite could be established from the available context; the original SQL above is "
            "preserved. Apply the recommendations manually.",
            "",
        ]
    if a.notes:
        lines += ["### Notes", ""] + [f"- {n}" for n in a.notes] + [""]
    return lines


def _limitations(report: FileReport) -> list[str]:
    return ["## Analysis limitations", ""] + [f"- {item.format(dialect=report.dialect)}" for item in LIMITATIONS] + [""]


def _json_default(value):
    if isinstance(value, Enum):
        return value.value
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def render_json(report: FileReport) -> str:
    data = asdict(report)
    for a_dict, a in zip(data["analyses"], report.analyses):
        for f_dict in a_dict["findings"]:
            f_dict.pop("subject", None)  # keep single-file JSON output unchanged
        a_dict["query"]["sql"] = a.query.sql
        a_dict["highest_severity"] = a.highest_severity.value if a.highest_severity else None
    return json.dumps(data, indent=2, default=_json_default)
