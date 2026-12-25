"""Plain data structures shared by the extractor, analyzer, and reporter."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"high": 3, "medium": 2, "low": 1, "info": 0}[self.value]


class Confidence(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass
class Segment:
    """A piece of reconstructed SQL text.

    ``kind`` is ``"text"`` for literal SQL and ``"placeholder"`` for a visible
    Python interpolation such as ``{start_date}`` or ``%(name)s``.
    """

    kind: str
    value: str


@dataclass
class CallSite:
    line: int
    call: str  # e.g. "cursor.execute"
    has_params: bool = False  # a bind-parameter argument was passed


@dataclass
class ExtractedQuery:
    line: int
    end_line: int
    function: str | None
    variable: str | None
    construction: str  # literal | f-string | str.format | %-format | concatenation | dynamic
    segments: list[Segment] = field(default_factory=list)
    call_sites: list[CallSite] = field(default_factory=list)
    dynamic_reason: str | None = None  # set when the SQL cannot be reconstructed statically
    source_fragment: str | None = None  # Python source shown for dynamic queries
    notes: list[str] = field(default_factory=list)

    @property
    def is_dynamic(self) -> bool:
        return self.dynamic_reason is not None

    @property
    def sql(self) -> str:
        """SQL as it appears in the source, with interpolation placeholders visible."""
        return "".join(s.value for s in self.segments)

    @property
    def placeholders(self) -> list[str]:
        return [s.value for s in self.segments if s.kind == "placeholder"]

    @property
    def location(self) -> str:
        parts = [p for p in (self.function, self.variable) if p]
        label = " / ".join(parts) if parts else "<module>"
        return f"{label} (line {self.line})"


@dataclass
class Finding:
    rule_id: str
    title: str
    severity: Severity
    confidence: Confidence
    evidence: str
    explanation: str
    recommendation: str
    context: str | None = None  # what would be needed to decide, or why it may be intentional
    # Formatting-independent key distinguishing repeated findings of one rule within a query
    # (e.g. the joined alias). Used by revision comparison; not rendered in single-file reports.
    subject: str | None = None

    @property
    def key(self) -> tuple[str, str | None]:
        return (self.rule_id, self.subject)


@dataclass
class Rewrite:
    sql: str
    description: str
    basis: str
    limitations: list[str]


@dataclass
class QueryAnalysis:
    index: int
    query: ExtractedQuery
    status: str  # analyzed | dynamic | parse_error | unsupported_syntax
    statement_types: list[str] = field(default_factory=list)
    classification: str = "unknown"  # read-only | mutating | other | unknown
    findings: list[Finding] = field(default_factory=list)
    rewrite: Rewrite | None = None
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def analyzed(self) -> bool:
        return self.status == "analyzed"

    @property
    def highest_severity(self) -> Severity | None:
        if not self.findings:
            return None
        return max((f.severity for f in self.findings), key=lambda s: s.rank)


@dataclass
class FileReport:
    source: str
    dialect: str
    analyses: list[QueryAnalysis]

    def severity_counts(self) -> dict[str, int]:
        counts = {s.value: 0 for s in Severity}
        for a in self.analyses:
            for f in a.findings:
                counts[f.severity.value] += 1
        return counts

    @property
    def unanalyzed(self) -> list[QueryAnalysis]:
        return [a for a in self.analyses if not a.analyzed]
