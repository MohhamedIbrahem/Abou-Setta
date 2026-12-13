"""Sales forecasting and demand planning endpoints router (Phase 8)."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from src.analytics.forecast import get_restock_plan, get_sales_forecast, get_weekday_pattern
from src.api.db import get_db
from src.api.schemas import RestockResponse, SalesForecastResponse, WeekdayPatternResponse

router = APIRouter(tags=["Forecast"])


@router.get("/forecast/sales", response_model=SalesForecastResponse)
def read_sales_forecast(
    days: int = Query(default=14, ge=1, le=60, description="Days to project after the last sales date"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Daily history + 7-day MA, linear trend projection and an explicit (unreliable) model_quality block."""
    return get_sales_forecast(conn, days=days)


@router.get("/forecast/weekday-pattern", response_model=WeekdayPatternResponse)
def read_weekday_pattern(conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Mean and total revenue per weekday over every calendar day in the sales range."""
    return get_weekday_pattern(conn)


@router.get("/inventory/restock", response_model=RestockResponse)
def read_restock_plan(
    cover_days: int = Query(default=14, ge=1, le=365, description="Days of demand the stock should cover"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Reorder need for the catalog products that have name-matched sales (11 of 181)."""
    return get_restock_plan(conn, cover_days=cover_days)
