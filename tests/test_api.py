"""FastAPI TestClient tests for Phase 5 reporting endpoints."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.analytics.kpis import get_kpi_summary
from src.api.db import DEFAULT_DB_PATH, get_db_path, open_readonly_connection
from src.api.main import app
from src.api.schemas import (
    HealthResponse,
    KPISummaryResponse,
    SalesByBranchResponse,
    SalesTrendResponse,
    TopProductsResponse,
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
