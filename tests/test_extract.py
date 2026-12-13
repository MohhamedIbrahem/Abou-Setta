"""Tests for raw JSON backup extraction."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from src.extract import load_backup

REQUIRED_STORES = [
    "invoices",
    "customers",
    "products",
    "branches",
    "sales",
    "suppliers",
    "supplierPurchases",
    "ledger",
    "expenses",
    "returns",
    "inventoryBalances",
    "inventoryMovements",
]


def test_load_backup_smoke_real_file() -> None:
    """Smoke test: real backup loads and all PLAN.md stores are present and non-empty."""
    stores = load_backup()
    assert isinstance(stores, dict)
    assert len(stores) > 0
    for name, df in stores.items():
        assert isinstance(name, str)
        assert isinstance(df, pd.DataFrame)

    for required in REQUIRED_STORES:
        assert required in stores, f"Missing required store: {required}"
        assert len(stores[required]) > 0, f"Expected rows in store: {required}"


def test_load_backup_missing_stores_raises(tmp_path: Path) -> None:
    """load_backup raises ValueError when top-level 'stores' dict is missing."""
    bad_file = tmp_path / "bad_backup.json"
    bad_file.write_text(json.dumps({"version": 1}), encoding="utf-8")

    with pytest.raises(ValueError, match="stores"):
        load_backup(bad_file)
