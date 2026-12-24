import time
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool | None = None


def init() -> None:
    """Create the schema. The lock stops workers and API that start together from racing."""
    for attempt in range(30):
        try:
            with psycopg.connect(settings.database_url, connect_timeout=5) as c:
                c.execute("SELECT pg_advisory_xact_lock(42)")
                c.execute(Path(__file__).with_name("schema.sql").read_text())
            return
        except psycopg.OperationalError:
            if attempt == 29:
                raise
            time.sleep(1)


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(settings.database_url, min_size=1, max_size=12, open=True, kwargs={"row_factory": dict_row},
                               configure=lambda c: (register_vector(c), c.commit()), check=ConnectionPool.check_connection)
    return _pool


def tx():
    """One connection, one transaction: commits on success, rolls back on error."""
    return pool().connection()


def rows(sql: str, args=()) -> list[dict]:
    with tx() as c:
        return c.execute(sql, args).fetchall()


def row(sql: str, args=()) -> dict | None:
    with tx() as c:
        return c.execute(sql, args).fetchone()


def run(sql: str, args=()) -> None:
    with tx() as c:
        c.execute(sql, args)
