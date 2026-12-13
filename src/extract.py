"""Raw JSON backup extraction utilities."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

DEFAULT_BACKUP_PATH = Path("data/raw/abosetta_backup.json")


def load_backup(path: str | Path = DEFAULT_BACKUP_PATH) -> dict[str, pd.DataFrame]:
    """Load the AboSetta JSON backup into a mapping of store name to DataFrame.

    Reads the file read-only with UTF-8 encoding and converts each list under
    the top-level ``stores`` dictionary into a ``pandas.DataFrame``.
    """
    backup_path = Path(path)
    with backup_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    stores = payload.get("stores")
    if not isinstance(stores, dict):
        raise ValueError("Expected top-level 'stores' dictionary in backup JSON.")

    return {
        store_name: pd.DataFrame(records if isinstance(records, list) else [])
        for store_name, records in stores.items()
    }
