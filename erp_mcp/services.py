import json
import os
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

ORDER_STATUSES = ("pending", "shipped", "delivered", "cancelled")
ACTIONS = ("cancel_order", "adjust_stock")
MAX_LIMIT = 100
MAX_STOCK_DELTA = 10_000
APPROVAL_TTL_HOURS = int(os.environ.get("APPROVAL_TTL_HOURS", "24"))


class ValidationError(Exception):
    """İstek geçerli ama iş kurallarına aykırı."""


class Unavailable(Exception):
    """Bağımlı bir servis (ör. embedding) şu an kullanılamıyor."""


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


def list_products(conn, limit=100):
    return conn.execute(
        "SELECT sku, name, stock, unit_price FROM products ORDER BY sku LIMIT %s",
        (_clamp(limit, 1, MAX_LIMIT),),
    ).fetchall()


def list_customers(conn, limit=100):
    return conn.execute(
        "SELECT id, name, email, city, created_at FROM customers ORDER BY id LIMIT %s",
        (_clamp(limit, 1, MAX_LIMIT),),
    ).fetchall()


def list_audit_log(conn, limit=50):
    return conn.execute(
        "SELECT id, actor, tool, args, outcome, ts AS created_at "
        "FROM audit_log ORDER BY id DESC LIMIT %s",
        (_clamp(limit, 1, MAX_LIMIT),),
    ).fetchall()

# --- Yazma tarafı: talep -> insan onayı -> uygulama ---------------------------
def expire_stale(conn):
    """Süresi dolan bekleyen talepleri 'expired' yapar.

    Bu aynı zamanda mükerrer-talep kilidini de açar: unique index sadece 'pending'
    satırları kapsar, süresi dolan talep yüzünden o hedef sonsuza dek kilitli kalmaz.
    """
    conn.execute(
        "UPDATE approvals SET status = 'expired' "
        "WHERE status = 'pending' AND expires_at <= now()"
    )


def create_approval(conn, action, payload, requested_by):
    """Talebi doğrular ve kuyruğa alır. Bu aşamada hiçbir veri değişmez."""
    expire_stale(conn)
    if action not in ACTIONS:
        raise ValidationError(f"Unknown action '{action}'.")
    if len((payload.get("reason") or "").strip()) < 5:
        raise ValidationError("A reason of at least 5 characters is required.")

    if action == "cancel_order":
        order = conn.execute(
            "SELECT id, status FROM orders WHERE id = %s", (payload.get("order_id"),)
        ).fetchone()
        if not order:
            raise ValidationError("Order not found.")
        if order["status"] != "pending":
            raise ValidationError(
                f"Only pending orders can be cancelled (current status: {order['status']})."
            )
    else:  # adjust_stock
        delta = payload.get("delta")
        if type(delta) is not int or delta == 0 or abs(delta) > MAX_STOCK_DELTA:
            raise ValidationError(f"delta must be a non-zero integer, |delta| <= {MAX_STOCK_DELTA}.")
        product = conn.execute(
            "SELECT stock FROM products WHERE sku = %s", (payload.get("sku"),)
        ).fetchone()
        if not product:
            raise ValidationError("Unknown SKU.")
        if product["stock"] + delta < 0:
            raise ValidationError("Adjustment would make stock negative.")

    try:
        with conn.transaction():  # savepoint: çakışma olursa dış transaction bozulmaz
            return conn.execute(
                "INSERT INTO approvals (action, payload, requested_by, expires_at) "
                "VALUES (%s, %s, %s, now() + make_interval(hours => %s)) "
                "RETURNING id, action, payload, status, requested_by, created_at, expires_at",
                (action, Jsonb(payload), requested_by, APPROVAL_TTL_HOURS),
            ).fetchone()
    except psycopg.errors.UniqueViolation as exc:
        raise ValidationError(
            "An identical request is already pending approval for this target."
        ) from exc


def get_approval(conn, approval_id):
    expire_stale(conn)
    return conn.execute("SELECT * FROM approvals WHERE id = %s", (approval_id,)).fetchone()


def list_pending(conn):
    expire_stale(conn)
    return conn.execute(
        "SELECT id, action, payload, requested_by, created_at, expires_at "
        "FROM approvals WHERE status = 'pending' ORDER BY id"
    ).fetchall()


def decide(conn, approval_id, approve, decided_by, note=None):
    """Bekleyen talebi onaylar (ve uygular) ya da reddeder. Atomik ve tek kullanımlık."""
    row = conn.execute(
        "SELECT *, expires_at <= now() AS is_expired FROM approvals WHERE id = %s FOR UPDATE",
        (approval_id,),
    ).fetchone()
    if not row:
        raise ValidationError("Approval not found.")
    if row["status"] != "pending":
        raise ValidationError(f"Approval already {row['status']}.")
    if row["is_expired"]:
        raise ValidationError("This approval request has expired; ask the requester to submit a new one.")
    if row["requested_by"] == decided_by:
        raise ValidationError("Requester cannot decide their own request.")

    if approve:
        _execute(conn, row["action"], row["payload"])
    return conn.execute(
        "UPDATE approvals SET status = %s, decided_by = %s, decision_note = %s, decided_at = now() "
        "WHERE id = %s RETURNING id, action, status, decided_by",
        ("approved" if approve else "rejected", decided_by, note, approval_id),
    ).fetchone()


def _execute(conn, action, payload):
    if action == "cancel_order":
        order_id = payload["order_id"]
        order = conn.execute(
            "SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)
        ).fetchone()
        if not order or order["status"] != "pending":
            raise ValidationError("Order is no longer cancellable.")
        # Bekleyen siparişler stok ayırır; iptal edilince stok geri verilir.
        conn.execute(
            "UPDATE products p SET stock = p.stock + s.qty FROM "
            "(SELECT sku, SUM(quantity) AS qty FROM order_items WHERE order_id = %s GROUP BY sku) s "
            "WHERE p.sku = s.sku",
            (order_id,),
        )
        conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = %s", (order_id,))
    elif action == "adjust_stock":
        try:
            conn.execute(
                "UPDATE products SET stock = stock + %s WHERE sku = %s",
                (payload["delta"], payload["sku"]),
            )
        except psycopg.errors.CheckViolation as exc:
            raise ValidationError("Adjustment would make stock negative.") from exc
    else:
        raise ValidationError(f"Unknown action '{action}'.")

    # --- Audit -------------------------------------------------------------------
def _dumps(obj):
    return json.dumps(obj, default=str)


def audit(conn, actor, tool, args, outcome):
    conn.execute(
        "INSERT INTO audit_log (actor, tool, args, outcome) VALUES (%s, %s, %s, %s)",
        (actor, tool, Jsonb(args, dumps=_dumps), outcome),
    )