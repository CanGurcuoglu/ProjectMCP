import os

import psycopg
import pytest
from psycopg.rows import dict_row

from erp_mcp import db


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
