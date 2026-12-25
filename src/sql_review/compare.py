"""Compare SQL findings between a baseline and a revised version of a Python file.

Both files go through the unchanged single-file pipeline (``analyze_source``).
This module only matches queries between the two reports and classifies
findings as introduced, resolved, or persisting.

"Resolved" means a deterministic rule that fired on the baseline query does
not fire on the matched revised query. It says nothing about correctness,
equivalence, or runtime performance.
"""

from __future__ import annotations

import difflib
from collections import defaultdict
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from .analyze import DEFAULT_DIALECT, analyze_source
from .models import ExtractedQuery, FileReport, Finding, QueryAnalysis, Severity
from .placeholders import prepare

DEFAULT_SIMILARITY = 0.8
SIMILARITY_MARGIN = 0.1  # best candidate must beat the runner-up by this much

MATCH_KINDS = ("exact", "moved", "modified", "similar", "added", "removed", "ambiguous")
UNCERTAINTY_POLICIES = ("fail", "report")


# --------------------------------------------------------------- fingerprints


def _collapse(text: str) -> str:
    return " ".join(text.split())


def canonical_sql(query: ExtractedQuery, dialect: str = DEFAULT_DIALECT) -> str:
    """Formatting-independent text used to match queries across revisions.

    For parseable SQL this is sqlglot's regenerated SQL with ``normalize=True``
    (unquoted identifiers lower-cased) and ``comments=False``. Optimizer-hint
    comments (``/*+ ... */``) are appended back because sqlglot's Snowflake
    dialect tokenizes them as ordinary comments, and they can change a plan.
    Placeholders keep their original text. Dynamic or unparseable SQL falls back
    to whitespace-collapsed text with a status prefix, so it only matches the
    same kind of input.
    """
    if query.is_dynamic:
        return "dynamic: " + _collapse(query.source_fragment or query.sql)
    prepared = prepare(query)
    try:
        statements = [s for s in sqlglot.parse(prepared.text, read=dialect) if s is not None]
        tokens = sqlglot.tokenize(prepared.text, read=dialect)
    except SqlglotError:
        return "unparsed: " + _collapse(query.sql)
    if not statements or any(isinstance(n, exp.Command) for s in statements for n in s.walk()):
        return "unparsed: " + _collapse(query.sql)
    text = "; ".join(s.sql(dialect=dialect, normalize=True, comments=False) for s in statements)
    hints = [_collapse(c) for tok in tokens for c in tok.comments if c.lstrip().startswith("+")]
    if hints:
        text += " /*" + " | ".join(hints) + " */"
    return prepared.restore(text)


def referenced_tables(query: ExtractedQuery, dialect: str = DEFAULT_DIALECT) -> frozenset[str]:
    """Lower-cased base table names, used to stop similarity pairing of unrelated queries.

    Short queries share most of their SQL skeleton, so text similarity alone can
    exceed the threshold for unrelated statements (e.g. ``SELECT a FROM t WHERE x = 1``
    vs ``SELECT b FROM u WHERE y = 1`` scores about 0.89).
    """
    if query.is_dynamic:
        return frozenset()
    try:
        statements = [s for s in sqlglot.parse(prepare(query).text, read=dialect) if s is not None]
    except SqlglotError:
        return frozenset()
    ctes = {c.alias_or_name.lower() for s in statements for c in s.find_all(exp.CTE)}
    return frozenset(
        t.name.lower() for s in statements for t in s.find_all(exp.Table) if t.name and t.name.lower() not in ctes
    )


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


# --------------------------------------------------------------- data model


@dataclass
class QueryMatch:
    kind: str  # one of MATCH_KINDS
    before: QueryAnalysis | None
    after: QueryAnalysis | None
    similarity: float | None = None
    positional: bool = False  # several identical queries in one location, paired by order
    # For kind == "ambiguous": plausible counterparts on the other side that could not be paired confidently.
    candidates: list[int] = field(default_factory=list)


@dataclass
class Ambiguity:
    revised_index: int
    candidates: list[int]  # baseline query indices
    reason: str


@dataclass
class FindingChange:
    change: str  # introduced | resolved | persisting | removed_with_query | undetermined
    finding: Finding  # revised finding when one exists, otherwise the baseline finding
    before_index: int | None
    after_index: int | None
    origin: str  # why it is classified this way (e.g. "new query", "query text changed")
    severity_before: Severity | None = None

    @property
    def severity_changed(self) -> bool:
        return self.severity_before is not None and self.severity_before != self.finding.severity


@dataclass
class ComparisonReport:
    baseline: FileReport
    revised: FileReport
    threshold: float
    matches: list[QueryMatch]
    ambiguities: list[Ambiguity]
    changes: list[FindingChange] = field(default_factory=list)

    def of(self, change: str) -> list[FindingChange]:
        return [c for c in self.changes if c.change == change]

    def match_counts(self) -> dict[str, int]:
        counts = {k: 0 for k in MATCH_KINDS}
        for m in self.matches:
            counts[m.kind] += 1
        return counts

    def newly_unanalyzed(self) -> list[QueryMatch]:
        """Revised queries that are not analyzed and were not already unanalyzed in the baseline."""
        return [
            m for m in self.matches
            if m.after is not None and not m.after.analyzed and (m.before is None or m.before.analyzed)
        ]

    def still_unanalyzed(self) -> list[QueryMatch]:
        return [m for m in self.matches if m.after and m.before and not m.after.analyzed and not m.before.analyzed]

    def ambiguous_revised(self) -> list[QueryMatch]:
        return [m for m in self.matches if m.kind == "ambiguous" and m.after is not None]

    def ambiguous_baseline(self) -> list[QueryMatch]:
        return [m for m in self.matches if m.kind == "ambiguous" and m.before is not None]

    def uncertain_revised(self, threshold: Severity) -> list[QueryMatch]:
        """Revised queries for which the comparison cannot rule out a newly introduced finding at ``threshold``.

        These are newly unanalyzed queries (new, coverage lost, or ambiguous and not analyzable) and ambiguous
        analyzed queries carrying a finding at or above the threshold.
        """
        uncertain = list(self.newly_unanalyzed())
        for m in self.ambiguous_revised():
            if m.after.analyzed and any(f.severity.rank >= threshold.rank for f in m.after.findings):
                uncertain.append(m)
        return uncertain

    def should_fail(self, threshold: Severity, on_uncertain: str = "fail") -> bool:
        introduced = any(c.finding.severity.rank >= threshold.rank for c in self.of("introduced"))
        if on_uncertain == "report":
            return introduced
        return introduced or bool(self.uncertain_revised(threshold))


# ------------------------------------------------------------------ matching


class _Matcher:
    def __init__(self, before: FileReport, after: FileReport, threshold: float):
        self.before = {a.index: a for a in before.analyses}
        self.after = {a.index: a for a in after.analyses}
        self.canon_b = {i: canonical_sql(a.query, before.dialect) for i, a in self.before.items()}
        self.canon_a = {i: canonical_sql(a.query, after.dialect) for i, a in self.after.items()}
        self.tables_b = {i: referenced_tables(a.query, before.dialect) for i, a in self.before.items()}
        self.tables_a = {i: referenced_tables(a.query, after.dialect) for i, a in self.after.items()}
        self.free_b = list(self.before)
        self.free_a = list(self.after)
        self.threshold = threshold
        self.matches: list[QueryMatch] = []
        self.ambiguities: list[Ambiguity] = []

    @staticmethod
    def _loc(a: QueryAnalysis) -> tuple[str | None, str | None]:
        return (a.query.function, a.query.variable)

    def _pair(self, kind: str, b: int, a: int, positional: bool = False) -> None:
        score = None if kind in ("exact", "moved") else round(similarity(self.canon_b[b], self.canon_a[a]), 3)
        self.matches.append(QueryMatch(kind, self.before[b], self.after[a], score, positional))
        self.free_b.remove(b)
        self.free_a.remove(a)

    def _group(self, key) -> tuple[dict, dict]:
        gb, ga = defaultdict(list), defaultdict(list)
        for i in self.free_b:
            gb[key("b", i)].append(i)
        for i in self.free_a:
            ga[key("a", i)].append(i)
        return gb, ga

    def run(self) -> tuple[list[QueryMatch], list[Ambiguity]]:
        canon = {"b": self.canon_b, "a": self.canon_a}
        side = {"b": self.before, "a": self.after}

        # 1. exact: same normalized SQL in the same function/variable context
        gb, ga = self._group(lambda s, i: (canon[s][i], self._loc(side[s][i])))
        for key, afters in ga.items():
            befores = gb.get(key, [])
            positional = len(befores) > 1 or len(afters) > 1
            for b, a in zip(befores, afters):
                self._pair("exact", b, a, positional)

        # 2. moved: same normalized SQL, different context, unique on both sides
        excluded_b: set[int] = set()
        excluded_a: set[int] = set()
        gb, ga = self._group(lambda s, i: canon[s][i])
        for key, afters in ga.items():
            befores = gb.get(key, [])
            if len(befores) == 1 and len(afters) == 1:
                self._pair("moved", befores[0], afters[0])
            elif befores:
                for a in afters:
                    self.ambiguities.append(Ambiguity(
                        a, list(befores),
                        f"identical SQL appears in {len(befores)} unmatched baseline and {len(afters)} unmatched "
                        "revised queries with different function/variable context",
                    ))
                excluded_a.update(afters)
                excluded_b.update(befores)

        # 3. modified: same function/variable context, unique on both sides, text differs
        gb, ga = self._group(lambda s, i: self._loc(side[s][i]))
        for key, afters in ga.items():
            befores = [b for b in gb.get(key, []) if b not in excluded_b]
            afters = [a for a in afters if a not in excluded_a]
            if len(befores) == 1 and len(afters) == 1:
                self._pair("modified", befores[0], afters[0])

        # 4. similar: remaining candidates sharing a table; mutual best match above threshold with a clear margin
        self._similarity_pass(excluded_b, excluded_a)

        # 5. leftovers: ambiguous when a plausible counterpart remains unpaired, otherwise added/removed
        revised_candidates = {amb.revised_index: amb.candidates for amb in self.ambiguities}
        baseline_candidates: dict[int, list[int]] = defaultdict(list)
        for amb in self.ambiguities:
            for b in amb.candidates:
                baseline_candidates[b].append(amb.revised_index)
        for b in list(self.free_b):
            if b in baseline_candidates:
                self.matches.append(QueryMatch("ambiguous", self.before[b], None, candidates=baseline_candidates[b]))
            else:
                self.matches.append(QueryMatch("removed", self.before[b], None))
        for a in list(self.free_a):
            if a in revised_candidates:
                self.matches.append(QueryMatch("ambiguous", None, self.after[a], candidates=revised_candidates[a]))
            else:
                self.matches.append(QueryMatch("added", None, self.after[a]))
        self.matches.sort(key=lambda m: (
            m.after.index if m.after else float("inf"), m.before.index if m.before else float("inf")
        ))
        return self.matches, self.ambiguities

    def _similarity_pass(self, excluded_b: set[int], excluded_a: set[int]) -> None:
        bs = [b for b in self.free_b if b not in excluded_b]
        as_ = [a for a in self.free_a if a not in excluded_a]
        # Pairs that share no table are not candidates (score 0), whatever their text similarity.
        scores = {
            (b, a): similarity(self.canon_b[b], self.canon_a[a]) if self.tables_b[b] & self.tables_a[a] else 0.0
            for b in bs for a in as_
        }

        def ranked(items, score_of):
            return sorted(items, key=lambda x: (-score_of(x), x))

        # Phase 1: accept only mutual best matches that beat every runner-up by the margin.
        accepted: list[tuple[int, int]] = []
        for a in as_:
            order = ranked(bs, lambda b: scores[(b, a)])
            if not order or scores[(order[0], a)] < self.threshold:
                continue
            best = order[0]
            best_score = scores[(best, a)]
            close_b = [b for b in order if best_score - scores[(b, a)] < SIMILARITY_MARGIN]
            rivals_a = [x for x in as_ if best_score - scores[(best, x)] < SIMILARITY_MARGIN]
            if len(close_b) == 1 and rivals_a == [a]:
                accepted.append((best, a))
        for b, a in accepted:
            self._pair("similar", b, a)

        # Phase 2: a revised query that still has an unpaired candidate above the threshold is ambiguous.
        # One whose candidates were all confidently paired elsewhere is genuinely unmatched (added).
        for a in as_:
            if a not in self.free_a:
                continue
            plausible = [b for b in ranked(bs, lambda b: scores[(b, a)])
                         if b in self.free_b and scores[(b, a)] >= self.threshold]
            if plausible:
                listed = ", ".join(f"#{b} ({scores[(b, a)]:.2f})" for b in plausible)
                self.ambiguities.append(Ambiguity(
                    a, sorted(plausible),
                    f"similar baseline candidates {listed} could not be paired confidently; a pairing needs a "
                    f"mutual best match ahead of every runner-up by {SIMILARITY_MARGIN}",
                ))


# ------------------------------------------------------------ finding diffing


def _diff_findings(m: QueryMatch, origin: str) -> list[FindingChange]:
    b_idx, a_idx = m.before.index, m.after.index
    by_key_b: dict[tuple, list[Finding]] = defaultdict(list)
    by_key_a: dict[tuple, list[Finding]] = defaultdict(list)
    for f in m.before.findings:
        by_key_b[f.key].append(f)
    for f in m.after.findings:
        by_key_a[f.key].append(f)
    changes = []
    for key in sorted(set(by_key_b) | set(by_key_a), key=lambda k: (k[0], k[1] or "")):
        fb, fa = by_key_b.get(key, []), by_key_a.get(key, [])
        for x, y in zip(fb, fa):
            changes.append(FindingChange("persisting", y, b_idx, a_idx, origin, severity_before=x.severity))
        for y in fa[len(fb):]:
            changes.append(FindingChange("introduced", y, b_idx, a_idx, origin))
        for x in fb[len(fa):]:
            changes.append(FindingChange("resolved", x, b_idx, a_idx, origin, severity_before=x.severity))
    return changes


def classify_findings(matches: list[QueryMatch]) -> list[FindingChange]:
    changes: list[FindingChange] = []
    for m in matches:
        if m.kind == "added":
            changes += [FindingChange("introduced", f, None, m.after.index, "new query") for f in m.after.findings]
        elif m.kind == "ambiguous" and m.after is not None:
            others = ", ".join(f"#{c}" for c in m.candidates)
            changes += [
                FindingChange("undetermined", f, None, m.after.index, f"ambiguous match (baseline candidates {others})")
                for f in m.after.findings
            ]
        elif m.kind == "ambiguous":
            others = ", ".join(f"#{c}" for c in m.candidates)
            changes += [
                FindingChange("undetermined", f, m.before.index, None,
                              f"ambiguous match (may correspond to revised {others})", f.severity)
                for f in m.before.findings
            ]
        elif m.kind == "removed":
            changes += [
                FindingChange("removed_with_query", f, m.before.index, None, "query removed", f.severity)
                for f in m.before.findings
            ]
        elif m.before.analyzed and m.after.analyzed:
            origin = "unchanged query" if m.kind in ("exact", "moved") else "query text changed"
            changes += _diff_findings(m, origin)
        elif m.before.analyzed:  # coverage lost: nothing can be said about the revised query
            changes += [
                FindingChange("undetermined", f, m.before.index, m.after.index,
                              f"revised query not analyzed ({m.after.status})", f.severity)
                for f in m.before.findings
            ]
        elif m.after.analyzed:  # baseline was not analyzable, so these are not known to pre-exist
            changes += [
                FindingChange("introduced", f, m.before.index, m.after.index,
                              f"baseline query was not analyzed ({m.before.status})")
                for f in m.after.findings
            ]
    return changes


def compare_reports(before: FileReport, after: FileReport, threshold: float = DEFAULT_SIMILARITY) -> ComparisonReport:
    matches, ambiguities = _Matcher(before, after, threshold).run()
    return ComparisonReport(before, after, threshold, matches, ambiguities, classify_findings(matches))


def compare_sources(
    before_source: str, before_name: str, after_source: str, after_name: str,
    dialect: str = DEFAULT_DIALECT, threshold: float = DEFAULT_SIMILARITY,
) -> ComparisonReport:
    return compare_reports(
        analyze_source(before_source, before_name, dialect),
        analyze_source(after_source, after_name, dialect),
        threshold,
    )
