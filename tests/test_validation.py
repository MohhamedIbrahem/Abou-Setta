"""Unit and whole-file tests for Phase 2 invoice validation rules (T2.6)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.clean import validate_invoices
from src.extract import load_backup


def test_validate_invoices_amount_only_carve_out_and_failures() -> None:
    """amountOnly=True with empty items passes; NaN/False with bad items or bad total fails."""
    invoices = pd.DataFrame(
        [
            {
                "id": "INV-VALID",
                "number": "1",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": False,
                "items": [{"lineTotal": 80.0}, {"lineTotal": 20.0}],
                "subtotal": 100.0,
                "discount": 5.0,
                "shippingCost": 15.0,
                "total": 110.0,
            },
            {
                "id": "INV-AMOUNT-ONLY",
                "number": "2",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": True,
                "items": [],
                "subtotal": 250.0,
                "discount": 0.0,
                "shippingCost": 0.0,
                "total": 250.0,
            },
            {
                "id": "INV-NAN-AMOUNTONLY-BAD-ITEMS",
                "number": "3",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": np.nan,
                "items": [{"lineTotal": 40.0}],
                "subtotal": 100.0,
                "discount": 0.0,
                "shippingCost": 0.0,
                "total": 100.0,
            },
            {
                "id": "INV-BAD-TOTAL",
                "number": "4",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": None,
                "items": [{"lineTotal": 100.0}],
                "subtotal": 100.0,
                "discount": 10.0,
                "shippingCost": 20.0,
                "total": 100.0,
            },
        ]
    )

    res = validate_invoices(invoices).set_index("invoice_id")

    assert bool(res.loc["INV-VALID", "total_ok"]) is True
    assert bool(res.loc["INV-VALID", "items_ok"]) is True
    assert bool(res.loc["INV-VALID", "amount_only"]) is False
    assert bool(res.loc["INV-VALID", "is_valid"]) is True

    assert bool(res.loc["INV-AMOUNT-ONLY", "amount_only"]) is True
    assert bool(res.loc["INV-AMOUNT-ONLY", "total_ok"]) is True
    assert bool(res.loc["INV-AMOUNT-ONLY", "items_ok"]) is True
    assert bool(res.loc["INV-AMOUNT-ONLY", "is_valid"]) is True

    assert bool(res.loc["INV-NAN-AMOUNTONLY-BAD-ITEMS", "amount_only"]) is False
    assert bool(res.loc["INV-NAN-AMOUNTONLY-BAD-ITEMS", "total_ok"]) is True
    assert bool(res.loc["INV-NAN-AMOUNTONLY-BAD-ITEMS", "items_ok"]) is False
    assert bool(res.loc["INV-NAN-AMOUNTONLY-BAD-ITEMS", "is_valid"]) is False

    assert bool(res.loc["INV-BAD-TOTAL", "total_ok"]) is False
    assert bool(res.loc["INV-BAD-TOTAL", "items_ok"]) is True
    assert bool(res.loc["INV-BAD-TOTAL", "is_valid"]) is False


def test_real_backup_all_404_invoices_valid_with_24_amount_only() -> None:
    """With the amountOnly carve-out, all 404 invoices validate and 24 are customer amountOnly."""
    invoices = load_backup()["invoices"]
    res = validate_invoices(invoices)

    assert len(res) == 404
    assert int(res["total_ok"].sum()) == 404
    assert int(res["items_ok"].sum()) == 404
    assert int(res["is_valid"].sum()) == 404

    amount_only_rows = res.loc[res["amount_only"]]
    assert len(amount_only_rows) == 24
    assert set(amount_only_rows["accountPartyType"]) == {"customer"}
    assert (amount_only_rows["item_count"] == 0).all()
    assert (amount_only_rows["subtotal"] > 0).all()
