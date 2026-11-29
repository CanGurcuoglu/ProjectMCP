import psycopg
from psycopg.rows import dict_row

DATABASE_URL = "postgresql://erp:erp@localhost:5432/erp"


def connect():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)