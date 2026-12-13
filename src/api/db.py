"""Read-only SQLite connection dependency for FastAPI endpoints."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from fastapi import Depends, HTTPException

DEFAULT_DB_PATH = Path("data/processed/abosetta.db")


def get_db_path() -> Path:
    """Return the configured warehouse SQLite path without opening a connection."""
    return Path(os.environ.get("ABOSETTA_DB_PATH", str(DEFAULT_DB_PATH)))


def open_readonly_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open a read-only sqlite3 connection with Row factory enabled."""
    resolved = Path(db_path).resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Warehouse database not found: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def get_db(db_path: Path = Depends(get_db_path)) -> Iterator[sqlite3.Connection]:
    """FastAPI dependency yielding a read-only sqlite3 connection per request."""
    if not db_path.exists():
        raise HTTPException(
            status_code=503,
            detail=f"Warehouse database not found at {db_path.as_posix()}. Run `python -m src.pipeline` first.",
        )
    conn = open_readonly_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()
