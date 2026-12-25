"""Synthetic baseline for the revision-comparison example (before).

All names and values are invented. The tool parses this file; it never runs it.
"""

ACTIVE_ACCOUNTS_SQL = "SELECT account_id, status FROM demo_accounts WHERE status = 'active'"


def load_active(cursor):
    cursor.execute(ACTIVE_ACCOUNTS_SQL)


def orders_with_customers(cursor):
    # Cartesian product: fixed in the revision.
    cursor.execute("SELECT o.order_id, c.customer_name FROM demo_orders o, demo_customers c WHERE o.amount > 100")


def region_names(cursor):
    # Gains SELECT * in the revision.
    cursor.execute("SELECT region_id, region_name FROM demo_regions WHERE active")


def daily_totals(cursor):
    # Only reformatted (and commented) in the revision.
    cursor.execute("select order_day, sum(amount) from demo_orders where to_date(created_at) = '2024-01-01' group by order_day")


def open_orders_north(cursor):
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'")


def open_orders_south(cursor):
    # Same SQL as open_orders_north; only this copy is edited in the revision.
    cursor.execute("SELECT o.order_id FROM demo_orders o WHERE o.status = 'open'")


def shipment_report(cursor):
    # Renamed, SQL unchanged.
    cursor.execute("SELECT s.shipment_id, o.order_id FROM demo_shipments s JOIN demo_orders o")


def refund_summary(cursor):
    # Renamed and lightly edited.
    cursor.execute(
        "SELECT r.order_id, r.amount, r.status FROM demo_refunds r WHERE r.amount > 0 AND r.status = 'approved'"
    )


def legacy_export(cursor):
    # Removed in the revision.
    cursor.execute("SELECT * FROM demo_legacy_orders")


def archive_orders(cursor):
    cursor.execute("DELETE FROM demo_archive WHERE archived_at < '2020-01-01'")


def archive_refunds(cursor):
    # Identical SQL to archive_orders; both are replaced by one new function.
    cursor.execute("DELETE FROM demo_archive WHERE archived_at < '2020-01-01'")


def open_orders(cursor):
    sql = "SELECT * FROM demo_orders WHERE status = 'open'"
    cursor.execute(sql)
