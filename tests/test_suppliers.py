"""Tests for Phase 7 supplier and importer performance analytics (verified anchors)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

import pytest

from src.analytics.suppliers import (
    SupplierNotFoundError,
    get_purchase_trend,
    get_supplier_detail,
    get_supplier_ranking,
)
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection


@pytest.fixture(scope="module")
def conn() -> Iterator[sqlite3.Connection]:
    connection = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture(scope="module")
def ranking(conn: sqlite3.Connection) -> dict:
    return get_supplier_ranking(conn)


def _channel(ranking: dict, name: str) -> dict:
    return next(c for c in ranking["channels"] if c["channel"] == name)


def test_vendor_population_anchors(ranking: dict) -> None:
    assert ranking["vendors_total"] == 106
    assert _channel(ranking, "supplier_purchase")["vendors"] == 18
    assert _channel(ranking, "importer_invoice")["vendors"] == 42
    assert ranking["channel_overlap_vendors"] == 0
    assert ranking["vendors_with_transactions"] == 60
    assert ranking["vendors_without_transactions"] == 46
    # Default list: 60 vendors with documents + 44 with only ledger entries (some of the largest balances).
    assert ranking["vendors_ledger_only"] == 44
    assert len(ranking["vendors"]) == 104
    assert ranking["valid_phone_count"] == 15


def test_channel_totals_are_reported_separately(ranking: dict) -> None:
    sp = _channel(ranking, "supplier_purchase")
    assert sp["line_count"] == 242
    assert sp["line_amount"] == pytest.approx(1074642.62, abs=0.01)
    assert sp["document_count"] == 72
    assert sp["document_total"] == pytest.approx(1074642.62, abs=0.01)
    assert sp["cancelled_documents_included"] == 2
    assert sp["cancelled_amount_included"] == pytest.approx(11775.00, abs=0.01)
    assert sp["cost_verified"] is True

    imp = _channel(ranking, "importer_invoice")
    assert imp["line_count"] == 1401
    assert imp["line_amount"] == pytest.approx(1197733.43, abs=0.01)
    assert imp["document_count"] == 219
    assert imp["document_total"] == pytest.approx(1190968.43, abs=0.01)
    assert imp["cost_verified"] is False

    assert ranking["combined_line_count"] == 1643 == 242 + 1401
    assert ranking["combined_line_amount"] == pytest.approx(1074642.62 + 1197733.43, abs=0.01)


def test_fact_purchases_row_count(conn: sqlite3.Connection) -> None:
    rows = dict(conn.execute("SELECT source, COUNT(*) FROM Fact_Purchases GROUP BY source").fetchall())
    assert rows == {"supplier_purchase": 242, "importer_invoice": 1401}


def test_data_entry_lag_is_labelled_and_matches_measurement(ranking: dict) -> None:
    sp_lag = _channel(ranking, "supplier_purchase")["data_entry_lag"]
    assert sp_lag["documents"] == 72
    assert sp_lag["zero_lag_documents"] == 44
    assert sp_lag["mean_days"] == pytest.approx(1.93, abs=0.005)

    imp_lag = _channel(ranking, "importer_invoice")["data_entry_lag"]
    assert imp_lag["documents"] == 219
    assert imp_lag["zero_lag_documents"] == 186
    assert imp_lag["mean_days"] == pytest.approx(0.86, abs=0.005)

    assert all("lead_time" not in v for v in ranking["vendors"])
    assert any("lead time is unavailable" in c for c in ranking["caveats"])


def test_ranking_order_and_ledger(ranking: dict) -> None:
    amounts = [v["purchase_amount"] for v in ranking["vendors"]]
    assert amounts == sorted(amounts, reverse=True)
    assert [v["rank"] for v in ranking["vendors"]] == list(range(1, 105))
    assert sum(v["document_count"] for v in ranking["vendors"]) == 72 + 219
    # Ledger: 302 rows across 94 distinct partyIds (96 partyType/partyId pairs).
    assert ranking["ledger_parties"] == 94
    for v in ranking["vendors"]:
        if v["ledger_entries"] == 0:
            assert v["ledger_balance"] is None and v["balance_direction"] is None
        else:
            assert v["ledger_balance"] is not None
    assert any("not reconciled" in c for c in ranking["caveats"])


def test_include_inactive_lists_every_vendor(conn: sqlite3.Connection) -> None:
    full = get_supplier_ranking(conn, include_inactive=True)
    assert len(full["vendors"]) == 106
    inactive = [v for v in full["vendors"] if v["channel"] is None]
    assert len(inactive) == 46
    assert all(v["purchase_amount"] == 0.0 and v["document_count"] == 0 for v in inactive)


def test_purchase_trend_split_by_channel(conn: sqlite3.Connection) -> None:
    trend = get_purchase_trend(conn)
    assert trend["total_supplier_purchase_amount"] == pytest.approx(1074642.62, abs=0.01)
    assert trend["total_importer_invoice_amount"] == pytest.approx(1197733.43, abs=0.01)
    assert trend["total_combined_amount"] == pytest.approx(2272376.05, abs=0.01)
    assert sum(p["supplier_purchase_lines"] for p in trend["points"]) == 242
    assert sum(p["importer_invoice_lines"] for p in trend["points"]) == 1401
    for p in trend["points"]:
        assert p["combined_amount"] == pytest.approx(p["supplier_purchase_amount"] + p["importer_invoice_amount"])


def test_supplier_detail_and_404(conn: sqlite3.Connection, ranking: dict) -> None:
    top = ranking["vendors"][0]
    detail = get_supplier_detail(conn, top["supplier_id"])
    assert detail["purchase_amount"] == pytest.approx(top["purchase_amount"], abs=0.01)
    assert detail["document_count"] == top["document_count"] == len(detail["documents"])
    assert detail["ledger_balance"] == top["ledger_balance"]
    assert all("data_entry_lag_days" in d for d in detail["documents"])

    vendor_trend = get_purchase_trend(conn, supplier_id=top["supplier_id"])
    assert vendor_trend["total_combined_amount"] == pytest.approx(top["purchase_amount"], abs=0.01)

    with pytest.raises(SupplierNotFoundError):
        get_supplier_detail(conn, "SUP-DOES-NOT-EXIST")
    with pytest.raises(SupplierNotFoundError):
        get_purchase_trend(conn, supplier_id="SUP-DOES-NOT-EXIST")
