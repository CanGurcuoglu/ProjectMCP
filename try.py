from erp_mcp import db, services

with db.connect() as conn:
    print(services.check_stock(conn, "SEAL-NBR-60"))
    print(services.check_stock(conn, "YOK-BOYLE-BISEY"))