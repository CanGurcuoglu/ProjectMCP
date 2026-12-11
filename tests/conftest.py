import os
from urllib.parse import urlparse

import psycopg
import pytest
from psycopg.rows import dict_row

from erp_mcp import db


@pytest.fixture(scope="session", autouse=True)
def require_test_database():
    """Prevent destructive test fixtures from running against a development database."""
    name = urlparse(db.database_url()).path.lstrip("/")
    if not name.endswith("_test") and not os.environ.get("CI"):
        pytest.exit(
            f"Refusing to run: DATABASE_URL points to '{name}', not a '*_test' database. "
            "Set DATABASE_URL to the test database (see README).",
            returncode=2,
        )


@pytest.fixture
def conn():
    """Her test kendi transaction'ında çalışır ve sonunda geri alınır: veri hiç değişmez."""
    try:
        c = psycopg.connect(db.database_url(), row_factory=dict_row)
    except psycopg.OperationalError:
        if os.environ.get("CI"):  # CI'da sessizce atlama, test başarısız olsun
            raise
        pytest.skip("database not available")
    yield c
    c.rollback()
    c.close()
