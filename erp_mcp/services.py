from decimal import Decimal

ORDER_STATUSES = ("pending", "shipped", "delivered", "cancelled")
MAX_LIMIT = 100


class ValidationError(Exception):
    """İstek geçerli ama iş kurallarına aykırı."""


def _clamp(value, low, high):
    return max(low, min(int(value), high))

def check_stock(conn, sku):
    return conn.execute(
        "SELECT sku, name, stock, unit_price FROM products WHERE sku = %s",
        (sku,),
    ).fetchone()

def get_customer(conn, customer_id):
    return conn.execute(
        "SELECT id, name, email, city, created_at FROM customers WHERE id = %s",
        (customer_id,),
    ).fetchone()

def get_order(conn, order_id):
    order = conn.execute(
        "SELECT id, customer_id, status, created_at FROM orders WHERE id = %s",
        (order_id,),
    ).fetchone()
    if not order:
        return None
    items = conn.execute(
        "SELECT sku, quantity, unit_price, quantity * unit_price AS line_total "
        "FROM order_items WHERE order_id = %s ORDER BY id",
        (order_id,),
    ).fetchall()
    order["items"] = items
    order["total"] = sum((i["line_total"] for i in items), Decimal(0))
    return order


def search_orders(conn, status=None, customer_id=None, limit=20):
    if status is not None and status not in ORDER_STATUSES:
        raise ValidationError(f"status must be one of {ORDER_STATUSES}.")
    clauses, params = [], []
    if status:
        clauses.append("status = %s")
        params.append(status)
    if customer_id is not None:
        clauses.append("customer_id = %s")
        params.append(customer_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(_clamp(limit, 1, MAX_LIMIT))
    return conn.execute(
        f"SELECT id, customer_id, status, created_at FROM orders {where} "
        "ORDER BY created_at DESC LIMIT %s",
        params,
    ).fetchall()


def top_selling_products(conn, days=30, limit=5):
    return conn.execute(
        """
        SELECT p.sku, p.name,
               SUM(oi.quantity)::int AS units_sold,
               SUM(oi.quantity * oi.unit_price) AS revenue
        FROM order_items oi
        JOIN orders o   ON o.id = oi.order_id
        JOIN products p ON p.sku = oi.sku
        WHERE o.status <> 'cancelled'
          AND o.created_at >= now() - make_interval(days => %s)
        GROUP BY p.sku, p.name
        ORDER BY units_sold DESC
        LIMIT %s
        """,
        (_clamp(days, 1, 365), _clamp(limit, 1, MAX_LIMIT)),
    ).fetchall()


def low_stock_report(conn, threshold=50):
    return conn.execute(
        "SELECT sku, name, stock FROM products WHERE stock < %s ORDER BY stock LIMIT %s",
        (_clamp(threshold, 0, 1_000_000), MAX_LIMIT),
    ).fetchall()