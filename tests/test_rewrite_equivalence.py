"""Compare original and rewritten queries on synthetic data in DuckDB.

What this establishes: for these fixtures, which include NULL join keys,
duplicate rows, rows without a match, and aggregation, the rewritten SQL
returns the same multiset of rows as the original. It does not prove
equivalence for all data or for Snowflake specifically. The general argument is
the inner-join identity described in ``sql_review.rewrite``; these tests guard
against the implementation not matching that argument (for example, moving a
predicate to the wrong join or dropping one).

Both queries are transpiled from Snowflake to DuckDB with sqlglot, so a
transpilation error would affect both sides equally; this test checks the
rewrite logic, not the transpiler.
"""

from collections import Counter

import duckdb
import pytest
import sqlglot

from sql_review.analyze import analyze_query
from sql_review.models import ExtractedQuery, Segment

FIXTURES = """
CREATE TABLE demo_customers (customer_id INTEGER, segment VARCHAR, region_id INTEGER);
INSERT INTO demo_customers VALUES
  (1, 'retail', 10), (2, 'retail', 20), (3, 'wholesale', NULL),
  (NULL, 'retail', 10),           -- NULL key never matches
  (2, 'retail', 20);              -- duplicate customer row

CREATE TABLE demo_orders (order_id INTEGER, customer_id INTEGER, amount DECIMAL(10, 2), status VARCHAR);
INSERT INTO demo_orders VALUES
  (100, 1, 50.00, 'open'), (101, 1, 150.00, 'open'), (102, 2, 75.00, 'cancelled'),
  (103, NULL, 20.00, 'open'),     -- NULL foreign key
  (104, 9, 80.00, 'open'),        -- no matching customer
  (105, 3, NULL, 'open'),         -- NULL amount
  (101, 1, 150.00, 'open');       -- exact duplicate row

CREATE TABLE demo_regions (region_id INTEGER, region_name VARCHAR);
INSERT INTO demo_regions VALUES (10, 'north'), (20, 'south'), (20, 'south-dup'), (30, 'east');
"""

CASES = [
    # two-table join with extra filter
    "SELECT o.order_id, o.amount, c.segment FROM demo_orders o, demo_customers c "
    "WHERE o.customer_id = c.customer_id AND o.amount > 60",
    # three tables; predicates in arbitrary order
    "SELECT o.order_id, r.region_name FROM demo_orders o, demo_customers c, demo_regions r "
    "WHERE c.region_id = r.region_id AND o.status = 'open' AND o.customer_id = c.customer_id",
    # aggregation over the joined rows (duplicates and NULL amounts matter here)
    "SELECT c.segment, COUNT(*) AS n, SUM(o.amount) AS total, COUNT(o.amount) AS n_amount "
    "FROM demo_orders o, demo_customers c WHERE o.customer_id = c.customer_id GROUP BY c.segment",
    # DISTINCT plus a NULL-sensitive filter
    "SELECT DISTINCT c.customer_id FROM demo_orders o, demo_customers c "
    "WHERE o.customer_id = c.customer_id AND (o.amount IS NULL OR o.amount < 100)",
    # an OR predicate moved as a whole into ON (valid for inner joins: σ[p](A × B) = A ⋈[p] B)
    "SELECT o.order_id, c.customer_id FROM demo_orders o, demo_customers c "
    "WHERE (o.customer_id = c.customer_id OR o.amount IS NULL) AND c.segment = 'retail'",
    # comma join inside a CTE
    "WITH joined AS (SELECT o.order_id, c.region_id FROM demo_orders o, demo_customers c "
    "WHERE o.customer_id = c.customer_id) SELECT region_id, COUNT(*) FROM joined GROUP BY region_id",
]


def _to_duckdb(sql: str) -> str:
    return sqlglot.transpile(sql, read="snowflake", write="duckdb")[0]


def _rows(con, sql: str) -> Counter:
    return Counter(con.execute(_to_duckdb(sql)).fetchall())


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect()
    connection.execute(FIXTURES)
    yield connection
    connection.close()


@pytest.mark.parametrize("sql", CASES)
def test_rewrite_matches_original_on_fixtures(con, sql):
    result = analyze_query(ExtractedQuery(1, 1, None, None, "literal", [Segment("text", sql)]), 1)
    assert result.rewrite is not None, "expected a rewrite for this case"
    assert "JOIN" in result.rewrite.sql.upper()
    original, rewritten = _rows(con, sql), _rows(con, result.rewrite.sql)
    assert original, "fixture should produce rows, otherwise the comparison is vacuous"
    assert rewritten == original


def test_comparison_detects_a_non_equivalent_rewrite(con):
    """Sanity check: the harness distinguishes an inner join from a LEFT join on these fixtures."""
    inner = "SELECT o.order_id FROM demo_orders o JOIN demo_customers c ON o.customer_id = c.customer_id"
    left = "SELECT o.order_id FROM demo_orders o LEFT JOIN demo_customers c ON o.customer_id = c.customer_id"
    assert _rows(con, inner) != _rows(con, left)
