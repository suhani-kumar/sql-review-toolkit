"""Rule behaviour, including patterns that must NOT be reported (false positives)."""

import pytest

from sql_review.analyze import analyze_query
from sql_review.models import CallSite, ExtractedQuery, Segment, Severity


def analyze(sql: str, placeholders: dict[str, str] | None = None, has_params: bool = False):
    """Analyze SQL text. ``placeholders`` maps marker text in ``sql`` to a placeholder segment."""
    segments = [Segment("text", sql)]
    for marker, ph in (placeholders or {}).items():
        new = []
        for seg in segments:
            if seg.kind != "text" or marker not in seg.value:
                new.append(seg)
                continue
            before, after = seg.value.split(marker, 1)
            new += [Segment("text", before), Segment("placeholder", ph), Segment("text", after)]
        segments = new
    q = ExtractedQuery(1, 1, None, None, "literal", segments, call_sites=[CallSite(1, "cur.execute", has_params)])
    return analyze_query(q, 1)


def rules(result) -> dict[str, list]:
    out: dict[str, list] = {}
    for f in result.findings:
        out.setdefault(f.rule_id, []).append(f)
    return out


# ---------------------------------------------------------------- SELECT *


def test_select_star_on_base_table_is_medium():
    (f,) = rules(analyze("SELECT * FROM demo_orders WHERE id = 1"))["select-star"]
    assert f.severity is Severity.MEDIUM


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM demo_orders WHERE id = 1",
        "SELECT o.id FROM demo_orders o WHERE EXISTS (SELECT * FROM demo_refunds r WHERE r.id = o.id)",
    ],
)
def test_select_star_false_positives(sql):
    assert "select-star" not in rules(analyze(sql))


def test_select_star_over_cte_is_info():
    (f,) = rules(analyze("WITH x AS (SELECT id, amt FROM t) SELECT * FROM x"))["select-star"]
    assert f.severity is Severity.INFO


# ------------------------------------------------------------------ joins


def test_explicit_cross_join_is_low_and_one_row_side_is_info():
    assert rules(analyze("SELECT d.day, r.id FROM cal d CROSS JOIN regions r WHERE d.day > 1"))[
        "explicit-cross-join"
    ][0].severity is Severity.LOW
    r = analyze("WITH g AS (SELECT SUM(a) AS s FROM t) SELECT t.a / g.s FROM t CROSS JOIN g WHERE t.a > 0")
    assert rules(r)["explicit-cross-join"][0].severity is Severity.INFO


def test_bare_join_without_predicate_is_high_and_distinguished_from_cross_join():
    r = rules(analyze("SELECT a.id FROM a JOIN b WHERE a.x = 1"))
    assert r["join-without-predicate"][0].severity is Severity.HIGH
    assert "explicit-cross-join" not in r


def test_comma_join_without_link_is_high():
    (f,) = rules(analyze("SELECT a.id FROM a, b WHERE a.x = 1"))["implicit-cross-join"]
    assert (f.severity, f.confidence.value) == (Severity.HIGH, "high")


def test_comma_join_with_unqualified_columns_is_low_confidence():
    (f,) = rules(analyze("SELECT id FROM a, b WHERE a_id = b_id"))["implicit-cross-join"]
    assert (f.severity, f.confidence.value) == (Severity.MEDIUM, "low")


def test_comma_join_with_link_is_low_and_rewritten():
    r = analyze("SELECT a.id FROM a, b WHERE a.id = b.a_id AND a.x > 1")
    assert rules(r)["implicit-join-syntax"][0].severity is Severity.LOW
    assert r.rewrite is not None
    assert "JOIN b" in r.rewrite.sql and "ON a.id = b.a_id" in r.rewrite.sql


def test_range_predicate_counts_as_link():
    r = rules(analyze("SELECT e.id FROM events e, windows w WHERE e.ts BETWEEN w.start_ts AND w.end_ts"))
    assert "implicit-join-syntax" in r and "implicit-cross-join" not in r


@pytest.mark.parametrize("on", ["TRUE", "1 = 1", "b.flag = 1"])
def test_on_clause_that_does_not_link_tables(on):
    (f,) = rules(analyze(f"SELECT a.id FROM a JOIN b ON {on} WHERE a.x = 1"))["join-predicate-not-linking"]
    assert f.severity in (Severity.HIGH, Severity.MEDIUM)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a.id FROM a JOIN b ON a.id = b.a_id WHERE a.x = 1",
        "SELECT a.id FROM a LEFT JOIN b USING (id) WHERE a.x = 1",
        "SELECT a.id FROM a NATURAL JOIN b WHERE a.x = 1",
    ],
)
def test_normal_joins_are_not_reported(sql):
    r = rules(analyze(sql))
    assert not {"join-without-predicate", "implicit-cross-join", "join-predicate-not-linking"} & r.keys()


# --------------------------------------------------- functions on filters


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM t WHERE DATE(created_at) = '2024-01-01'",
        "SELECT id FROM t WHERE '2024-01-01' = TO_DATE(created_at)",
        "SELECT id FROM t WHERE UPPER(name) LIKE 'A%'",
        "SELECT id FROM t WHERE CAST(code AS INT) IN (1, 2)",
    ],
)
def test_function_on_filtered_column(sql):
    assert rules(analyze(sql))["function-on-filter-column"][0].severity is Severity.MEDIUM


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT id FROM t WHERE created_at >= DATEADD(day, -7, CURRENT_DATE())",  # function on the constant side
        "SELECT a.id FROM a JOIN b ON a.k = b.k WHERE LOWER(a.name) = LOWER(b.name)",  # column on both sides
        "SELECT id FROM t WHERE amount > 10 AND status = 'open'",
        "SELECT region, SUM(x) FROM t GROUP BY region HAVING SUM(x) > 10",  # HAVING aggregate, not a WHERE filter
    ],
)
def test_function_on_filtered_column_false_positives(sql):
    assert "function-on-filter-column" not in rules(analyze(sql))


# ------------------------------------------------- context-dependent rules


def test_missing_where_is_info_and_low_confidence():
    (f,) = rules(analyze("SELECT id, name FROM demo_regions"))["no-where-clause"]
    assert (f.severity, f.confidence.value) == (Severity.INFO, "low")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM t",
        "SELECT region, SUM(x) FROM t GROUP BY region",
        "SELECT id FROM t LIMIT 10",
        "WITH x AS (SELECT id FROM t WHERE id > 1) SELECT id FROM x",
    ],
)
def test_missing_where_false_positives(sql):
    assert "no-where-clause" not in rules(analyze(sql))


@pytest.mark.parametrize("sql", ["DELETE FROM staging", "UPDATE t SET x = 1"])
def test_unfiltered_mutation_is_high(sql):
    assert rules(analyze(sql))["unfiltered-mutation"][0].severity is Severity.HIGH


def test_correlated_subqueries_are_context_dependent():
    r = rules(
        analyze(
            "SELECT o.id, (SELECT MAX(p.ts) FROM pay p WHERE p.oid = o.id) AS last "
            "FROM orders o WHERE EXISTS (SELECT 1 FROM refunds r WHERE r.oid = o.id)"
        )
    )["correlated-subquery"]
    assert sorted(f.severity.value for f in r) == ["info", "low"]


def test_uncorrelated_in_subquery_is_not_reported():
    # sqlglot's own scope analysis treats unqualified `y` as external; the rule must not.
    assert "correlated-subquery" not in rules(analyze("SELECT o.id FROM orders o WHERE o.x IN (SELECT y FROM z)"))


# ------------------------------------------------------ classification


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("WITH c AS (SELECT 1 AS id) SELECT id FROM c", "read-only"),
        ("WITH c AS (SELECT id FROM t) DELETE FROM u WHERE id IN (SELECT id FROM c)", "mutating"),
        ("INSERT INTO t WITH c AS (SELECT 1 AS id) SELECT id FROM c", "mutating"),
        ("CREATE TABLE t2 AS WITH c AS (SELECT 1 AS id) SELECT id FROM c", "mutating"),
        ("MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE", "mutating"),
        ("SELECT 1; DELETE FROM t WHERE id = 1", "mutating"),
    ],
)
def test_classification_uses_parsed_statement(sql, expected):
    assert analyze(sql).classification == expected


# --------------------------------------------- unsupported / not analyzed


def test_parse_error_is_reported_not_silently_passed():
    r = analyze("SELEC id FROM t")
    assert r.status == "parse_error" and r.error and not r.analyzed


def test_unsupported_syntax_falls_back_is_reported():
    r = analyze("CALL demo_refresh(1)")
    assert r.status == "unsupported_syntax" and not r.findings


# ------------------------------------------------------------ placeholders


def test_placeholders_survive_parsing_and_rewrite():
    r = analyze(
        "SELECT a.id FROM MARK_T a, b WHERE a.id = b.a_id AND a.day = 'MARK_D'",
        placeholders={"MARK_T": "{schema}.orders", "MARK_D": "{run_date}"},
    )
    assert r.analyzed
    assert "{schema}.orders" in r.rewrite.sql and "'{run_date}'" in r.rewrite.sql
    assert "__ph" not in r.rewrite.sql


def test_pyformat_placeholders_with_bound_params():
    r = analyze("SELECT id FROM t WHERE region = %(region)s AND name LIKE %s", has_params=True)
    assert r.analyzed


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT a.id FROM a, b WHERE a.id = b.id(+)",  # Oracle-style outer join
        "SELECT a.id FROM a, b JOIN c ON b.id = c.id WHERE a.id = b.id",  # mixed comma and explicit joins
        "SELECT a.id FROM a, b WHERE a.id IN (SELECT b.id FROM c)",  # only link is inside a subquery
        "SELECT id FROM a, b WHERE a_id = b_id",  # unqualified
    ],
)
def test_rewrite_refused_when_preconditions_fail(sql):
    assert analyze(sql).rewrite is None
