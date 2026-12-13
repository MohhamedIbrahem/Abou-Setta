"""KPI endpoints router."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from src.analytics.kpis import get_kpi_summary
from src.api.db import get_db
from src.api.schemas import KPISummaryResponse

router = APIRouter(prefix="/kpis", tags=["KPIs"])


@router.get("/summary", response_model=KPISummaryResponse)
def read_kpi_summary(
    start_date: date | None = Query(default=None, description="Inclusive start date (YYYY-MM-DD)"),
    end_date: date | None = Query(default=None, description="Inclusive end date (YYYY-MM-DD)"),
    branch_id: str | None = Query(default=None, description="Dim_Store store_key (e.g. BR-... or UNKNOWN)"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return invoice-grain summary KPIs alongside explicit data caveats."""
    return get_kpi_summary(conn, start_date=start_date, end_date=end_date, branch_id=branch_id)
