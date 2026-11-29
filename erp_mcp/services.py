def check_stock(conn, sku):
    return conn.execute(
        "SELECT sku, name, stock, unit_price FROM products WHERE sku = %s",
        (sku,),
    ).fetchone()