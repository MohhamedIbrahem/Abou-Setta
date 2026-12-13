"""Sales reporting endpoints router."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from src.analytics.kpis import get_sales_by_branch, get_sales_trend, get_top_products
from src.api.db import get_db
from src.api.schemas import SalesByBranchResponse, SalesTrendResponse, TopProductsResponse

router = APIRouter(prefix="/sales", tags=["Sales"])


@router.get("/trend", response_model=SalesTrendResponse)
def read_sales_trend(
    freq: Literal["day", "week"] = Query(default="day", description="Aggregation frequency: day or week"),
    start_date: date | None = Query(default=None, description="Inclusive start date (YYYY-MM-DD)"),
    end_date: date | None = Query(default=None, description="Inclusive end date (YYYY-MM-DD)"),
    branch_id: str | None = Query(default=None, description="Dim_Store store_key"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return daily or ISO-weekly invoice-grain sales trend."""
    return get_sales_trend(conn, freq=freq, start_date=start_date, end_date=end_date, branch_id=branch_id)


@router.get("/by-branch", response_model=SalesByBranchResponse)
def read_sales_by_branch(
    start_date: date | None = Query(default=None, description="Inclusive start date (YYYY-MM-DD)"),
    end_date: date | None = Query(default=None, description="Inclusive end date (YYYY-MM-DD)"),
    branch_id: str | None = Query(default=None, description="Dim_Store store_key"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return invoice-grain sales split by branch, including Unassigned."""
    return get_sales_by_branch(conn, start_date=start_date, end_date=end_date, branch_id=branch_id)


@router.get("/top-products", response_model=TopProductsResponse)
def read_top_products(
    limit: int = Query(default=10, ge=1, le=100, description="Maximum number of top products to return"),
    start_date: date | None = Query(default=None, description="Inclusive start date (YYYY-MM-DD)"),
    end_date: date | None = Query(default=None, description="Inclusive end date (YYYY-MM-DD)"),
    branch_id: str | None = Query(default=None, description="Dim_Store store_key"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return top selling manual item names from Fact_Sales with catalog-match flag."""
    return get_top_products(conn, limit=limit, start_date=start_date, end_date=end_date, branch_id=branch_id)
