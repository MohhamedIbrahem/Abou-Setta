"""Tests for Phase 4 star-schema warehouse builder and T4.5 reconciliation."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.clean import clean_all
from src.extract import load_backup
from src.model import AMOUNT_ONLY_KEY, UNKNOWN_STORE_KEY, build_star_schema


def test_build_star_schema_hand_built_fixture_handles_amount_only_and_columns() -> None:
    """Fixture test: amountOnly produces synthetic row, no empty schema cols, contiguous dates."""
    stores = {
        "branches": pd.DataFrame(
            [{"id": "B1", "name": "Main", "address": "Cairo"}]
        ),
        "customers": pd.DataFrame(
            [{"id": "C1", "name": "  \u0623\u062d\u0645\u062f ", "phone": "01012345678", "branchId": "B1"}]
        ),
        "suppliers": pd.DataFrame(
            [{"id": "S1", "name": "\u0645\u0648\u0631\u062f 1", "phone": "01112345678", "type": "importer"}]
        ),
        "products": pd.DataFrame(
            [{"id": "P1", "sku": "SKU-1", "name": "\u0635\u0646\u0641 \u0623", "costPrice": 10.0, "salePrice": 15.0}]
        ),
        "invoices": pd.DataFrame(
            [
                {
                    "id": "INV-1",
                    "number": "1",
                    "accountPartyType": "customer",
                    "status": "new",
                    "invoiceDate": "2026-11-01",
                    "customerId": "C1",
                    "customerName": "\u0623\u062d\u0645\u062f",
                    "supplierName": "",
                    "customerPhone": "01012345678",
                    "branchId": "B1",
                    "amountOnly": False,
                    "subtotal": 100.0,
                    "discount": 10.0,
                    "shippingCost": 0.0,
                    "total": 90.0,
                    "items": [
                        {
                            "name": "\u0635\u0646\u0641 \u0627",
                            "qty": 2,
                            "unitPrice": 50.0,
                            "costPrice": 0.0,
                            "lineTotal": 100.0,
                            "manual": True,
                            "productId": "",
                        }
                    ],
                    "payments": [],
                },
                {
                    "id": "INV-2",
                    "number": "2",
                    "accountPartyType": "customer",
                    "status": "new",
                    "invoiceDate": "2026-11-03",
                    "customerId": "C1",
                    "customerName": "\u0623\u062d\u0645\u062f",
                    "supplierName": "",
                    "customerPhone": "01012345678",
                    "branchId": "",
                    "amountOnly": True,
                    "subtotal": 200.0,
                    "discount": 0.0,
                    "shippingCost": 0.0,
                    "total": 200.0,
                    "items": [],
                    "payments": [],
                },
                {
                    "id": "INV-3",
                    "number": "3",
                    "accountPartyType": "importer",
                    "status": "new",
                    "invoiceDate": "2026-11-02",
                    "customerId": "S1",
                    "supplierId": "S1",
                    "customerName": "",
                    "supplierName": "\u0645\u0648\u0631\u062f 1",
                    "customerPhone": "",
                    "branchId": "",
                    "amountOnly": np.nan,
                    "subtotal": 300.0,
                    "discount": 0.0,
                    "shippingCost": 0.0,
                    "total": 300.0,
                    "items": [
                        {
                            "name": "\u062e\u0627\u0645\u0629",
                            "qty": 3,
                            "unitPrice": 100.0,
                            "costPrice": 0.0,
                            "lineTotal": 300.0,
                            "manual": True,
                            "productId": "",
                        }
                    ],
                    "payments": [],
                },
            ]
        ),
        "supplierPurchases": pd.DataFrame(
            [
                {
                    "id": "SP-1",
                    "supplierId": "S1",
                    "invoiceDate": "2026-11-01",
                    "items": [{"productId": "P1", "qty": 5, "unitCost": 10.0, "lineTotal": 50.0}],
                }
            ]
        ),
    }

    cleaned = clean_all(stores)
    tables = build_star_schema(stores, cleaned)

    assert len(tables["Dim_Date"]) == 3
    assert "segment" not in tables["Dim_Customer"].columns
    assert "cost_amount" not in tables["Fact_Sales"].columns
    assert "salesrep_key" not in tables["Fact_Sales"].columns

    fact_sales = tables["Fact_Sales"]
    assert len(fact_sales) == 2
    assert set(fact_sales["invoice_key"]) == {"INV-1", "INV-2"}
    ao_row = fact_sales.loc[fact_sales["product_key"] == AMOUNT_ONLY_KEY].iloc[0]
    assert pd.isna(ao_row["quantity"])
    assert pd.isna(ao_row["unit_price"])
    assert float(ao_row["sales_amount"]) == 200.0
    assert ao_row["store_key"] == UNKNOWN_STORE_KEY
    assert UNKNOWN_STORE_KEY in set(tables["Dim_Store"]["store_key"])

    fact_inv = tables["Fact_Sales_Invoice"]
    assert len(fact_inv) == 2
    assert float(fact_inv["total"].sum()) == 290.0
    assert float(fact_inv["subtotal"].sum()) == 300.0
    assert float(fact_inv["discount"].sum()) == 10.0
    assert int(fact_inv["amount_only"].sum()) == 1

    dim_product = tables["Dim_Product"]
    matched_manual = dim_product.loc[(dim_product["source"] == "manual") & (dim_product["catalog_match"])]
    assert list(matched_manual["product_name"]) == ["\u0635\u0646\u0641 \u0627"]

    fact_purchases = tables["Fact_Purchases"]
    assert len(fact_purchases) == 2
    assert set(fact_purchases["source"]) == {"supplier_purchase", "importer_invoice"}


def test_real_backup_star_schema_targets_integrity_and_reconciliation() -> None:
    """Verify all Phase 4 row-count targets, FK integrity, PK uniqueness, and T4.5 reconciliation."""
    stores = load_backup()
    cleaned = clean_all(stores)
    tables = build_star_schema(stores, cleaned)

    dim_date = tables["Dim_Date"]
    dim_product = tables["Dim_Product"]
    dim_customer = tables["Dim_Customer"]
    dim_store = tables["Dim_Store"]
    dim_supplier = tables["Dim_Supplier"]
    fact_sales = tables["Fact_Sales"]
    fact_sales_invoice = tables["Fact_Sales_Invoice"]
    fact_purchases = tables["Fact_Purchases"]

    # Verified row counts
    assert len(dim_date) == 70
    assert dim_date["date"].min() == "2026-10-02"
    assert dim_date["date"].max() == "2026-12-10"
    assert (pd.to_datetime(dim_date["date"]).diff().dropna() == pd.Timedelta(days=1)).all()

    assert len(dim_product) == 1068
    source_counts = dim_product["source"].value_counts().to_dict()
    assert source_counts == {"manual": 886, "catalog": 181, "amount_only": 1}
    assert int(((dim_product["source"] == "manual") & dim_product["catalog_match"]).sum()) == 23

    assert len(dim_customer) == 44
    assert list(dim_customer.columns) == ["customer_key", "customer_name", "phone", "branch"]
    assert len(dim_store) == 4
    assert len(dim_supplier) == 106

    assert len(fact_sales) == 590
    assert int((fact_sales["product_key"] == AMOUNT_ONLY_KEY).sum()) == 24
    assert int((fact_sales["product_key"] != AMOUNT_ONLY_KEY).sum()) == 566
    assert list(fact_sales.columns) == [
        "sales_key",
        "invoice_key",
        "date_key",
        "product_key",
        "customer_key",
        "store_key",
        "quantity",
        "unit_price",
        "sales_amount",
    ]

    assert len(fact_sales_invoice) == 171
    assert list(fact_sales_invoice.columns) == [
        "invoice_key",
        "invoice_number",
        "date_key",
        "customer_key",
        "store_key",
        "subtotal",
        "discount",
        "shipping_cost",
        "total",
        "line_count",
        "amount_only",
    ]
    assert fact_sales_invoice["invoice_key"].is_unique
    assert fact_sales_invoice["date_key"].isin(dim_date["date_key"]).all()
    assert fact_sales_invoice["customer_key"].isin(dim_customer["customer_key"]).all()
    assert fact_sales_invoice["store_key"].isin(dim_store["store_key"]).all()
    assert fact_sales["invoice_key"].isin(fact_sales_invoice["invoice_key"]).all()
    assert float(fact_sales_invoice["total"].sum()) == pytest.approx(266482.00, abs=0.01)
    assert float(fact_sales_invoice["subtotal"].sum()) == pytest.approx(270556.00, abs=0.01)
    assert float(fact_sales_invoice["discount"].sum()) == pytest.approx(4074.00, abs=0.01)
    assert float(fact_sales_invoice["shipping_cost"].sum()) == pytest.approx(0.00, abs=0.01)
    assert int(fact_sales_invoice["amount_only"].sum()) == 24
    assert int(fact_sales_invoice["line_count"].sum()) == 566
    unknown_inv = fact_sales_invoice.loc[fact_sales_invoice["store_key"] == UNKNOWN_STORE_KEY]
    assert len(unknown_inv) == 27
    assert float(unknown_inv["total"].sum()) == pytest.approx(105895.00, abs=0.01)

    assert len(fact_purchases) == 1643
    purchase_counts = fact_purchases["source"].value_counts().to_dict()
    assert purchase_counts == {"importer_invoice": 1401, "supplier_purchase": 242}
    sp_amount = float(fact_purchases.loc[fact_purchases["source"] == "supplier_purchase", "amount"].sum())
    imp_amount = float(fact_purchases.loc[fact_purchases["source"] == "importer_invoice", "amount"].sum())
    assert sp_amount == pytest.approx(1074642.62, abs=0.01)
    assert imp_amount == pytest.approx(1197733.43, abs=0.01)

    # Primary key uniqueness
    assert dim_date["date_key"].is_unique
    assert dim_product["product_key"].is_unique
    assert dim_customer["customer_key"].is_unique
    assert dim_store["store_key"].is_unique
    assert dim_supplier["supplier_key"].is_unique
    assert fact_sales["sales_key"].is_unique

    # No orphan keys in Fact_Sales or Fact_Purchases
    assert fact_sales["date_key"].isin(dim_date["date_key"]).all()
    assert fact_sales["product_key"].isin(dim_product["product_key"]).all()
    assert fact_sales["customer_key"].isin(dim_customer["customer_key"]).all()
    assert fact_sales["store_key"].notna().all()
    assert fact_sales["store_key"].isin(dim_store["store_key"]).all()
    unknown_sales = fact_sales.loc[fact_sales["store_key"] == UNKNOWN_STORE_KEY]
    assert len(unknown_sales) == 31
    assert float(unknown_sales["sales_amount"].sum()) == pytest.approx(106000.00, abs=0.01)

    assert fact_purchases["date_key"].isin(dim_date["date_key"]).all()
    assert fact_purchases["product_key"].isin(dim_product["product_key"]).all()
    assert fact_purchases["supplier_key"].isin(dim_supplier["supplier_key"]).all()

    # T4.5 Reconciliation
    real_lines_sum = float(fact_sales.loc[fact_sales["product_key"] != AMOUNT_ONLY_KEY, "sales_amount"].sum())
    amount_only_sum = float(fact_sales.loc[fact_sales["product_key"] == AMOUNT_ONLY_KEY, "sales_amount"].sum())
    gross_sales_sum = float(fact_sales["sales_amount"].sum())
    total_discount = float(cleaned["sales_invoices"]["discount"].sum())
    reconciled_sales = gross_sales_sum - total_discount

    assert real_lines_sum == pytest.approx(167986.00, abs=0.01)
    assert amount_only_sum == pytest.approx(102570.00, abs=0.01)
    assert gross_sales_sum == pytest.approx(270556.00, abs=0.01)
    assert total_discount == pytest.approx(4074.00, abs=0.01)
    assert reconciled_sales == pytest.approx(266482.00, abs=0.01)
    assert reconciled_sales != pytest.approx(1463000.43, abs=1.0)
