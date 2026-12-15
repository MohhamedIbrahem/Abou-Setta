"""FastAPI TestClient tests for Phase 5 reporting endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.analytics.kpis import get_kpi_summary
from src.api.db import DEFAULT_DB_PATH, get_db_path, open_readonly_connection
from src.api.main import app
from src.api.schemas import (
    AlertsResponse,
    CustomerDetailResponse,
    CustomerSegmentsResponse,
    HealthResponse,
    KPISummaryResponse,
    PurchaseTrendResponse,
    RecommendationsResponse,
    RestockResponse,
    SalesByBranchResponse,
    SalesForecastResponse,
    SalesTrendResponse,
    SupplierDetailResponse,
    SupplierRankingResponse,
    TopCustomersResponse,
    TopProductsResponse,
    WeekdayPatternResponse,
)

client = TestClient(app)


def test_health_endpoint_reports_database_and_row_counts() -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    payload = HealthResponse.model_validate(resp.json())
    assert payload.status == "ok"
    assert payload.database_present is True
    assert "Fact_Sales_Invoice" in payload.tables
    assert payload.row_counts["Fact_Sales_Invoice"] == 171
    assert payload.row_counts["Fact_Sales"] == 590


def test_health_endpoint_handles_missing_database_without_crashing(tmp_path: Path) -> None:
    missing_db = tmp_path / "does_not_exist.db"
    app.dependency_overrides[get_db_path] = lambda: missing_db
    try:
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        payload = HealthResponse.model_validate(health_resp.json())
        assert payload.database_present is False
        assert payload.tables == []
        assert payload.row_counts == {}

        kpi_resp = client.get("/kpis/summary")
        assert kpi_resp.status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_kpis_summary_matches_analytics_and_verified_revenue() -> None:
    resp = client.get("/kpis/summary")
    assert resp.status_code == 200
    data = resp.json()
    parsed = KPISummaryResponse.model_validate(data)

    assert parsed.revenue == pytest.approx(266482.00, abs=0.01)
    assert parsed.revenue != pytest.approx(1463000.43, abs=1.0)
    assert parsed.revenue != pytest.approx(270556.00, abs=0.01)
    assert parsed.orders == 171
    assert parsed.aov == pytest.approx(1558.37, abs=0.01)
    assert parsed.return_rate == 0.0
    assert parsed.return_rate != pytest.approx(0.4128, abs=0.001)
    assert parsed.importer_refunds_excluded == pytest.approx(1100.00, abs=0.01)
    assert parsed.net_after_expenses == pytest.approx(176037.00, abs=0.01)
    assert parsed.gross_profit is None
    assert parsed.conversion_rate is None
    assert len(parsed.data_caveats) > 0

    conn = open_readonly_connection(DEFAULT_DB_PATH)
    try:
        expected = get_kpi_summary(conn)
    finally:
        conn.close()
    assert data == expected


@pytest.mark.parametrize("freq", ["day", "week"])
def test_sales_trend_returns_200_and_matches_schema(freq: str) -> None:
    resp = client.get("/sales/trend", params={"freq": freq})
    assert resp.status_code == 200
    parsed = SalesTrendResponse.model_validate(resp.json())
    assert parsed.freq == freq
    assert parsed.total_orders == 171
    assert parsed.total_revenue == pytest.approx(266482.00, abs=0.01)


def test_sales_by_branch_returns_200_and_includes_unassigned() -> None:
    resp = client.get("/sales/by-branch")
    assert resp.status_code == 200
    parsed = SalesByBranchResponse.model_validate(resp.json())
    assert parsed.total_orders == 171
    assert parsed.total_revenue == pytest.approx(266482.00, abs=0.01)
    assert parsed.unassigned_orders == 27
    assert parsed.unassigned_revenue == pytest.approx(105895.00, abs=0.01)
    assert any(b.branch_id == "UNKNOWN" and b.is_unassigned for b in parsed.branches)


def test_sales_top_products_returns_200_and_matches_schema() -> None:
    resp = client.get("/sales/top-products", params={"limit": 10})
    assert resp.status_code == 200
    parsed = TopProductsResponse.model_validate(resp.json())
    assert len(parsed.products) == 10
    assert parsed.catalog_coverage_pct == pytest.approx(12.7, abs=0.1)
    assert parsed.excluded_amount_only_sales == pytest.approx(102570.00, abs=0.01)


def test_top_reps_endpoint_is_not_exposed() -> None:
    resp = client.get("/sales/top-reps")
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "path",
    [
        "/kpis/summary",
        "/sales/trend",
        "/sales/by-branch",
        "/sales/top-products",
    ],
)
def test_error_responses_for_unknown_branch_malformed_date_and_reversed_range(path: str) -> None:
    unknown_branch = client.get(path, params={"branch_id": "BR-DOES-NOT-EXIST"})
    assert unknown_branch.status_code == 404

    malformed_date = client.get(path, params={"start_date": "2026-99-99"})
    assert malformed_date.status_code == 422

    reversed_range = client.get(path, params={"start_date": "2026-12-01", "end_date": "2026-11-01"})
    assert reversed_range.status_code == 422


# ---------------------------------------------------------------- Phase 6 / 7 endpoints


def test_customer_segments_endpoint() -> None:
    resp = client.get("/customers/segments")
    assert resp.status_code == 200
    parsed = CustomerSegmentsResponse.model_validate(resp.json())
    assert parsed.customers_with_sales == 43
    assert {s.segment: s.customers for s in parsed.segments}["At Risk"] == 0
    assert parsed.recency_note is not None


def test_customer_top_endpoint() -> None:
    resp = client.get("/customers/top", params={"limit": 5})
    assert resp.status_code == 200
    parsed = TopCustomersResponse.model_validate(resp.json())
    assert len(parsed.customers) == 5
    assert parsed.top_customer_share_pct == pytest.approx(59.9, abs=0.05)
    assert client.get("/customers/top", params={"limit": 0}).status_code == 422


def test_customer_detail_endpoint_and_404() -> None:
    resp = client.get("/customers/CUS-1793648978153-3cigh")
    assert resp.status_code == 200
    parsed = CustomerDetailResponse.model_validate(resp.json())
    assert parsed.frequency == 52
    assert parsed.account_balance is None
    assert client.get("/customers/CUS-DOES-NOT-EXIST").status_code == 404


def test_supplier_ranking_endpoint() -> None:
    resp = client.get("/suppliers/ranking")
    assert resp.status_code == 200
    parsed = SupplierRankingResponse.model_validate(resp.json())
    assert parsed.vendors_with_transactions == 60
    assert len(parsed.vendors) == 104
    by_balance = client.get("/suppliers/ranking", params={"sort_by": "balance"}).json()["vendors"]
    assert [v["ledger_balance"] for v in by_balance[:3]] == [-401349.0, -401130.0, -329786.0]
    assert client.get("/suppliers/ranking", params={"sort_by": "nope"}).status_code == 422


def test_supplier_purchase_trend_endpoint() -> None:
    resp = client.get("/suppliers/purchase-trend")
    assert resp.status_code == 200
    parsed = PurchaseTrendResponse.model_validate(resp.json())
    assert parsed.total_combined_amount == pytest.approx(2272376.05, abs=0.01)
    assert client.get("/suppliers/purchase-trend", params={"supplier_id": "SUP-NOPE"}).status_code == 404


def test_supplier_detail_endpoint_and_404() -> None:
    top_id = client.get("/suppliers/ranking").json()["vendors"][0]["supplier_id"]
    resp = client.get(f"/suppliers/{top_id}")
    assert resp.status_code == 200
    parsed = SupplierDetailResponse.model_validate(resp.json())
    assert parsed.supplier_id == top_id
    assert parsed.data_entry_lag is not None
    assert client.get("/suppliers/SUP-DOES-NOT-EXIST").status_code == 404


@pytest.mark.parametrize(
    "path",
    ["/customers/segments", "/customers/top", "/suppliers/ranking", "/suppliers/purchase-trend"],
)
def test_phase67_endpoints_return_503_without_database(path: str, tmp_path: Path) -> None:
    app.dependency_overrides[get_db_path] = lambda: tmp_path / "missing.db"
    try:
        assert client.get(path).status_code == 503
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------- Phase 8 / 9 endpoints


def test_forecast_sales_endpoint() -> None:
    resp = client.get("/forecast/sales", params={"days": 14})
    assert resp.status_code == 200
    parsed = SalesForecastResponse.model_validate(resp.json())
    assert len(parsed.forecast) == 14
    assert len(parsed.history) == 70
    assert all(p.predicted_revenue >= 0 for p in parsed.forecast)
    assert parsed.model_quality is not None and parsed.model_quality.reliable is False
    assert parsed.model_quality.active_days == 26


@pytest.mark.parametrize("days", [0, -3, 61, "abc"])
def test_forecast_sales_rejects_bad_days(days: object) -> None:
    assert client.get("/forecast/sales", params={"days": days}).status_code == 422


def test_weekday_pattern_endpoint() -> None:
    resp = client.get("/forecast/weekday-pattern")
    assert resp.status_code == 200
    parsed = WeekdayPatternResponse.model_validate(resp.json())
    assert len(parsed.weekdays) == 7
    assert parsed.highest_weekday == "Monday"


def test_inventory_restock_endpoint() -> None:
    resp = client.get("/inventory/restock")
    assert resp.status_code == 200
    parsed = RestockResponse.model_validate(resp.json())
    assert parsed.cover_days == 14
    assert parsed.products_with_demand_estimate == 11
    assert parsed.low_stock_threshold_configured is False
    assert client.get("/inventory/restock", params={"cover_days": 30}).json()["cover_days"] == 30


@pytest.mark.parametrize("cover_days", [0, -1, 366, "x"])
def test_inventory_restock_rejects_bad_cover_days(cover_days: object) -> None:
    assert client.get("/inventory/restock", params={"cover_days": cover_days}).status_code == 422


def test_alerts_endpoint_and_filters() -> None:
    resp = client.get("/alerts")
    assert resp.status_code == 200
    parsed = AlertsResponse.model_validate(resp.json())
    assert parsed.counts_by_type["sales_anomaly"] == 4
    assert parsed.at_risk_customers.customers == []

    filtered = AlertsResponse.model_validate(
        client.get("/alerts", params={"type": "revenue_concentration", "severity": "high"}).json()
    )
    assert filtered.total_alerts == 1
    assert client.get("/alerts", params={"type": "bogus"}).status_code == 422
    assert client.get("/alerts", params={"severity": "critical"}).status_code == 422


def test_recommendations_endpoint() -> None:
    resp = client.get("/recommendations")
    assert resp.status_code == 200
    parsed = RecommendationsResponse.model_validate(resp.json())
    assert parsed.count == len(parsed.recommendations)
    assert 5 <= parsed.count <= 7


@pytest.mark.parametrize(
    "path",
    ["/forecast/sales", "/forecast/weekday-pattern", "/inventory/restock", "/alerts", "/recommendations"],
)
def test_phase89_endpoints_return_503_without_database(path: str, tmp_path: Path) -> None:
    app.dependency_overrides[get_db_path] = lambda: tmp_path / "missing.db"
    try:
        assert client.get(path).status_code == 503
    finally:
        app.dependency_overrides.clear()
