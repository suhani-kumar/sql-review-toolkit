"""Parse extracted SQL with sqlglot and apply the deterministic rules."""

from __future__ import annotations

import logging

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from .extract import extract_queries
from .models import ExtractedQuery, FileReport, QueryAnalysis
from .placeholders import prepare
from .rewrite import suggest_rewrite
from .rules import RULES, RuleContext

DEFAULT_DIALECT = "snowflake"

# sqlglot logs a warning and falls back to exp.Command for syntax it does not
# support. That case is reported explicitly as "unsupported_syntax" instead.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

READ_ONLY = (exp.Query, exp.Show, exp.Describe)
MUTATING = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Copy, exp.Grant,
)


def classify(statement: exp.Expression) -> str:
    """Classify by the parsed root node, so ``WITH ... DELETE`` is mutating and ``WITH ... SELECT`` read-only."""
    if isinstance(statement, MUTATING):
        return "mutating"
    if isinstance(statement, READ_ONLY):
        return "read-only"
    if isinstance(statement, exp.Command):
        return "unknown"
    return "other"


def _combine(classes: list[str]) -> str:
    for c in ("mutating", "unknown", "other", "read-only"):
        if c in classes:
            return c
    return "unknown"


def analyze_query(query: ExtractedQuery, index: int, dialect: str = DEFAULT_DIALECT) -> QueryAnalysis:
    result = QueryAnalysis(index=index, query=query, status="analyzed", notes=list(query.notes))
    if query.is_dynamic:
        result.status = "dynamic"
        result.error = query.dynamic_reason
        return result

    prepared = prepare(query)
    if prepared.tokens:
        result.notes.append(
            "Interpolation placeholders were treated as single values or identifiers during parsing. If a "
            "placeholder injects a larger SQL fragment (a whole clause or condition), the findings may not "
            "reflect the executed query."
        )
    try:
        statements = [s for s in sqlglot.parse(prepared.text, read=dialect) if s is not None]
        tokens = sqlglot.tokenize(prepared.text, read=dialect)
    except SqlglotError as exc:
        result.status = "parse_error"
        result.error = str(exc).splitlines()[0]
        return result
    if not statements:
        result.status = "parse_error"
        result.error = "No SQL statement was parsed."
        return result

    result.statement_types = [type(s).__name__.upper() for s in statements]
    result.classification = _combine([classify(s) for s in statements])
    if any(isinstance(node, exp.Command) for s in statements for node in s.walk()):
        result.status = "unsupported_syntax"
        result.error = (
            f"The {dialect} parser could not fully parse this statement (it fell back to an opaque command), "
            "so no rules were applied."
        )
        return result

    def render(node: exp.Expression) -> str:
        return prepared.restore(node.sql(dialect=dialect))

    for statement in statements:
        ctx = RuleContext(statement, tokens, dialect, render)
        for rule in RULES:
            try:
                result.findings.extend(rule(ctx))
            except Exception as exc:  # a rule failure must be visible, not silently pass
                result.status = "partially_analyzed"
                result.notes.append(f"Rule `{rule.__name__}` could not be applied: {type(exc).__name__}: {exc}")

    if len(statements) == 1:
        result.rewrite = suggest_rewrite(statements[0], dialect, prepared.restore)
    else:
        result.notes.append(f"{len(statements)} statements found in one string; rewrites are not attempted.")
    result.findings.sort(key=lambda f: -f.severity.rank)
    return result


def analyze_source(source: str, filename: str, dialect: str = DEFAULT_DIALECT) -> FileReport:
    queries = extract_queries(source, filename)
    analyses = [analyze_query(q, i, dialect) for i, q in enumerate(queries, start=1)]
    return FileReport(source=filename, dialect=dialect, analyses=analyses)
