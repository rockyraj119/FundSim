"""Lightweight SQLite helpers for connecting, initialising, and managing sessions."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from data.schema import SCHEMA_SQL

DB_PATH = Path(__file__).resolve().with_name("portfolios.db")

def get_connection() -> sqlite3.Connection:
    """Open a SQLite connection with row factory and FK enforcement."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def init_db() -> None:
    """Create tables/indexes if they do not exist using the bundled schema."""
    conn = get_connection()
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()

@contextmanager
def db_session():
    """
    Ensures multi-step updates are atomic.
    If anything fails: rollback.
    """
    conn = get_connection()
    try:
        conn.execute("BEGIN;")
        # Pause and execute code block before continuing
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
