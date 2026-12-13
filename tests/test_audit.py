"""Unit tests for Phase 1 audit helpers on small hand-built fixtures."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.audit import (
    audit_duplicates,
    audit_invoice_arithmetic,
    clean_phone,
    filter_sales_invoices,
    find_duplicate_keys,
    normalize_arabic,
)


def test_normalize_arabic_variants_whitespace_and_nulls() -> None:
    """Normalizer collapses whitespace, maps alef/taa/yaa variants, and handles nulls."""
    assert normalize_arabic("  \u0623\u062d\u0645\u062f   \u0639\u0644\u064a  ") == "\u0627\u062d\u0645\u062f \u0639\u0644\u064a"
    assert normalize_arabic("\u0625\u0628\u0631\u0627\u0647\u064a\u0645") == "\u0627\u0628\u0631\u0627\u0647\u064a\u0645"
    assert normalize_arabic("\u0622\u0645\u0627\u0644") == "\u0627\u0645\u0627\u0644"
    assert normalize_arabic("\u0633\u0627\u0631\u0629") == "\u0633\u0627\u0631\u0647"
    assert normalize_arabic("\u0645\u0635\u0637\u0641\u0649") == "\u0645\u0635\u0637\u0641\u064a"
    assert normalize_arabic(None) == ""
    assert normalize_arabic(np.nan) == ""


def test_clean_phone_rules() -> None:
    """Phone cleaner retains 11-digit numbers starting with 01 and drops invalid inputs."""
    assert clean_phone("01012345678") == "01012345678"
    assert clean_phone("0101-234-5678") == "01012345678"
    assert clean_phone("0101234567") == ""
    assert clean_phone("012456890235") == ""
    assert clean_phone("02012345678") == ""
    assert clean_phone(None) == ""
    assert clean_phone("") == ""


def test_duplicate_detection_catches_arabic_name_variant() -> None:
    """Duplicate detection groups two customers whose names differ only by Arabic variant."""
    customers = pd.DataFrame(
        [
            {"id": "C1", "name": "\u0623\u062d\u0645\u062f  \u0639\u0644\u064a", "phone": "01000000001"},
            {"id": "C2", "name": "\u0627\u062d\u0645\u062f \u0639\u0644\u064a", "phone": "01000000002"},
            {"id": "C3", "name": "\u0633\u0627\u0631\u0629", "phone": "01000000003"},
        ]
    )

    dups = find_duplicate_keys(customers, key_col="name", normalizer=normalize_arabic)
    assert len(dups) == 1
    assert dups.loc[0, "count"] == 2
    assert dups.loc[0, "record_ids"] == "C1, C2"

    summary = audit_duplicates({"customers": customers})
    name_dup_row = summary.loc[summary["check"] == "duplicate_normalized_name"]
    assert int(name_dup_row["duplicate_groups_or_rows"].iloc[0]) == 1


def test_audit_invoice_arithmetic_flags_broken_invoice() -> None:
    """Invoice arithmetic check flags mismatched item sum or total and passes valid rows."""
    invoices = pd.DataFrame(
        [
            {
                "id": "INV-OK",
                "number": "1",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": False,
                "items": [{"lineTotal": 100.0}, {"lineTotal": 50.0}],
                "subtotal": 150.0,
                "discount": 10.0,
                "shippingCost": 20.0,
                "total": 160.0,
            },
            {
                "id": "INV-BAD-ITEMS",
                "number": "2",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": False,
                "items": [{"lineTotal": 100.0}],
                "subtotal": 150.0,
                "discount": 0.0,
                "shippingCost": 0.0,
                "total": 150.0,
            },
            {
                "id": "INV-BAD-TOTAL",
                "number": "3",
                "accountPartyType": "customer",
                "status": "new",
                "amountOnly": False,
                "items": [{"lineTotal": 150.0}],
                "subtotal": 150.0,
                "discount": 10.0,
                "shippingCost": 20.0,
                "total": 150.0,
            },
        ]
    )

    res = audit_invoice_arithmetic(invoices).set_index("id")
    assert bool(res.loc["INV-OK", "items_subtotal_ok"]) is True
    assert bool(res.loc["INV-OK", "total_ok"]) is True

    assert bool(res.loc["INV-BAD-ITEMS", "items_subtotal_ok"]) is False
    assert float(res.loc["INV-BAD-ITEMS", "items_subtotal_diff"]) == 50.0
    assert bool(res.loc["INV-BAD-ITEMS", "total_ok"]) is True

    assert bool(res.loc["INV-BAD-TOTAL", "items_subtotal_ok"]) is True
    assert bool(res.loc["INV-BAD-TOTAL", "total_ok"]) is False
    assert float(res.loc["INV-BAD-TOTAL", "total_diff"]) == 10.0


def test_filter_sales_invoices_keeps_non_cancelled_customers_only() -> None:
    """Sales filter retains accountPartyType=='customer' with status!='cancelled'."""
    invoices = pd.DataFrame(
        [
            {"id": "1", "accountPartyType": "customer", "status": "new", "total": 100.0},
            {"id": "2", "accountPartyType": "customer", "status": "cancelled", "total": 200.0},
            {"id": "3", "accountPartyType": "importer", "status": "new", "total": 300.0},
            {"id": "4", "accountPartyType": "supplier", "status": "new", "total": 400.0},
        ]
    )

    filtered = filter_sales_invoices(invoices)
    assert list(filtered["id"]) == ["1"]
