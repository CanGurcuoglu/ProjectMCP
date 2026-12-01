import os

import psycopg
from psycopg.rows import dict_row


def database_url() -> str:
    return os.environ.get("DATABASE_URL", "postgresql://erp:erp@localhost:5432/erp")


def connect():
    return psycopg.connect(database_url(), row_factory=dict_row)
