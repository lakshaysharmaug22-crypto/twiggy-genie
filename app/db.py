"""Postgres access: one small connection pool and a transaction helper."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    """Opened on first use. `check` replaces connections that died while a serverless instance slept."""
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            get_settings().database_url,
            min_size=0,
            max_size=8,
            timeout=15,
            max_idle=60,
            check=ConnectionPool.check_connection,
            # Hosted Postgres sits behind a transaction pooler, which cannot keep prepared statements.
            kwargs={"row_factory": dict_row, "prepare_threshold": None},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def tx() -> Iterator[Connection]:
    """One transaction: commits when the block ends, rolls back if it raises."""
    with pool().connection() as conn:
        yield conn


def create_schema() -> None:
    with tx() as conn:
        conn.execute(Path(__file__).with_name("schema.sql").read_text())
