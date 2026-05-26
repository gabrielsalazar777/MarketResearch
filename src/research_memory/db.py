"""Database connection helpers."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, Optional

import psycopg
from psycopg.rows import dict_row

from .config import database_url


@contextmanager
def connect(url: Optional[str] = None) -> Iterator[psycopg.Connection]:
    """Open a dict-row Postgres connection."""
    conn = psycopg.connect(
        url or database_url(),
        row_factory=dict_row,
        options="-c search_path=public",
    )
    try:
        yield conn
    finally:
        conn.close()


def ping(url: Optional[str] = None) -> bool:
    """Return True when the database accepts a simple query."""
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            row = cur.fetchone()
    return bool(row and row["ok"] == 1)
