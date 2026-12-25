import textwrap

from sql_review.extract import extract_queries, looks_like_sql


def extract(src: str):
    return extract_queries(textwrap.dedent(src))


def test_multiline_variable_records_location_function_and_variable():
    queries = extract(
        '''
        def load(cursor):
            sql = """
                SELECT id
                FROM demo_orders
            """
            cursor.execute(sql)
        '''
    )
    assert len(queries) == 1
    q = queries[0]
    assert (q.line, q.end_line) == (3, 6)
    assert q.function == "load"
    assert q.variable == "sql"
    assert [s.line for s in q.call_sites] == [7]
    assert "FROM demo_orders" in q.sql


def test_variable_executed_twice_is_reported_once_with_both_call_sites():
    queries = extract(
        """
        Q = "SELECT id FROM demo_accounts WHERE active"

        def a(cur):
            cur.execute(Q)

        def b(cur):
            cur.execute(Q)
        """
    )
    assert len(queries) == 1
    assert queries[0].variable == "Q"
    assert [s.line for s in queries[0].call_sites] == [5, 8]


def test_text_wrapper_inside_execute_is_not_double_counted():
    queries = extract(
        """
        from sqlalchemy import text

        def f(conn):
            conn.execute(text("SELECT id FROM demo_orders"))
        """
    )
    assert len(queries) == 1
    assert queries[0].call_sites[0].call == "conn.execute(text(...))"


def test_fstring_placeholders_are_preserved_verbatim():
    queries = extract(
        """
        def f(session, day, n):
            return session.sql(f"SELECT id FROM t WHERE d = '{day}' AND n > {n + 1:d}").collect()
        """
    )
    q = queries[0]
    assert q.construction == "f-string"
    assert q.sql == "SELECT id FROM t WHERE d = '{day}' AND n > {n + 1:d}"
    assert q.placeholders == ["{day}", "{n + 1:d}"]


def test_format_and_percent_templates_keep_placeholders():
    queries = extract(
        """
        A = "SELECT id FROM t WHERE region = '{region}'".format(region=r)
        B = "SELECT id FROM t WHERE region = '%s' AND pct LIKE '100%%'" % r
        """
    )
    a, b = queries
    assert (a.construction, a.sql) == ("str.format", "SELECT id FROM t WHERE region = '{region}'")
    assert b.construction == "%-format"
    assert b.placeholders == ["%s"]
    assert b.sql.endswith("LIKE '100%'")  # %% is an escape, not a placeholder


def test_literal_concatenation_and_constant_names_are_resolved():
    queries = extract(
        """
        COLUMNS = "id, amount"
        def f(cur):
            cur.execute("SELECT " + COLUMNS + " FROM demo_orders")
        """
    )
    assert len(queries) == 1
    assert queries[0].sql == "SELECT id, amount FROM demo_orders"
    assert queries[0].construction == "concatenation"


def test_dynamic_sources_are_reported_not_guessed():
    queries = extract(
        """
        def from_param(cur, sql):
            cur.execute(sql)

        def built(cur, cols):
            q = "SELECT id FROM t WHERE 1 = 1"
            for c in cols:
                q += f" AND {c} = 1"
            cur.execute(q)

        def concat_unknown(cur, where):
            cur.execute("SELECT id FROM t WHERE " + where)
        """
    )
    assert len(queries) == 3
    assert all(q.is_dynamic for q in queries)
    reasons = " | ".join(q.dynamic_reason for q in queries)
    assert "no assignment visible" in reasons
    assert "+=" in reasons
    assert "`where`" in reasons


def test_non_sql_strings_docstrings_and_dataframe_query_are_ignored():
    queries = extract(
        '''
        """SELECT statements from the orders table are built here."""
        def f(df):
            """Select an option from the list."""
            label = "Select an option"
            msg = "Delete this item?"
            return df.query("amount > 10")
        '''
    )
    assert queries == []


def test_sql_in_non_assignment_positions_is_found():
    queries = extract(
        """
        QUERIES = {"orders": "SELECT id FROM demo_orders"}
        def f():
            return "DELETE FROM demo_staging WHERE loaded"
        """
    )
    assert [q.sql for q in queries] == ["SELECT id FROM demo_orders", "DELETE FROM demo_staging WHERE loaded"]
    assert queries[1].function == "f"


def test_methods_and_nested_functions_get_qualified_names():
    queries = extract(
        """
        class Repo:
            def load(self, cur):
                def inner():
                    cur.execute("SELECT id FROM t")
                return inner
        """
    )
    assert queries[0].function == "Repo.load.inner"


def test_class_constant_used_via_self_is_merged_into_one_query():
    queries = extract(
        """
        class Repo:
            SQL = "SELECT id FROM demo_orders WHERE open"
            def load(self, cur):
                cur.execute(self.SQL)
            def other(self, cur):
                cur.execute(self.missing_sql)
        """
    )
    assert len(queries) == 2
    resolved, missing = queries
    assert (resolved.variable, resolved.line, [s.line for s in resolved.call_sites]) == ("SQL", 3, [5])
    assert missing.is_dynamic


def test_input_file_is_never_executed(tmp_path):
    marker = tmp_path / "executed"
    source = f"open({str(marker)!r}, 'w').write('x')\nQ = 'SELECT id FROM t'\n"
    assert len(extract_queries(source)) == 1
    assert not marker.exists()


def test_looks_like_sql_requires_statement_shape():
    assert looks_like_sql("  -- comment\n  select a from b")
    assert looks_like_sql("(SELECT a FROM b)")
    assert not looks_like_sql("Selected items")
    assert not looks_like_sql("Update available")
