"""Synthetic clean revision of before.py, used by CI as the passing comparison.

All names and values are invented. The tool parses this file; it never runs it.
Compared with before.py: one query is reformatted, the Cartesian join is fixed,
one query is removed, and nothing new is introduced. The pre-existing HIGH
finding in shipment_report persists, which does not fail `--fail-on high`
in comparison mode.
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
    cursor.execute("SELECT region_id, region_name FROM demo_regions WHERE active")


def daily_totals(cursor):
    cursor.execute(
        """
        -- reformatted only
        SELECT order_day, SUM(amount)
        FROM demo_orders
        WHERE TO_DATE(created_at) = '2024-01-01'
        GROUP BY order_day
        """
    )


def open_orders_north(cursor):
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'")


def open_orders_south(cursor):
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'")


def shipment_report(cursor):
    cursor.execute("SELECT s.shipment_id, o.order_id FROM demo_shipments s JOIN demo_orders o")


def refund_summary(cursor):
    cursor.execute(
        "SELECT r.order_id, r.amount, r.status FROM demo_refunds r WHERE r.amount > 0 AND r.status = 'approved'"
    )


def archive_orders(cursor):
    cursor.execute("DELETE FROM demo_archive WHERE archived_at < '2020-01-01'")


def archive_refunds(cursor):
    cursor.execute("DELETE FROM demo_archive WHERE archived_at < '2020-01-01'")


def open_orders(cursor):
    sql = "SELECT * FROM demo_orders WHERE status = 'open'"
    cursor.execute(sql)
