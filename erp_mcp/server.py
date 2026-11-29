from mcp.server.fastmcp import FastMCP

from . import db, services
from .util import jsonable

mcp = FastMCP("erp-mcp", host="127.0.0.1", port=8000)


@mcp.tool()
def check_stock(sku: str) -> dict:
    """Current stock level and unit price for a product SKU."""
    with db.connect() as conn:
        product = services.check_stock(conn, sku)
    if not product:
        return {"error": "not_found", "message": "No product with that SKU."}
    return jsonable(product)

@mcp.tool()
def get_order(order_id: int) -> dict:
    """Get an order with its line items and total."""
    with db.connect() as conn:
        order = services.get_order(conn, order_id)
    if not order:
        return {"error": "not_found", "message": "No order with that id."}
    return jsonable(order)


@mcp.tool()
def search_orders(status: str | None = None, customer_id: int | None = None, limit: int = 20) -> dict:
    """Search orders. status is one of: pending, shipped, delivered, cancelled."""
    try:
        with db.connect() as conn:
            orders = services.search_orders(conn, status, customer_id, limit)
    except services.ValidationError as exc:
        return {"error": "invalid_request", "message": str(exc)}
    return jsonable({"orders": orders})


@mcp.tool()
def top_selling_products(days: int = 30, limit: int = 5) -> dict:
    """Best-selling products by units over the last N days (cancelled orders excluded)."""
    with db.connect() as conn:
        return jsonable({"products": services.top_selling_products(conn, days, limit)})


@mcp.tool()
def low_stock_report(threshold: int = 50) -> dict:
    """Products whose stock is below the threshold."""
    with db.connect() as conn:
        return jsonable({"products": services.low_stock_report(conn, threshold)})

    
if __name__ == "__main__":
    mcp.run(transport="streamable-http")