"""Synthetic revision for the revision-comparison example (after).

All names and values are invented. The tool parses this file; it never runs it.
These extra docstring lines shift every query below to a new line number,
which must not affect matching.
"""

ACTIVE_ACCOUNTS_SQL = "SELECT account_id, status FROM demo_accounts WHERE status = 'active'"


def load_active(cursor):
    cursor.execute(ACTIVE_ACCOUNTS_SQL)


def orders_with_customers(cursor):
    cursor.execute(
        "SELECT o.order_id, c.customer_name FROM demo_orders o "
        "JOIN demo_customers c ON o.customer_id = c.customer_id WHERE o.amount > 100"
    )


def region_names(cursor):
    cursor.execute("SELECT * FROM demo_regions WHERE active")


def daily_totals(cursor):
    cursor.execute(
        """
        -- daily revenue for the finance dashboard
        SELECT order_day, SUM(amount)
        FROM demo_orders
        WHERE TO_DATE(created_at) = '2024-01-01'  /* fixed date for the demo */
        GROUP BY order_day
        """
    )


def open_orders_north(cursor):
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'")


def open_orders_south(cursor):
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open' AND o.region = 'south'")


def shipments_by_order(cursor):
    cursor.execute("SELECT s.shipment_id, o.order_id FROM demo_shipments s JOIN demo_orders o")


def approved_refunds(cursor):
    cursor.execute(
        "SELECT r.order_id, r.amount, r.status FROM demo_refunds r WHERE r.amount > 0 AND r.status = 'approved' "
        "AND r.region = 'south'"
    )


def archive_all(cursor):
    cursor.execute("DELETE FROM demo_archive WHERE archived_at < '2020-01-01'")


def open_orders(cursor, region=None):
    sql = "SELECT * FROM demo_orders WHERE status = 'open'"
    if region:
        sql += " AND region = %s"
    cursor.execute(sql, [region] if region else [])


def customers_with_segments(cursor):
    # New query with a Cartesian product.
    cursor.execute("SELECT c.customer_id, s.segment_name FROM demo_customers c, demo_segments s WHERE c.active")
