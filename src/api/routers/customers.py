"""Customer segmentation and behaviour endpoints router (Phase 6)."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from src.analytics.rfm import get_customer_detail, get_customer_segments, get_top_customers
from src.api.db import get_db
from src.api.schemas import CustomerDetailResponse, CustomerSegmentsResponse, TopCustomersResponse

router = APIRouter(prefix="/customers", tags=["Customers"])

AS_OF_DESCRIPTION = "RFM reference date (YYYY-MM-DD); defaults to the latest invoice date"


@router.get("/segments", response_model=CustomerSegmentsResponse)
def read_customer_segments(
    as_of: date | None = Query(default=None, description=AS_OF_DESCRIPTION),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return customer count and share per RFM segment, with the Recency degeneracy note."""
    return get_customer_segments(conn, as_of=as_of)


@router.get("/top", response_model=TopCustomersResponse)
def read_top_customers(
    limit: int = Query(default=10, ge=1, le=100, description="Maximum number of customers to return"),
    as_of: date | None = Query(default=None, description=AS_OF_DESCRIPTION),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return customers ranked by Monetary with their share of total revenue."""
    return get_top_customers(conn, limit=limit, as_of=as_of)


@router.get("/{customer_id}", response_model=CustomerDetailResponse)
def read_customer_detail(
    customer_id: str,
    as_of: date | None = Query(default=None, description=AS_OF_DESCRIPTION),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return one customer's RFM, segment and purchase history (404 if unknown)."""
    return get_customer_detail(conn, customer_id, as_of=as_of)
