"""Tests for Phase 6 RFM segmentation (hand-built fixture + measured facts on the real warehouse)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta

import pandas as pd
import pytest

from src.analytics.rfm import (
    CustomerNotFoundError,
    assign_segment,
    compute_rfm,
    get_customer_detail,
    get_customer_segments,
    get_top_customers,
)
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection

TOP_CUSTOMER = "CUS-1793648978153-3cigh"


def _date_key(day: str) -> int:
    return int(day.replace("-", ""))


@pytest.fixture()
def fixture_conn() -> Iterator[sqlite3.Connection]:
    """Small warehouse: a recent big spender, a lapsed buyer, a one-off buyer and a non-buyer."""
    start = date(2026, 1, 1)
    days = [(start + timedelta(days=i)).isoformat() for i in range(120)]
    invoices: list[dict[str, object]] = []
    # CHAMP: 12 invoices x 2,000 in the last 12 days of the range (2026-04-19..2026-04-30).
    for i in range(12):
        invoices.append({"customer_key": "CHAMP", "date": days[108 + i], "total": 2000.0})
    # LAPSED: 3 invoices in January, nothing since.
    for i in range(3):
        invoices.append({"customer_key": "LAPSED", "date": days[i * 5], "total": 500.0})
    # ONEOFF: a single recent invoice.
    invoices.append({"customer_key": "ONEOFF", "date": days[115], "total": 300.0})

    conn = sqlite3.connect(":memory:")
    pd.DataFrame({"date_key": [_date_key(d) for d in days], "date": days}).to_sql("Dim_Date", conn, index=False)
    pd.DataFrame(
        {
            "customer_key": ["CHAMP", "LAPSED", "ONEOFF", "NOBUY"],
            "customer_name": ["A", "B", "C", "D"],
            "phone": ["", "", "", ""],
            "branch": [None, None, None, None],
        }
    ).to_sql("Dim_Customer", conn, index=False)
    pd.DataFrame(
        [
            {
                "invoice_key": f"INV-{n}",
                "invoice_number": f"N-{n}",
                "date_key": _date_key(str(inv["date"])),
                "customer_key": inv["customer_key"],
                "store_key": "UNKNOWN",
                "total": inv["total"],
                "amount_only": False,
            }
            for n, inv in enumerate(invoices)
        ]
    ).to_sql("Fact_Sales_Invoice", conn, index=False)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="module")
def real_conn() -> Iterator[sqlite3.Connection]:
    conn = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        yield conn
    finally:
        conn.close()


# ------------------------------------------------------------------ rules on a hand-built fixture


@pytest.mark.parametrize(
    ("recency", "frequency", "monetary", "expected"),
    [
        (0, 52, 159675.0, "Champions"),
        (31, 52, 159675.0, "At Risk"),
        (2, 10, 19999.0, "Loyal"),
        (2, 5, 100.0, "Loyal"),
        (2, 4, 100.0, "Potential"),
        (2, 2, 100.0, "Potential"),
        (2, 1, 9999.0, "New"),
        (30, 1, 10.0, "New"),
    ],
)
def test_assign_segment_rules(recency: int, frequency: int, monetary: float, expected: str) -> None:
    assert assign_segment(recency, frequency, monetary) == expected


def test_fixture_recent_big_spender_is_champion_and_lapsed_buyer_is_at_risk(fixture_conn: sqlite3.Connection) -> None:
    rfm = compute_rfm(fixture_conn)
    assert rfm["as_of"] == "2026-04-30"
    by_key = {c["customer_key"]: c for c in rfm["customers"]}
    assert set(by_key) == {"CHAMP", "LAPSED", "ONEOFF"}

    assert by_key["CHAMP"]["recency_days"] == 0
    assert by_key["CHAMP"]["frequency"] == 12
    assert by_key["CHAMP"]["monetary"] == pytest.approx(24000.0)
    assert by_key["CHAMP"]["segment"] == "Champions"

    assert by_key["LAPSED"]["recency_days"] == (date(2026, 4, 30) - date(2026, 1, 11)).days
    assert by_key["LAPSED"]["segment"] == "At Risk"
    assert by_key["ONEOFF"]["segment"] == "New"

    segments = get_customer_segments(fixture_conn)
    counts = {s["segment"]: s["customers"] for s in segments["segments"]}
    assert counts == {"Champions": 1, "Loyal": 0, "Potential": 0, "New": 1, "At Risk": 1}
    assert segments["customers_without_sales"] == 1
    # Recency is NOT degenerate in this fixture, so no note.
    assert segments["recency_note"] is None


def test_fixture_as_of_override_is_point_in_time(fixture_conn: sqlite3.Connection) -> None:
    rfm = compute_rfm(fixture_conn, as_of="2026-01-15")
    by_key = {c["customer_key"]: c for c in rfm["customers"]}
    assert set(by_key) == {"LAPSED"}
    assert by_key["LAPSED"]["recency_days"] == 4
    assert by_key["LAPSED"]["segment"] == "Potential"


def test_fixture_customer_detail_and_404(fixture_conn: sqlite3.Connection) -> None:
    nobuy = get_customer_detail(fixture_conn, "NOBUY")
    assert nobuy["has_sales"] is False
    assert nobuy["segment"] is None and nobuy["monetary"] is None
    assert nobuy["purchases"] == []
    assert nobuy["account_balance"] is None

    with pytest.raises(CustomerNotFoundError):
        get_customer_detail(fixture_conn, "DOES-NOT-EXIST")


# ------------------------------------------------------------------ measured facts on the real DB


def test_real_rfm_measured_facts(real_conn: sqlite3.Connection) -> None:
    seg = get_customer_segments(real_conn)
    assert seg["as_of"] == "2026-12-10"
    assert seg["customers_total"] == 44
    assert seg["customers_with_sales"] == 43
    assert seg["customers_without_sales"] == 1
    assert (seg["recency_days_min"], seg["recency_days_max"]) == (0, 4)
    assert (seg["frequency_min"], seg["frequency_max"]) == (1, 52)
    assert seg["repeat_purchase_rate_pct"] == pytest.approx(74.4, abs=0.05)
    assert seg["avg_invoices_per_customer"] == pytest.approx(3.98, abs=0.005)
    assert seg["total_revenue"] == pytest.approx(266482.00, abs=0.01)

    customers = compute_rfm(real_conn)["customers"]
    assert sum(1 for c in customers if c["frequency"] == 1) == 11
    # Measured 39 / 4 (the brief said 40 / 3): CUS-1796310670459-8kzh0 first bought on 2026-12-03.
    assert sum(1 for c in customers if c["first_purchase"] >= "2026-12-06") == 39
    assert sum(1 for c in customers if c["first_purchase"] < "2026-12-06") == 4


def test_real_segments_are_honest_not_backfilled(real_conn: sqlite3.Connection) -> None:
    seg = get_customer_segments(real_conn)
    counts = {s["segment"]: s["customers"] for s in seg["segments"]}
    assert counts == {"Champions": 1, "Loyal": 8, "Potential": 23, "New": 11, "At Risk": 0}
    assert sum(counts.values()) == 43
    at_risk = next(s for s in seg["segments"] if s["segment"] == "At Risk")
    assert at_risk["share_pct"] == 0.0
    assert seg["recency_note"] is not None
    assert "degenerate" in seg["recency_note"]
    assert "Frequency and Monetary" in seg["recency_note"]


def test_real_top_customer_concentration(real_conn: sqlite3.Connection) -> None:
    top = get_top_customers(real_conn, limit=5)
    assert len(top["customers"]) == 5
    first = top["customers"][0]
    assert first["customer_key"] == TOP_CUSTOMER
    assert first["frequency"] == 52
    assert first["monetary"] == pytest.approx(159675.00, abs=0.01)
    assert first["revenue_share_pct"] == pytest.approx(59.9, abs=0.05)
    assert first["first_purchase"] == "2026-10-02"
    assert first["last_purchase"] == "2026-12-10"
    assert first["segment"] == "Champions"
    assert top["top_customer_share_pct"] == first["revenue_share_pct"]
    monetary = [c["monetary"] for c in top["customers"]]
    assert monetary == sorted(monetary, reverse=True)

    with pytest.raises(ValueError):
        get_top_customers(real_conn, limit=0)


def test_real_customer_detail(real_conn: sqlite3.Connection) -> None:
    detail = get_customer_detail(real_conn, TOP_CUSTOMER)
    assert detail["has_sales"] is True
    assert detail["frequency"] == 52 == len(detail["purchases"])
    assert sum(p["total"] for p in detail["purchases"]) == pytest.approx(159675.00, abs=0.01)
    assert detail["account_balance"] is None
    assert any("ledger" in c for c in detail["caveats"])

    no_sales = real_conn.execute(
        "SELECT customer_key FROM Dim_Customer WHERE customer_key NOT IN "
        "(SELECT customer_key FROM Fact_Sales_Invoice)"
    ).fetchall()
    assert len(no_sales) == 1
    empty = get_customer_detail(real_conn, str(no_sales[0][0]))
    assert empty["has_sales"] is False and empty["segment"] is None and empty["purchases"] == []
