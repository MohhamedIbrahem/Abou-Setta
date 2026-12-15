"""Tests for Phase 9 anomalies, alerts and recommendations on the real warehouse (verified anchors)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

import pytest

from src.analytics.alerts import (
    detect_large_discounts,
    detect_sales_anomalies,
    get_alerts,
    get_recommendations,
)
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection


@pytest.fixture(scope="module")
def warehouse() -> Iterator[sqlite3.Connection]:
    conn = open_readonly_connection(DEFAULT_DB_PATH)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def all_alerts(warehouse: sqlite3.Connection) -> dict:
    return get_alerts(warehouse)


def test_exactly_four_anomalous_days_with_population_sd(warehouse: sqlite3.Connection) -> None:
    r = detect_sales_anomalies(warehouse)
    assert r["sd_convention"].startswith("population")
    assert r["mean_daily_revenue"] == pytest.approx(3806.89, abs=0.01)
    assert r["sd_daily_revenue"] == pytest.approx(6744.01, abs=0.01)
    got = {d["date"]: (d["revenue"], d["z_score"]) for d in r["anomalous_days"]}
    assert got == {
        "2026-11-06": (18470.00, 2.17),
        "2026-11-09": (22280.00, 2.74),
        "2026-12-06": (32110.00, 4.20),
        "2026-12-08": (21405.00, 2.61),
    }


def test_large_discounts_count_and_maximum(warehouse: sqlite3.Connection) -> None:
    r = detect_large_discounts(warehouse)
    assert r["invoices"] == 171
    assert r["invoices_with_discount"] == 83
    assert r["total_discount"] == pytest.approx(4074.00, abs=0.01)
    assert r["invoices_above_threshold"] == 19
    assert len(r["flagged"]) == 19
    assert r["max_ratio_pct"] == pytest.approx(83.3, abs=0.05)
    assert r["max_ratio_invoice"] == "INV-1796751083515-rl900"


def test_below_cost_is_reported_as_not_computable(all_alerts: dict) -> None:
    check = next(c for c in all_alerts["checks"] if c["type"] == "below_cost_sale")
    assert check["status"] == "not_computable"
    assert all_alerts["counts_by_type"]["below_cost_sale"] == 0


def test_at_risk_customers_empty_with_explanation(all_alerts: dict) -> None:
    block = all_alerts["at_risk_customers"]
    assert block["customers"] == [] and block["count"] == 0
    assert "nobody has lapsed" in block["explanation"]
    check = next(c for c in all_alerts["checks"] if c["type"] == "at_risk_customer")
    assert check["status"] == "no_alerts"
    assert all_alerts["counts_by_type"]["at_risk_customer"] == 0


def test_revenue_concentration_alert_is_high(all_alerts: dict) -> None:
    conc = [a for a in all_alerts["alerts"] if a["type"] == "revenue_concentration"]
    assert len(conc) == 1
    assert conc[0]["severity"] == "high"
    assert conc[0]["value"] == pytest.approx(59.92, abs=0.005)
    assert conc[0]["entity_id"] == "CUS-1793648978153-3cigh"
    assert "159,675.00 of 266,482.00" in conc[0]["message"]


def test_vendor_balance_alerts_cover_every_large_balance(all_alerts: dict) -> None:
    vendor = [a for a in all_alerts["alerts"] if a["type"] == "vendor_balance"]
    high = {a["entity_id"]: a["value"] for a in vendor if a["severity"] == "high"}
    # Every vendor over 300,000 gets its own alert; the cap of five that hid the rest is gone.
    assert high == {
        "SUP-1793818121576-qliur": -401349.00,
        "SUP-1793302918356-av2i4": -401130.00,
        "SUP-1793817695463-0tywr": -329786.00,
    }
    summary = [a for a in vendor if a["severity"] == "medium"]
    assert len(summary) == 1 and summary[0]["value"] == 25
    # The 4th-largest balance (only in the ledger, no purchase documents) is named first in the summary.
    assert "283,944" in summary[0]["message"]


def test_stock_depletion_covers_the_four_zero_qty_products(all_alerts: dict) -> None:
    stock = [a for a in all_alerts["alerts"] if a["type"] == "stock_depletion"]
    assert len(stock) == 4
    assert all(a["value"] == 0.0 for a in stock)


def test_type_and_severity_filters(warehouse: sqlite3.Connection, all_alerts: dict) -> None:
    only_disc = get_alerts(warehouse, type="large_discount")
    assert only_disc["total_alerts"] == 19
    assert {a["type"] for a in only_disc["alerts"]} == {"large_discount"}
    assert [c["type"] for c in only_disc["checks"]] == ["large_discount"]

    high = get_alerts(warehouse, severity="high")
    assert high["total_alerts"] == all_alerts["counts_by_severity"]["high"]
    assert {a["severity"] for a in high["alerts"]} == {"high"}

    both = get_alerts(warehouse, type="sales_anomaly", severity="high")
    assert [a["date"] for a in both["alerts"]] == ["2026-12-06"]

    assert get_alerts(warehouse, type="at_risk_customer")["alerts"] == []
    with pytest.raises(ValueError):
        get_alerts(warehouse, type="nope")
    with pytest.raises(ValueError):
        get_alerts(warehouse, severity="critical")


def test_recommendations_are_tied_to_measured_numbers(warehouse: sqlite3.Connection) -> None:
    r = get_recommendations(warehouse)
    assert 5 <= r["count"] <= 7
    ev = {rec["id"]: rec["evidence"] for rec in r["recommendations"]}
    assert ev["R1"]["items_manual_without_product_id"] == 2010 and ev["R1"]["share_pct"] == 100.0
    assert ev["R2"]["items_with_zero_cost_price"] == 2010
    assert ev["R3"]["top_customer_share_pct"] == pytest.approx(59.92, abs=0.005)
    assert ev["R2"]["expenses"] == 57 and ev["R2"]["expenses_with_business_date"] == 0
    assert ev["R3"]["account_early_invoices"] == 48 and ev["R3"]["early_invoices"] == 51
    assert ev["R4"]["unassigned_invoices"] == 27
    assert ev["R4"]["invoices_without_sales_id"] == 171 and ev["R4"]["sales_id_empty_share_pct"] == 100.0
    # Owner decision: evidence on both sides, revenue is not changed on a guess.
    assert ev["R5"]["importer_invoices"] == 219 and ev["R5"]["collection_receipts"] == 120
    assert ev["R5"]["settlements_cash_in"] == 58
    assert ev["R6"]["products_with_low_stock_unset"] == 181 and ev["R6"]["sale_movements"] == 0
    assert ev["R7"]["suppliers_with_valid_phone"] == 15 and ev["R7"]["vendors_over_threshold"] == 28
    titles = {rec["id"]: rec["title"] for rec in r["recommendations"]}
    assert "shared or back-filled" in titles["R3"]


def test_discount_alert_shows_reason_and_softens_severity(all_alerts: dict) -> None:
    disc = [a for a in all_alerts["alerts"] if a["type"] == "large_discount"]
    assert len(disc) == 19
    with_reason = [a for a in disc if "Reason recorded" in a["message"]]
    assert with_reason and all(a["severity"] == "medium" for a in with_reason)
    assert all("No reason recorded" in a["message"] for a in disc if a not in with_reason)


def test_zero_subtotal_discount_is_flagged_as_full_discount() -> None:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE Dim_Date (date_key INT, date TEXT);
        INSERT INTO Dim_Date VALUES (20260105, '2026-01-05');
        CREATE TABLE Fact_Sales_Invoice (invoice_key TEXT, invoice_number TEXT, date_key INT,
            customer_key TEXT, subtotal REAL, discount REAL, total REAL);
        INSERT INTO Fact_Sales_Invoice VALUES ('I1', 'N1', 20260105, 'C', 0, 500, 0);
        INSERT INTO Fact_Sales_Invoice VALUES ('I2', 'N2', 20260105, 'C', NULL, 50, 0);
        INSERT INTO Fact_Sales_Invoice VALUES ('I3', 'N3', 20260105, 'C', 1000, 10, 990);
        """
    )
    try:
        r = detect_large_discounts(conn)
    finally:
        conn.close()
    assert {f["invoice_key"] for f in r["flagged"]} == {"I1", "I2"}
    assert all(f["discount_ratio_pct"] == 100.0 for f in r["flagged"])


def test_vendor_alerts_respect_minimum_balance(all_alerts: dict) -> None:
    from src.analytics.alerts import VENDOR_MIN_BALANCE

    vendor = [a for a in all_alerts["alerts"] if a["type"] == "vendor_balance" and a["entity_id"]]
    assert vendor and all(abs(a["value"]) >= VENDOR_MIN_BALANCE for a in vendor)


def test_salesid_evidence_counts_sales_invoices_only(warehouse: sqlite3.Connection) -> None:
    # Sales-rep evidence now sits in R4 (branch and sales rep): its base is the 171 sales invoices.
    r4 = next(r for r in get_recommendations(warehouse)["recommendations"] if r["id"] == "R4")
    assert r4["evidence"]["invoices"] == 171 and r4["evidence"]["invoices_without_sales_id"] == 171
