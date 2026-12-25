def purge_staging(cursor):
    cursor.execute("DELETE FROM staging_orders")


def revenue_by_customer(session):
    return session.sql("""
        SELECT c.name, o.amount
        FROM orders o, customers c
        WHERE o.status = 'paid'
    """)


def search_orders(cursor, where_clause):
    cursor.execute("SELECT id FROM orders " + where_clause)
