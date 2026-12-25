"""Synthetic reporting module for a fictional order-tracking service.

All table names, columns, and values are invented. This file is analyzed by
``sql-review`` as an example; it is never executed by the tool, and the
connection objects below are not defined anywhere.
"""

from sqlalchemy import text

# Module-level query reused by two functions (should be reported once,
# with both execution sites).
ACTIVE_ACCOUNTS_SQL = """
    SELECT *
    FROM demo_accounts
    WHERE status = 'active'
"""

REGION_TOTALS_SQL = """
    WITH order_totals AS (
        SELECT o.region_id, SUM(o.amount) AS total_amount
        FROM demo_orders o
        GROUP BY o.region_id
    )
    SELECT *
    FROM order_totals
"""


def load_active_accounts(cursor):
    cursor.execute(ACTIVE_ACCOUNTS_SQL)
    return cursor.fetchall()


def count_active_accounts(cursor):
    cursor.execute(ACTIVE_ACCOUNTS_SQL)
    return len(cursor.fetchall())


def orders_with_customers(conn):
    # Implicit comma join with the predicate in WHERE: correct, but fragile.
    sql = """
        SELECT o.order_id, o.amount, c.customer_name
        FROM demo_orders o, demo_customers c
        WHERE o.customer_id = c.customer_id
          AND o.amount > 100
    """
    return conn.execute(text(sql)).fetchall()


def orders_by_day(session, run_date):
    # f-string with a visible placeholder; a function wraps the filtered column.
    query = f"""
        SELECT order_id, amount
        FROM demo_orders
        WHERE TO_DATE(created_at) = '{run_date}'
    """
    return session.sql(query).collect()


def accidental_product(cursor):
    # Comma join with no linking predicate: every order paired with every region.
    cursor.execute(
        "SELECT o.order_id, r.region_name FROM demo_orders o, demo_regions r WHERE o.amount > 0"
    )


def bare_join(cursor):
    cursor.execute("SELECT o.order_id, s.shipment_id FROM demo_orders o JOIN demo_shipments s")


def calendar_grid(cursor):
    # Intentional Cartesian product: one row per (day, region).
    cursor.execute(
        """
        SELECT d.day, r.region_id
        FROM demo_calendar d
        CROSS JOIN demo_regions r
        WHERE d.day >= '2024-01-01'
        """
    )


def share_of_total(cursor):
    # Intentional: CROSS JOIN against a one-row aggregate CTE.
    cursor.execute(
        """
        WITH grand AS (SELECT SUM(amount) AS total FROM demo_orders)
        SELECT o.order_id, o.amount / grand.total AS share
        FROM demo_orders o
        CROSS JOIN grand
        WHERE o.amount IS NOT NULL
        """
    )


def latest_payment_per_order(cursor):
    cursor.execute(
        """
        SELECT o.order_id,
               (SELECT MAX(p.paid_at) FROM demo_payments p WHERE p.order_id = o.order_id) AS last_paid
        FROM demo_orders o
        WHERE EXISTS (SELECT * FROM demo_refunds r WHERE r.order_id = o.order_id)
        """
    )


def all_regions(cursor):
    # Small lookup table: reading every row is reasonable here.
    cursor.execute("SELECT region_id, region_name FROM demo_regions")


def customers_by_segment(cursor, segment):
    # DB-API parameter binding (pyformat); the placeholder must survive analysis.
    cursor.execute(
        "SELECT c.customer_id, c.customer_name FROM demo_customers c WHERE c.segment = %(segment)s",
        {"segment": segment},
    )


def purge_staging(cursor):
    cursor.execute("DELETE FROM demo_orders_staging")


def purge_cancelled(cursor):
    # Starts with WITH but is a DELETE: must be classified as mutating.
    cursor.execute(
        """
        WITH cancelled AS (SELECT order_id FROM demo_orders WHERE status = 'cancelled')
        DELETE FROM demo_order_items WHERE order_id IN (SELECT order_id FROM cancelled)
        """
    )


def filtered_orders(cursor, filters):
    # Built at runtime: cannot be analyzed statically.
    sql = "SELECT order_id FROM demo_orders WHERE 1 = 1"
    for column in filters:
        sql += f" AND {column} = %s"
    cursor.execute(sql, list(filters.values()))


def run_report(cursor, report_sql):
    # SQL arrives as a parameter.
    cursor.execute(report_sql)


def call_procedure(cursor):
    # Syntax the parser does not support: reported, not silently passed.
    cursor.execute("CALL demo_refresh_rollups(7)")
