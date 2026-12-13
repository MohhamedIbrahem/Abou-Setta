"""Smoke and idempotency tests for the Phase 3 end-to-end ETL pipeline."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from src.clean import CSV_EXPORT_KEYS
from src.model import WAREHOUSE_TABLES, WAREHOUSE_VIEWS
from src.pipeline import main, run_pipeline


def _sqlite_objects(db_path: Path) -> dict[str, set[str]]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
    finally:
        conn.close()
    return {
        "table": {name for name, kind in rows if kind == "table"},
        "view": {name for name, kind in rows if kind == "view"},
    }


def _row_counts(db_path: Path, names: tuple[str, ...]) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        return {name: int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]) for name in names}
    finally:
        conn.close()


def test_pipeline_smoke_creates_tables_views_csvs_and_is_idempotent(tmp_path: Path) -> None:
    """Running pipeline twice creates all tables/views/CSVs with identical non-empty counts."""
    db_path = tmp_path / "abosetta.db"

    run_pipeline(db_path=db_path, output_dir=tmp_path)

    objects = _sqlite_objects(db_path)
    assert set(WAREHOUSE_TABLES).issubset(objects["table"])
    assert set(WAREHOUSE_VIEWS.keys()).issubset(objects["view"])

    all_names = WAREHOUSE_TABLES + tuple(WAREHOUSE_VIEWS.keys())
    counts_first = _row_counts(db_path, all_names)
    for name, count in counts_first.items():
        assert count > 0, f"Expected non-empty object: {name}"

    for key in CSV_EXPORT_KEYS:
        assert (tmp_path / f"{key}.csv").exists()

    # Verify zero-prefixed phone strings survive SQLite storage
    conn = sqlite3.connect(db_path)
    try:
        sample_phones = [
            row[0]
            for row in conn.execute("SELECT phone FROM Dim_Customer WHERE phone != '' LIMIT 5").fetchall()
        ]
    finally:
        conn.close()
    assert sample_phones
    assert all(isinstance(p, str) and p.startswith("01") and len(p) == 11 for p in sample_phones)

    # Re-run to verify idempotency (no doubled row counts)
    run_pipeline(db_path=db_path, output_dir=tmp_path)
    counts_second = _row_counts(db_path, all_names)
    assert counts_second == counts_first


def test_pipeline_cli_accepts_backup_and_db_args(tmp_path: Path) -> None:
    """CLI entry point runs with --backup and --db arguments."""
    db_path = tmp_path / "cli_warehouse.db"
    main(["--backup", "data/raw/abosetta_backup.json", "--db", str(db_path)])

    assert db_path.exists()
    counts = _row_counts(db_path, WAREHOUSE_TABLES)
    assert counts["Fact_Sales"] == 590
    assert counts["Fact_Sales_Invoice"] == 171
    assert counts["Fact_Purchases"] == 1643
