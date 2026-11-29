from mcp.server.fastmcp import FastMCP

from . import config, db, policy, services
from .guard import guarded

mcp = FastMCP("erp-mcp", host="127.0.0.1", port=8000)

NOT_FOUND = {"error": "not_found", "message": "No matching record."}


@mcp.tool()
@guarded("orders:read")
def get_customer(customer_id: int) -> dict:
    """Get a customer by id. Email is masked unless the role has PII access."""
    with db.connect() as conn:
        customer = services.get_customer(conn, customer_id)
    if not customer:
        return NOT_FOUND
    if not policy.is_allowed(config.actor_role(), "customers:pii"):
        local, _, domain = customer["email"].partition("@")
        customer["email"] = f"{local[:1]}***@{domain}"
    return customer


@mcp.tool()
@guarded("orders:read")
def get_order(order_id: int) -> dict:
    """Get an order with its line items and total."""
    with db.connect() as conn:
        return services.get_order(conn, order_id) or NOT_FOUND


@mcp.tool()
@guarded("orders:read")
def search_orders(status: str | None = None, customer_id: int | None = None, limit: int = 20) -> dict:
    """Search orders. status is one of: pending, shipped, delivered, cancelled."""
    with db.connect() as conn:
        return {"orders": services.search_orders(conn, status, customer_id, limit)}


@mcp.tool()
@guarded("stock:read")
def check_stock(sku: str) -> dict:
    """Current stock level and unit price for a product SKU."""
    with db.connect() as conn:
        return services.check_stock(conn, sku) or NOT_FOUND


@mcp.tool()
@guarded("reports:read")
def top_selling_products(days: int = 30, limit: int = 5) -> dict:
    """Best-selling products by units over the last N days (cancelled orders excluded)."""
    with db.connect() as conn:
        return {"products": services.top_selling_products(conn, days, limit)}


@mcp.tool()
@guarded("reports:read")
def low_stock_report(threshold: int = 50) -> dict:
    """Products whose stock is below the threshold."""
    with db.connect() as conn:
        return {"products": services.low_stock_report(conn, threshold)}

@mcp.tool()
@guarded("actions:request")
def request_order_cancellation(order_id: int, reason: str) -> dict:
    """Request cancellation of a PENDING order. This does NOT cancel it: it creates an
    approval request that a human manager must approve first."""
    with db.connect() as conn:
        approval = services.create_approval(
            conn, "cancel_order", {"order_id": order_id, "reason": reason}, config.actor_id()
        )
    return {
        "status": "pending_approval",
        "approval_id": approval["id"],
        "message": "Request queued. A human manager must approve it.",
    }


@mcp.tool()
@guarded("actions:request")
def request_stock_adjustment(sku: str, delta: int, reason: str) -> dict:
    """Request a stock change (positive or negative integer). Requires human approval."""
    with db.connect() as conn:
        approval = services.create_approval(
            conn, "adjust_stock", {"sku": sku, "delta": delta, "reason": reason}, config.actor_id()
        )
    return {
        "status": "pending_approval",
        "approval_id": approval["id"],
        "message": "Request queued. A human manager must approve it.",
    }


@mcp.tool()
@guarded("actions:request")
def get_approval_status(approval_id: int) -> dict:
    """Check whether a previously requested action was approved or rejected."""
    with db.connect() as conn:
        approval = services.get_approval(conn, approval_id)
    if not approval:
        return NOT_FOUND
    return {k: approval[k] for k in ("id", "action", "status", "decided_by", "decision_note")}

if __name__ == "__main__":
    mcp.run(transport="streamable-http")