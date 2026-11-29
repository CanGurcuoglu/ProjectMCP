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


if __name__ == "__main__":
    mcp.run(transport="streamable-http")