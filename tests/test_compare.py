"""Revision comparison: query matching, finding classification, reports, and exit codes."""

import json
import textwrap
from pathlib import Path

import pytest

from sql_review.cli import main
from sql_review.compare import canonical_sql, compare_sources, similarity
from sql_review.compare_report import render_comparison_json, render_comparison_markdown
from sql_review.models import ExtractedQuery, Segment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "revision"


def compare(before: str, after: str, threshold: float = 0.8):
    return compare_sources(textwrap.dedent(before), "before.py", textwrap.dedent(after), "after.py", threshold=threshold)


def canon(sql: str) -> str:
    return canonical_sql(ExtractedQuery(1, 1, None, None, "literal", [Segment("text", sql)]))


def kinds(report) -> list[tuple]:
    return [
        (m.kind, m.before.index if m.before else None, m.after.index if m.after else None) for m in report.matches
    ]


def changes(report, change: str) -> list[str]:
    return sorted(c.finding.rule_id for c in report.of(change))


CARTESIAN = "SELECT o.id, c.name FROM orders o, customers c WHERE o.amount > 1"
FIXED = "SELECT o.id, c.name FROM orders o JOIN customers c ON o.cid = c.id WHERE o.amount > 1"


# ------------------------------------------------------------- fingerprints


def test_formatting_and_comments_do_not_change_fingerprint():
    base = canon("SELECT a, b FROM t WHERE x = 1")
    assert canon("select A,\n   B\nfrom T -- note\nwhere X = 1") == base
    assert canon("/* header */ SELECT a, /* inline */ b FROM t WHERE x = 1") == base


def test_comment_markers_inside_string_literals_are_significant():
    assert canon("SELECT a FROM t WHERE s = 'x -- y'") != canon("SELECT a FROM t WHERE s = 'x'")


def test_optimizer_hints_are_preserved_in_fingerprint():
    assert canon("SELECT /*+ BROADCAST(b) */ a FROM t") != canon("SELECT a FROM t")
    assert canon("SELECT /*+ BROADCAST(b) */ a FROM t") == canon("SELECT /*+   BROADCAST(b) */ a  FROM t")


def test_quoted_identifier_case_is_significant():
    assert canon('SELECT "Amount" FROM t') != canon('SELECT "amount" FROM t')


# ------------------------------------------------------------------ matching


def test_line_shifts_and_reformatting_match_exactly():
    before = """
        def f(cur):
            cur.execute("SELECT * FROM orders WHERE id = 1")
    """
    after = """
        import os


        def f(cur):
            cur.execute(
                '''
                -- reformatted
                select *
                from ORDERS
                where ID = 1
                '''
            )
    """
    r = compare(before, after)
    assert kinds(r) == [("exact", 1, 1)]
    assert changes(r, "persisting") == ["select-star"]
    assert not r.of("introduced") and not r.of("resolved")


def test_edited_query_in_same_context_is_modified_with_resolved_and_introduced():
    before = f'def f(cur):\n    cur.execute("{CARTESIAN}")\n'
    after = f'def f(cur):\n    cur.execute("{FIXED.replace("o.id, c.name", "*")}")\n'
    r = compare(before, after)
    assert kinds(r) == [("modified", 1, 1)]
    assert changes(r, "resolved") == ["implicit-cross-join"]
    assert changes(r, "introduced") == ["select-star"]
    assert r.of("resolved")[0].origin == "query text changed"


def test_repeated_identical_queries_in_different_functions_stay_distinct():
    q = "SELECT * FROM orders WHERE status = 'open'"
    before = f'def a(cur):\n    cur.execute("{q}")\n\ndef b(cur):\n    cur.execute("{q}")\n'
    after = f'def a(cur):\n    cur.execute("{q}")\n\ndef b(cur):\n    cur.execute("{q} AND region = 1")\n'
    r = compare(before, after)
    assert kinds(r) == [("exact", 1, 1), ("modified", 2, 2)]
    assert changes(r, "persisting") == ["select-star", "select-star"]


def test_repeated_identical_queries_in_one_function_pair_by_order():
    src = 'def f(cur):\n    cur.execute("SELECT * FROM t WHERE x")\n    cur.execute("SELECT * FROM t WHERE x")\n'
    r = compare(src, "\n\n" + src)
    assert [(m.kind, m.positional) for m in r.matches] == [("exact", True), ("exact", True)]


def test_renamed_function_with_same_sql_is_moved():
    r = compare(
        'def old(cur):\n    cur.execute("SELECT a.id FROM a JOIN b")\n',
        'def new(cur):\n    cur.execute("SELECT a.id FROM a JOIN b")\n',
    )
    assert kinds(r) == [("moved", 1, 1)]
    assert changes(r, "persisting") == ["join-without-predicate"]


def test_added_and_removed_queries_are_not_reported_as_resolved():
    before = 'def gone(cur):\n    cur.execute("SELECT * FROM legacy")\n'
    after = f'def new(cur):\n    cur.execute("{CARTESIAN}")\n'
    r = compare(before, after)
    assert sorted(kinds(r)) == [("added", None, 1), ("removed", 1, None)]
    assert changes(r, "introduced") == ["implicit-cross-join"]
    assert r.of("introduced")[0].origin == "new query"
    assert changes(r, "removed_with_query") == ["no-where-clause", "select-star"]
    assert r.of("resolved") == []


def test_identical_sql_with_ambiguous_context_is_not_paired():
    q = "DELETE FROM archive"  # unfiltered-mutation (HIGH) on every copy
    before = f'def a(cur):\n    cur.execute("{q}")\n\ndef b(cur):\n    cur.execute("{q}")\n'
    after = f'def c(cur):\n    cur.execute("{q}")\n'
    r = compare(before, after)
    assert [(a.revised_index, a.candidates) for a in r.ambiguities] == [(1, [1, 2])]
    assert sorted(kinds(r), key=str) == [("ambiguous", 1, None), ("ambiguous", 2, None), ("ambiguous", None, 1)]
    # Neither introduced (revised side) nor resolved/removed (baseline side): all undetermined.
    assert not r.of("introduced") and not r.of("resolved") and not r.of("removed_with_query")
    und = sorted(((c.before_index, c.after_index) for c in r.of("undetermined")), key=str)
    assert und == [(1, None), (2, None), (None, 1)]
    assert [m.candidates for m in r.ambiguous_baseline()] == [[1], [1]]


def test_equally_similar_candidates_are_reported_as_ambiguous():
    before = """
        def a(cur):
            cur.execute("SELECT o.id, o.amount FROM orders o WHERE o.region = 'north'")
        def b(cur):
            cur.execute("SELECT o.id, o.amount FROM orders o WHERE o.region = 'south'")
    """
    after = """
        def c(cur):
            cur.execute("SELECT o.id, o.amount FROM orders o WHERE o.region = 'east'")
    """
    r = compare(before, after)
    assert len(r.ambiguities) == 1 and r.ambiguities[0].candidates == [1, 2]
    assert sorted(m.kind for m in r.matches) == ["ambiguous"] * 3


def test_query_whose_candidate_was_confidently_paired_elsewhere_is_added():
    base = "SELECT o.id, o.amount, o.status FROM orders o WHERE o.region = 'north' AND o.amount > 100"
    before = f'def a(cur):\n    cur.execute("{base}")\n'
    after = (
        f'def b(cur):\n    cur.execute("{base} AND o.flag = 1")\n\n'  # clearly the best match for baseline #1
        'def c(cur):\n    cur.execute("SELECT o.id, o.amount FROM orders o WHERE o.region = \'south\'")\n'
    )
    r = compare(before, after, threshold=0.5)
    assert sorted(kinds(r)) == [("added", None, 2), ("similar", 1, 1)]
    assert r.ambiguities == []


# ------------------------------------------------ similarity threshold (0.8)

EDITED_PAIRS = [
    ("SELECT r.order_id, r.amount FROM refunds r WHERE r.amount > 0",
     "SELECT r.order_id, r.amount FROM refunds r WHERE r.amount > 0 AND r.region = 'south'"),
    ("SELECT o.order_id FROM orders o WHERE o.status = 'open'",
     "SELECT o.order_id, o.amount FROM orders o WHERE o.status = 'open'"),
    (CARTESIAN, FIXED),
]
# Edits that score below 0.8 and therefore appear as one removed + one added query
# when the function/variable context also changed (documented limitation).
EDITED_BELOW_THRESHOLD = [
    ("SELECT region_id, region_name FROM regions WHERE active", "SELECT * FROM regions WHERE active"),  # ~0.74
    ("SELECT customer_id, SUM(amount) FROM orders GROUP BY customer_id",
     "SELECT customer_id, SUM(amount) AS total FROM orders WHERE amount IS NOT NULL GROUP BY customer_id"),  # ~0.79
]
UNRELATED_PAIRS = [
    ("SELECT o.order_id FROM orders o WHERE o.status = 'open'", "SELECT c.customer_id FROM customers c WHERE c.active"),
    ("SELECT region_id, region_name FROM regions WHERE active", "DELETE FROM archive WHERE archived_at < '2020-01-01'"),
    ("SELECT s.shipment_id FROM shipments s WHERE s.shipped", "SELECT r.refund_id FROM refunds r WHERE r.approved"),
    ("SELECT a FROM t WHERE x = 1", "SELECT b FROM u WHERE y = 1"),  # text similarity ~0.89: needs the table guard
]


def _renamed(before_sql: str, after_sql: str) -> tuple[str, str]:
    return (f'def old(cur):\n    cur.execute("{before_sql}")\n', f'def new(cur):\n    cur.execute("{after_sql}")\n')


@pytest.mark.parametrize("before_sql, after_sql", EDITED_PAIRS)
def test_edited_queries_in_renamed_functions_match_at_default_threshold(before_sql, after_sql):
    assert similarity(canon(before_sql), canon(after_sql)) >= 0.8
    assert kinds(compare(*_renamed(before_sql, after_sql))) == [("similar", 1, 1)]


@pytest.mark.parametrize("before_sql, after_sql", UNRELATED_PAIRS)
def test_unrelated_queries_are_not_matched(before_sql, after_sql):
    assert sorted(m.kind for m in compare(*_renamed(before_sql, after_sql)).matches) == ["added", "removed"]


@pytest.mark.parametrize("before_sql, after_sql", EDITED_BELOW_THRESHOLD)
def test_known_gap_edits_below_threshold_are_unmatched_unless_threshold_lowered(before_sql, after_sql):
    assert similarity(canon(before_sql), canon(after_sql)) < 0.8
    assert sorted(m.kind for m in compare(*_renamed(before_sql, after_sql)).matches) == ["added", "removed"]
    assert [m.kind for m in compare(*_renamed(before_sql, after_sql), threshold=0.7).matches] == ["similar"]


def test_threshold_is_configurable():
    before_sql, after_sql = EDITED_PAIRS[0]
    assert sorted(m.kind for m in compare(*_renamed(before_sql, after_sql), threshold=0.95).matches) == [
        "added", "removed"
    ]


# --------------------------------------------------------- finding subjects


def test_subject_distinguishes_repeated_findings_in_one_query():
    before = 'def f(cur):\n    cur.execute("SELECT a.id FROM a, b, c WHERE a.x = 1")\n'
    after = 'def f(cur):\n    cur.execute("SELECT a.id FROM a, b, c WHERE a.x = 1 AND a.id = b.aid")\n'
    r = compare(before, after)
    assert [c.finding.subject for c in r.of("resolved")] == ["b"]
    assert [c.finding.subject for c in r.of("persisting") if c.finding.rule_id == "implicit-cross-join"] == ["c"]
    assert changes(r, "introduced") == ["implicit-join-syntax"]


def test_severity_change_is_reported_as_persisting():
    before = 'def f(cur):\n    cur.execute("SELECT a.id FROM a CROSS JOIN b WHERE a.x = 1")\n'
    after = 'def f(cur):\n    cur.execute("SELECT a.id FROM a CROSS JOIN (SELECT MAX(v) AS m FROM b) b WHERE a.x = 1")\n'
    (p,) = compare(before, after).of("persisting")
    assert (p.severity_before.value, p.finding.severity.value) == ("low", "info")


# ------------------------------------------------------------ unanalyzed SQL


def test_coverage_lost_makes_findings_undetermined():
    before = 'def f(cur):\n    sql = "SELECT * FROM t WHERE x"\n    cur.execute(sql)\n'
    after = 'def f(cur, extra):\n    sql = "SELECT * FROM t WHERE x"\n    sql += extra\n    cur.execute(sql)\n'
    r = compare(before, after)
    assert changes(r, "undetermined") == ["select-star"] and not r.of("resolved")
    assert [m.after.index for m in r.newly_unanalyzed()] == [1]


def test_baseline_unanalyzed_then_analyzed_counts_as_introduced():
    r = compare('def f(cur):\n    cur.execute("CALL p(1)")\n', 'def f(cur):\n    cur.execute("SELECT * FROM t WHERE x")\n')
    assert changes(r, "introduced") == ["select-star"]
    assert "baseline query was not analyzed" in r.of("introduced")[0].origin


def test_unanalyzed_in_both_versions_is_not_new():
    src = 'def f(cur):\n    cur.execute("CALL p(1)")\n'
    r = compare(src, "\n" + src)
    assert r.still_unanalyzed() and not r.newly_unanalyzed()


# ---------------------------------------------------------- reports and CLI


def test_reports_are_deterministic_and_json_is_valid():
    before, after = (EXAMPLES / "before.py").read_text(), (EXAMPLES / "after.py").read_text()
    runs = [compare_sources(before, "before.py", after, "after.py") for _ in range(2)]
    assert render_comparison_markdown(runs[0]) == render_comparison_markdown(runs[1])
    assert render_comparison_json(runs[0]) == render_comparison_json(runs[1])
    data = json.loads(render_comparison_json(runs[0]))
    assert {k: len(v) for k, v in data["findings"].items()} == {
        "introduced": 2, "resolved": 1, "persisting": 2, "undetermined": 1, "removed_with_query": 2,
    }
    assert "does not establish" in data["resolved_meaning"]


def test_example_comparison_markdown(capsys):
    assert main([str(EXAMPLES / "after.py"), "--baseline", str(EXAMPLES / "before.py")]) == 0
    out = capsys.readouterr().out
    assert "3 exact · 1 moved · 4 modified · 1 similar · 1 added · 1 removed · 1 ambiguous revised · 2 ambiguous baseline" in out
    assert "2 introduced · 1 resolved · 2 persisting · 1 undetermined · 2 on removed queries" in out


def _write(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(textwrap.dedent(body))
    return str(path)


@pytest.mark.parametrize(
    "before_body, after_body, fail_on, expected",
    [
        # introduced HIGH finding
        ('def f(c):\n    c.execute("SELECT o.id FROM o WHERE o.x")\n',
         'def f(c):\n    c.execute("SELECT o.id FROM o, p WHERE o.x")\n', "high", 1),
        # the same HIGH finding persisting does not fail
        ('def f(c):\n    c.execute("SELECT o.id FROM o, p WHERE o.x")\n',
         '\n\ndef f(c):\n    c.execute("SELECT o.id FROM o, p WHERE o.x")\n', "high", 0),
        # introduced finding below the threshold
        ('def f(c):\n    c.execute("SELECT id FROM t WHERE x")\n',
         'def f(c):\n    c.execute("SELECT * FROM t WHERE x")\n', "high", 0),
        ('def f(c):\n    c.execute("SELECT id FROM t WHERE x")\n',
         'def f(c):\n    c.execute("SELECT * FROM t WHERE x")\n', "medium", 1),
        # newly unanalyzed revised query fails regardless of severity
        ('def f(c):\n    c.execute("SELECT id FROM t WHERE x")\n',
         'def f(c, s):\n    c.execute(s)\n', "high", 1),
        # unanalyzed in both versions does not fail
        ('def f(c):\n    c.execute("CALL p(1)")\n', 'def f(c):\n    c.execute("CALL p(1)")\n', "high", 0),
        # without --fail-on, comparison always exits 0
        ('def f(c):\n    c.execute("SELECT id FROM t WHERE x")\n',
         'def f(c):\n    c.execute("SELECT o.id FROM o, p WHERE o.x")\n', None, 0),
    ],
)
def test_comparison_exit_codes(tmp_path, capsys, before_body, after_body, fail_on, expected):
    args = [_write(tmp_path, "after.py", after_body), "--baseline", _write(tmp_path, "before.py", before_body)]
    if fail_on:
        args += ["--fail-on", fail_on]
    assert main(args) == expected


def test_comparison_input_errors(tmp_path, capsys):
    good = _write(tmp_path, "a.py", "x = 1\n")
    assert main([good, "--baseline", str(tmp_path / "missing.py")]) == 2
    assert main([good, "--baseline", _write(tmp_path, "b.sql", "SELECT 1")]) == 2
    assert main([good, "--baseline", _write(tmp_path, "bad.py", "def (:\n")]) == 2
    for bad_args in ([good, "--similarity-threshold", "0.9"], [good, "--baseline", good, "--similarity-threshold", "1.5"]):
        with pytest.raises(SystemExit) as exc:
            main(bad_args)
        assert exc.value.code == 2


def test_comparison_json_and_output_file(tmp_path, capsys):
    out = tmp_path / "cmp.json"
    args = [str(EXAMPLES / "after.py"), "--baseline", str(EXAMPLES / "before.py"), "--format", "json", "-o", str(out)]
    assert main(args) == 0
    assert json.loads(out.read_text())["match_counts"]["similar"] == 1


def test_single_file_json_does_not_expose_subject(capsys):
    assert main([str(EXAMPLES / "after.py"), "--format", "json"]) == 0
    assert '"subject"' not in capsys.readouterr().out


# ------------------------------------------------- uncertainty exit policy

AMBIGUOUS_HIGH = (
    'def a(c):\n    c.execute("DELETE FROM archive")\n\ndef b(c):\n    c.execute("DELETE FROM archive")\n',
    'def merged(c):\n    c.execute("DELETE FROM archive")\n',
)
AMBIGUOUS_MEDIUM = (
    'def a(c):\n    c.execute("SELECT * FROM t WHERE x")\n\ndef b(c):\n    c.execute("SELECT * FROM t WHERE x")\n',
    'def merged(c):\n    c.execute("SELECT * FROM t WHERE x")\n',
)
NEWLY_DYNAMIC = ('def f(c):\n    c.execute("SELECT id FROM t WHERE x")\n', 'def f(c, s):\n    c.execute(s)\n')
INTRODUCED_HIGH = ('def f(c):\n    c.execute("SELECT o.id FROM o WHERE o.x")\n',
                   'def f(c):\n    c.execute("SELECT o.id FROM o, p WHERE o.x")\n')


@pytest.mark.parametrize(
    "pair, extra, expected",
    [
        (AMBIGUOUS_HIGH, ["--fail-on", "high"], 1),  # default policy: uncertainty fails
        (AMBIGUOUS_HIGH, ["--fail-on", "high", "--on-uncertain", "fail"], 1),
        (AMBIGUOUS_HIGH, ["--fail-on", "high", "--on-uncertain", "report"], 0),
        (AMBIGUOUS_MEDIUM, ["--fail-on", "high"], 0),  # ambiguous finding below the threshold
        (AMBIGUOUS_MEDIUM, ["--fail-on", "medium"], 1),
        (NEWLY_DYNAMIC, ["--fail-on", "high", "--on-uncertain", "report"], 0),
        (INTRODUCED_HIGH, ["--fail-on", "high", "--on-uncertain", "report"], 1),  # introduced always counts
        (AMBIGUOUS_HIGH, [], 0),  # no --fail-on: findings never affect the exit status
    ],
)
def test_uncertainty_policy_exit_codes(tmp_path, capsys, pair, extra, expected):
    before, after = pair
    args = [_write(tmp_path, "after.py", after), "--baseline", _write(tmp_path, "before.py", before)] + extra
    assert main(args) == expected


def test_on_uncertain_requires_baseline_and_fail_on(tmp_path, capsys):
    f = _write(tmp_path, "a.py", "x = 1\n")
    for bad in ([f, "--on-uncertain", "report", "--fail-on", "high"], [f, "--baseline", f, "--on-uncertain", "fail"]):
        with pytest.raises(SystemExit) as exc:
            main(bad)
        assert exc.value.code == 2
