"""Tests for Phase 5 analytics KPI and sales reporting functions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.analytics.kpis import (
    BranchNotFoundError,
    get_kpi_summary,
    get_sales_by_branch,
    get_sales_trend,
    get_top_products,
)
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection
from src.clean import clean_all
from src.model import UNKNOWN_STORE_KEY, build_star_schema, load_star_schema_sqlite


def _build_fixture_db(tmp_path: Path) -> tuple[sqlite3.Connection, pd.DataFrame, pd.DataFrame]:
    stores = {
        "branches": pd.DataFrame(
            [
                {"id": "B1", "name": "Branch 1", "address": "Cairo"},
                {"id": "B2", "name": "Branch 2", "address": "Giza"},
            ]
        ),
        "customers": pd.DataFrame(
            [{"id": "C1", "name": "\u0627\u062d\u0645\u062f", "phone": "01012345678", "branchId": "B1"}]
        ),
        "suppliers": pd.DataFrame(
            [{"id": "S1", "name": "\u0645\u0648\u0631\u062f", "phone": "01112345678", "type": "importer"}]
        ),
        "products": pd.DataFrame(
            [{"id": "P1", "sku": "SKU-1", "name": "\u0635\u0646\u0641 1", "costPrice": 10.0, "salePrice": 20.0}]
        ),
        "invoices": pd.DataFrame(
            [
                # ISO week 2026-W40
                {
                    "id": "INV-1",
                    "number": "1",
                    "accountPartyType": "customer",
                    "status": "new",
                    "invoiceDate": "2026-10-02",
                    "customerId": "C1",
                    "customerName": "\u0627\u062d\u0645\u062f",
                    "supplierName": "",
                    "customerPhone": "01012345678",
                    "branchId": "B1",
                    "amountOnly": False,
                    "subtotal": 120.0,
                    "discount": 20.0,
                    "shippingCost": 0.0,
                    "total": 100.0,
                    "items": [
                        {
                            "name": "\u0635\u0646\u0641 1",
                            "qty": 2,
                            "unitPrice": 60.0,
                            "costPrice": 0.0,
                            "lineTotal": 120.0,
                            "manual": True,
                            "productId": "",
                        }
                    ],
                    "payments": [],
                },
                # ISO week 2026-W43 (gap over W41-W42)
                {
                    "id": "INV-2",
                    "number": "2",
                    "accountPartyType": "customer",
                    "status": "new",
                    "invoiceDate": "2026-10-20",
                    "customerId": "C1",
                    "customerName": "\u0627\u062d\u0645\u062f",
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
                # Importer invoice: MUST be excluded from revenue
                {
                    "id": "INV-IMP",
                    "number": "3",
                    "accountPartyType": "importer",
                    "status": "new",
                    "invoiceDate": "2026-10-20",
                    "customerId": "S1",
                    "supplierId": "S1",
                    "customerName": "",
                    "supplierName": "\u0645\u0648\u0631\u062f",
                    "customerPhone": "",
                    "branchId": "B1",
                    "amountOnly": np.nan,
                    "subtotal": 9999.0,
                    "discount": 0.0,
                    "shippingCost": 0.0,
                    "total": 9999.0,
                    "items": [
                        {
                            "name": "\u062e\u0627\u0645\u0629",
                            "qty": 1,
                            "unitPrice": 9999.0,
                            "costPrice": 0.0,
                            "lineTotal": 9999.0,
                            "manual": True,
                            "productId": "",
                        }
                    ],
                    "payments": [],
                },
                # Cancelled customer invoice: MUST be excluded from revenue
                {
                    "id": "INV-CANC",
                    "number": "4",
                    "accountPartyType": "customer",
                    "status": "cancelled",
                    "invoiceDate": "2026-10-21",
                    "customerId": "C1",
                    "customerName": "\u0627\u062d\u0645\u062f",
                    "supplierName": "",
                    "customerPhone": "01012345678",
                    "branchId": "B1",
                    "amountOnly": False,
                    "subtotal": 500.0,
                    "discount": 0.0,
                    "shippingCost": 0.0,
                    "total": 500.0,
                    "items": [
                        {
                            "name": "\u0635\u0646\u0641 1",
                            "qty": 1,
                            "unitPrice": 500.0,
                            "costPrice": 0.0,
                            "lineTotal": 500.0,
                            "manual": True,
                            "productId": "",
                        }
                    ],
                    "payments": [],
                },
            ]
        ),
        "supplierPurchases": pd.DataFrame(),
    }

    cleaned = clean_all(stores)
    tables = build_star_schema(stores, cleaned)
    db_path = tmp_path / "fixture.db"
    load_star_schema_sqlite(tables, db_path)
    conn = open_readonly_connection(db_path)

    expenses = pd.DataFrame([{"id": "E1", "amount": 50.0, "createdAt": "2026-10-15T10:00:00Z"}])
    returns = pd.DataFrame(
        [
            {"id": "R1", "partyType": "customer", "customerId": "C1", "returnedValue": 15.0, "date": "2026-10-18"},
            {"id": "R2", "partyType": "importer", "customerId": "S1", "returnedValue": 40.0, "date": "2026-10-18"},
            {"id": "R3", "partyType": "customer", "customerId": "S1", "returnedValue": 99.0, "date": "2026-10-18"},
        ]
    )
    return conn, expenses, returns


def test_kpis_hand_built_fixture_aov_exclusions_and_filtering(tmp_path: Path) -> None:
    """Verify AOV = revenue/orders, importer/cancelled exclusion, branch filter, and WoW edge cases."""
    conn, expenses, returns = _build_fixture_db(tmp_path)
    try:
        summary = get_kpi_summary(conn, expenses=expenses, returns=returns)
        assert summary["revenue"] == pytest.approx(300.0, abs=0.01)
        assert summary["orders"] == 2
        assert summary["aov"] == pytest.approx(150.0, abs=0.01)
        assert summary["net_after_expenses"] == pytest.approx(250.0, abs=0.01)
        # Only R1 (partyType='customer' and C1 in Dim_Customer) qualifies; R2 (importer) and R3 (S1 not customer) excluded
        assert summary["return_rate"] == pytest.approx(5.0, abs=0.0001)
        assert summary["importer_refunds_excluded"] == pytest.approx(40.0, abs=0.01)
        # Last 7 days with data (Oct 14-20: 200) vs the 7 days before (Oct 7-13: no sales) => None, never a
        # comparison against an older, non-adjacent week.
        assert summary["wow_growth"] is None
        assert summary["wow_basis"]["current_window"] == ["2026-10-14", "2026-10-20"]
        assert summary["wow_basis"]["previous_revenue"] == 0.0
        assert summary["gross_profit"] is None
        assert summary["conversion_rate"] is None

        # Single week present => wow_growth must be None (not 0)
        single_week = get_kpi_summary(
            conn,
            start_date="2026-10-02",
            end_date="2026-10-04",
            expenses=expenses,
            returns=returns,
        )
        assert single_week["orders"] == 1
        assert single_week["revenue"] == pytest.approx(100.0, abs=0.01)
        assert single_week["wow_growth"] is None

        # Branch filtering: B1 has 100.0, UNKNOWN has 200.0; branch-filtered expenses/returns are None
        b1 = get_kpi_summary(conn, branch_id="B1", expenses=expenses, returns=returns)
        assert b1["revenue"] == pytest.approx(100.0, abs=0.01)
        assert b1["orders"] == 1
        assert b1["aov"] == pytest.approx(100.0, abs=0.01)
        assert b1["net_after_expenses"] is None
        assert b1["return_rate"] is None

        unk = get_kpi_summary(conn, branch_id=UNKNOWN_STORE_KEY, expenses=expenses, returns=returns)
        assert unk["revenue"] == pytest.approx(200.0, abs=0.01)
        assert unk["orders"] == 1

        # Empty branch B2 exists in Dim_Store -> 0 orders, 0.0 revenue, aov=None
        b2 = get_kpi_summary(conn, branch_id="B2", expenses=expenses, returns=returns)
        assert b2["orders"] == 0
        assert b2["revenue"] == 0.0
        assert b2["aov"] is None

        with pytest.raises(BranchNotFoundError):
            get_kpi_summary(conn, branch_id="NOPE", expenses=expenses, returns=returns)

        with pytest.raises(ValueError):
            get_kpi_summary(conn, start_date="2026-10-10", end_date="2026-10-01", expenses=expenses, returns=returns)
    finally:
        conn.close()


def test_real_warehouse_verified_kpi_anchors_and_breakdowns() -> None:
    """Assert every verified Phase 5 anchor against data/processed/abosetta.db."""
    assert DEFAULT_DB_PATH.exists(), "Run `python -m src.pipeline` before running KPI tests."
    conn = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        summary = get_kpi_summary(conn)
        assert summary["revenue"] == pytest.approx(266482.00, abs=0.01)
        assert summary["revenue"] != pytest.approx(1463000.43, abs=1.0)
        assert summary["revenue"] != pytest.approx(270556.00, abs=0.01)
        assert summary["orders"] == 171
        assert summary["aov"] == pytest.approx(1558.37, abs=0.01)
        assert summary["return_rate"] == 0.0
        assert summary["return_rate"] != pytest.approx(0.4128, abs=0.001)
        assert summary["importer_refunds_excluded"] == pytest.approx(1100.00, abs=0.01)
        assert summary["net_after_expenses"] == pytest.approx(176037.00, abs=0.01)
        # Dec 4-10 (98,257) vs Nov 27 - Dec 3 (11,825): one definition for the KPI tile, the AI and insights.
        assert summary["wow_growth"] == pytest.approx(730.93, abs=0.01)
        assert summary["wow_basis"]["current_window"] == ["2026-12-04", "2026-12-10"]
        assert summary["wow_basis"]["previous_window"] == ["2026-11-27", "2026-12-03"]
        assert summary["gross_profit"] is None
        assert summary["conversion_rate"] is None

        caveats_text = " ".join(summary["data_caveats"]).lower()
        assert len(summary["data_caveats"]) >= 6
        assert "gross_profit" in caveats_text
        assert "conversion_rate" in caveats_text
        assert "return_rate" in caveats_text
        assert "unassigned" in caveats_text
        assert "12.7%" in caveats_text
        assert "expenses" in caveats_text

        # Non-adjacent weeks are not compared: up to Oct 25 the 7 days before the last week have no sales.
        w40_w43 = get_kpi_summary(conn, start_date="2026-10-02", end_date="2026-10-25")
        assert w40_w43["wow_growth"] is None
        # November: Nov 24-30 vs Nov 17-23.
        nov = get_kpi_summary(conn, start_date="2026-11-01", end_date="2026-11-30")
        assert nov["wow_growth"] == pytest.approx(53.21, abs=0.01)

        # Weekly trend matches exact ISO weeks present
        weekly = get_sales_trend(conn, freq="week")
        assert weekly["total_orders"] == 171
        assert weekly["total_revenue"] == pytest.approx(266482.00, abs=0.01)
        non_empty_weeks = {p["period"]: p["revenue"] for p in weekly["points"] if p["orders"] > 0}
        assert non_empty_weeks == {
            "2026-W40": 1400.0,
            "2026-W43": 9310.0,
            "2026-W44": 26875.0,
            "2026-W45": 77125.0,
            "2026-W46": 38780.0,
            "2026-W47": 1870.0,
            "2026-W48": 2865.0,
            "2026-W49": 42110.0,
            "2026-W50": 66147.0,
        }

        daily = get_sales_trend(conn, freq="day")
        assert len(daily["points"]) == 70
        assert daily["total_orders"] == 171
        assert daily["total_revenue"] == pytest.approx(266482.00, abs=0.01)

        # Branch breakdown matches verified invoice-grain totals
        by_branch = get_sales_by_branch(conn)
        assert by_branch["total_orders"] == 171
        assert by_branch["total_revenue"] == pytest.approx(266482.00, abs=0.01)
        assert by_branch["unassigned_orders"] == 27
        assert by_branch["unassigned_revenue"] == pytest.approx(105895.00, abs=0.01)
        branch_revs = {b["branch_id"]: b["revenue"] for b in by_branch["branches"]}
        assert branch_revs == {
            "UNKNOWN": 105895.00,
            "BR-1793378210902-18i8c": 84875.00,
            "BR-1793378402840-4qfqa": 48842.00,
            "BR-1793294949513-ewoqu": 26870.00,
        }

        # Top products from Fact_Sales excludes AMOUNT-ONLY and reports 12.7% catalog coverage
        top = get_top_products(conn, limit=10)
        assert len(top["products"]) == 10
        assert all(p["product_key"] != "AMOUNT-ONLY" for p in top["products"])
        assert top["excluded_amount_only_sales"] == pytest.approx(102570.00, abs=0.01)
        assert top["catalog_coverage_pct"] == pytest.approx(12.7, abs=0.1)
    finally:
        conn.close()


def test_top_products_leave_out_lump_sum_lines() -> None:
    from src.analytics.kpis import get_top_products, non_product_keys

    conn = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        assert len(non_product_keys(conn)) >= 1
        top = get_top_products(conn, limit=200)
        assert top["excluded_non_product_lines"] == 1
        assert top["excluded_non_product_sales"] == pytest.approx(10000.0, abs=0.01)
        names = {p["product_name"].strip() for p in top["products"]}
        assert "الاجمالي" not in names
    finally:
        conn.close()


def test_branch_rows_carry_share_of_assigned_revenue() -> None:
    from src.analytics.kpis import get_sales_by_branch

    conn = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        rows = get_sales_by_branch(conn)["branches"]
        assigned = [r for r in rows if r["share_of_assigned_pct"] is not None]
        assert sum(r["share_of_assigned_pct"] for r in assigned) == pytest.approx(100.0, abs=0.1)
        assert all(r["share_of_assigned_pct"] is None for r in rows if r["branch_id"] == UNKNOWN_STORE_KEY)
    finally:
        conn.close()
