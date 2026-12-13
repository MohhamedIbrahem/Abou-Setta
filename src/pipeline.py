"""Phase 3 end-to-end ETL pipeline orchestrating Extract -> Transform -> Model -> Load."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Sequence

import pandas as pd

from src.clean import CSV_EXPORT_KEYS, clean_all, write_clean_outputs
from src.extract import DEFAULT_BACKUP_PATH, load_backup
from src.model import WAREHOUSE_VIEWS, build_star_schema, load_star_schema_sqlite

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("data/processed/abosetta.db")


def run_pipeline(
    backup_path: str | Path = DEFAULT_BACKUP_PATH,
    db_path: str | Path = DEFAULT_DB_PATH,
    output_dir: str | Path | None = None,
) -> dict[str, pd.DataFrame]:
    """Run Extract -> Transform -> Model -> Load end to end and return warehouse tables."""
    resolved_backup = Path(backup_path)
    resolved_db = Path(db_path)
    resolved_out_dir = Path(output_dir) if output_dir is not None else resolved_db.parent

    stores = load_backup(resolved_backup)
    raw_rows = sum(len(df) for df in stores.values())
    logger.info("Extract: %d rows across %d stores from %s", raw_rows, len(stores), resolved_backup.as_posix())

    cleaned = clean_all(stores)
    cleaned_rows = sum(len(cleaned[key]) for key in CSV_EXPORT_KEYS if key in cleaned)
    logger.info("Transform: %d rows across %d cleaned tables", cleaned_rows, len(CSV_EXPORT_KEYS))

    tables = build_star_schema(stores, cleaned)
    model_rows = sum(len(df) for df in tables.values())
    table_summary = ", ".join(f"{name}={len(df)}" for name, df in tables.items())
    logger.info("Model: %d rows across %d star-schema tables (%s)", model_rows, len(tables), table_summary)

    written_csvs, _ = write_clean_outputs(
        output_dir=resolved_out_dir,
        report_path=resolved_out_dir / "data_cleaning.md",
        backup_path=resolved_backup,
    )
    load_star_schema_sqlite(tables, resolved_db)
    logger.info(
        "Load: %d rows into %d SQLite tables + %d views at %s (%d CSVs in %s)",
        model_rows,
        len(tables),
        len(WAREHOUSE_VIEWS),
        resolved_db.as_posix(),
        len(written_csvs),
        resolved_out_dir.as_posix(),
    )
    return tables


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the AboSetta ETL pipeline."""
    parser = argparse.ArgumentParser(description="Run the AboSetta ETL pipeline (Extract -> Transform -> Model -> Load).")
    parser.add_argument(
        "--backup",
        type=Path,
        default=DEFAULT_BACKUP_PATH,
        help=f"Path to raw backup JSON (default: {DEFAULT_BACKUP_PATH.as_posix()})",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"Path to SQLite warehouse output (default: {DEFAULT_DB_PATH.as_posix()})",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point for `python -m src.pipeline`."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args(argv)
    run_pipeline(backup_path=args.backup, db_path=args.db)


if __name__ == "__main__":
    main()
