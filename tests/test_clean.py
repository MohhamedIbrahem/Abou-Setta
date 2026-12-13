"""Unit and whole-file target tests for Phase 2 data cleaning helpers."""

from __future__ import annotations

import pandas as pd
import pytest

from src.clean import (
    INVOICE_DATE_COLS,
    clean_all,
    clean_names,
    clean_phone,
    clean_phones,
    count_non_empty_duplicates,
    data_quality_score,
    flatten_invoice_items,
    flatten_payments,
    normalize_arabic,
    parse_dates,
    split_invoices_by_party,
)
from src.extract import load_backup


def test_parse_dates_converts_to_tz_naive_datetime() -> None:
    """T2.1: Date columns parse cleanly to tz-naive datetime without mutating input."""
    df = pd.DataFrame(
        [
            {
                "id": "INV-1",
                "invoiceDate": "2026-10-02",
                "createdAt": "2026-11-02T19:49:38.175Z",
                "cancelledAt": None,
            },
            {
                "id": "INV-2",
                "invoiceDate": "2026-12-10",
                "createdAt": "2026-12-10T19:53:08.405Z",
                "cancelledAt": "2026-11-26T13:39:01.623Z",
            },
        ]
    )
    parsed = parse_dates(df, ["invoiceDate", "createdAt", "cancelledAt", "missingCol"])

    assert not pd.api.types.is_datetime64_any_dtype(df["invoiceDate"])
    for col in ("invoiceDate", "createdAt", "cancelledAt"):
        assert pd.api.types.is_datetime64_any_dtype(parsed[col])
        assert getattr(parsed[col].dt, "tz", None) is None
    assert parsed.loc[0, "invoiceDate"] == pd.Timestamp("2026-10-02")
    assert pd.isna(parsed.loc[0, "cancelledAt"])


def test_clean_names_preserves_raw_column() -> None:
    """T2.3: Arabic normalization keeps original values in `*_raw` and never mutates input."""
    customers = pd.DataFrame(
        [
            {"id": "C1", "name": "  \u0623\u062d\u0645\u062f   \u0639\u0644\u064a  "},
            {"id": "C2", "name": "\u0633\u0627\u0631\u0629 \u0645\u0635\u0637\u0641\u0649"},
        ]
    )
    cleaned = clean_names(customers, ["name"])

    assert customers.loc[0, "name"] == "  \u0623\u062d\u0645\u062f   \u0639\u0644\u064a  "
    assert "name_raw" not in customers.columns
    assert cleaned.loc[0, "name_raw"] == "  \u0623\u062d\u0645\u062f   \u0639\u0644\u064a  "
    assert cleaned.loc[0, "name"] == "\u0627\u062d\u0645\u062f \u0639\u0644\u064a"
    assert cleaned.loc[1, "name_raw"] == "\u0633\u0627\u0631\u0629 \u0645\u0635\u0637\u0641\u0649"
    assert cleaned.loc[1, "name"] == "\u0633\u0627\u0631\u0647 \u0645\u0635\u0637\u0641\u064a"


def test_clean_phones_preserves_raw_and_ignores_empty_in_duplicates() -> None:
    """T2.5: Phone cleaning preserves `phone_raw` and invalid phones collapsed to '' do not group."""
    df = pd.DataFrame(
        [
            {"id": "S1", "phone": "0101-234-5678"},
            {"id": "S2", "phone": "12345"},
            {"id": "S3", "phone": "not-a-phone"},
            {"id": "S4", "phone": None},
        ]
    )
    cleaned = clean_phones(df, "phone")

    assert "phone_raw" not in df.columns
    assert list(cleaned["phone"]) == ["01012345678", "", "", ""]
    assert cleaned.loc[1, "phone_raw"] == "12345"
    assert cleaned.loc[2, "phone_raw"] == "not-a-phone"
    assert count_non_empty_duplicates(cleaned, "phone") == 0


def test_split_invoices_by_party_hand_built_fixture() -> None:
    """T2.2: Splitting separates customer/importer/supplier and drops cancelled rows."""
    invoices = pd.DataFrame(
        [
            {"id": "1", "accountPartyType": "customer", "status": "new", "total": 100.0},
            {"id": "2", "accountPartyType": "customer", "status": "cancelled", "total": 50.0},
            {"id": "3", "accountPartyType": "importer", "status": "new", "total": 300.0},
            {"id": "4", "accountPartyType": "importer", "status": "cancelled", "total": 400.0},
            {"id": "5", "accountPartyType": "supplier", "status": "new", "total": 200.0},
            {"id": "6", "accountPartyType": "supplier", "status": "cancelled", "total": 25.0},
        ]
    )
    splits = split_invoices_by_party(invoices)

    assert set(splits.keys()) == {"sales", "importer", "supplier"}
    assert list(splits["sales"]["id"]) == ["1"]
    assert list(splits["importer"]["id"]) == ["3"]
    assert list(splits["supplier"]["id"]) == ["5"]


def test_flatten_items_and_payments_hand_built_fixture() -> None:
    """T2.7: Flattening produces expected columns and normalized item names."""
    invoices = pd.DataFrame(
        [
            {
                "id": "INV-1",
                "number": "1001",
                "invoiceDate": pd.Timestamp("2026-11-01"),
                "accountPartyType": "customer",
                "items": [
                    {
                        "name": "  \u0623\u0628\u0648   \u0633\u062a\u0629 ",
                        "qty": 2,
                        "unitPrice": 50.0,
                        "costPrice": 0.0,
                        "lineTotal": 100.0,
                        "manual": True,
                        "productId": "",
                    }
                ],
                "payments": [
                    {
                        "id": "PAY-1",
                        "amount": 100.0,
                        "method": "\u0643\u0627\u0634",
                        "date": "2026-11-01T10:00:00.000Z",
                    }
                ],
            },
            {
                "id": "INV-2",
                "number": "1002",
                "invoiceDate": pd.Timestamp("2026-11-02"),
                "accountPartyType": "customer",
                "items": [],
                "payments": [],
            },
        ]
    )
    items_df = flatten_invoice_items(invoices)
    pays_df = flatten_payments(invoices)

    expected_item_cols = [
        "invoice_id",
        "invoice_number",
        "invoiceDate",
        "accountPartyType",
        "name",
        "name_clean",
        "qty",
        "unitPrice",
        "costPrice",
        "lineTotal",
        "manual",
        "productId",
    ]
    assert list(items_df.columns) == expected_item_cols
    assert len(items_df) == 1
    assert items_df.loc[0, "invoice_id"] == "INV-1"
    assert items_df.loc[0, "name_clean"] == "\u0627\u0628\u0648 \u0633\u062a\u0647"

    assert len(pays_df) == 1
    assert pays_df.loc[0, "invoice_id"] == "INV-1"
    assert pays_df.loc[0, "id"] == "PAY-1"
    assert pd.api.types.is_datetime64_any_dtype(pays_df["date"])


def test_real_backup_split_flatten_and_score_targets() -> None:
    """Verify Phase 2 whole-backup split totals, flatten counts, and 5.49x headline score."""
    stores = load_backup()
    cleaned = clean_all(stores)

    sales = cleaned["sales_invoices"]
    importer = cleaned["importer_invoices"]
    supplier = cleaned["supplier_invoices"]
    items = cleaned["invoice_items"]
    payments = cleaned["payments"]

    assert len(sales) == 171
    assert float(sales["total"].sum()) == pytest.approx(266482.00, abs=0.01)
    assert int(items["invoice_id"].isin(sales["id"]).sum()) == 566
    assert int(payments["invoice_id"].isin(sales["id"]).sum()) == 139

    assert len(importer) == 219
    assert float(importer["total"].sum()) == pytest.approx(1190968.43, abs=0.01)
    assert int(items["invoice_id"].isin(importer["id"]).sum()) == 1401

    assert len(supplier) == 3
    assert float(supplier["total"].sum()) == pytest.approx(5550.00, abs=0.01)
    assert int(items["invoice_id"].isin(supplier["id"]).sum()) == 8

    assert len(items) == 2010
    assert len(payments) == 265

    for col in INVOICE_DATE_COLS:
        assert pd.api.types.is_datetime64_any_dtype(sales[col])

    score = data_quality_score(stores, cleaned)
    headline = score.iloc[0]
    assert "1,463,000.43" in str(headline["before"])
    assert "266,482.00" in str(headline["after"])
    assert "5.49x" in str(headline["change_or_note"])


def test_real_backup_no_duplicates_guard() -> None:
    """T2.4 guard: fail loudly if a future backup introduces duplicates in key stores."""
    stores = load_backup()
    cleaned = clean_all(stores)

    assert count_non_empty_duplicates(cleaned["customers"], "name", normalize_arabic) == 0
    assert count_non_empty_duplicates(cleaned["customers"], "phone", clean_phone) == 0
    assert count_non_empty_duplicates(cleaned["suppliers"], "name", normalize_arabic) == 0
    assert count_non_empty_duplicates(cleaned["suppliers"], "phone", clean_phone) == 0
    assert count_non_empty_duplicates(cleaned["products"], "name", normalize_arabic) == 0
    assert count_non_empty_duplicates(cleaned["products"], "sku") == 0
