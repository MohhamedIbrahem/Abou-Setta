"""Supplier and importer performance endpoints router (Phase 7)."""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query

from src.analytics.suppliers import get_purchase_trend, get_supplier_detail, get_supplier_ranking
from src.api.db import get_db
from src.api.schemas import PurchaseTrendResponse, SupplierDetailResponse, SupplierRankingResponse

router = APIRouter(prefix="/suppliers", tags=["Suppliers"])


@router.get("/ranking", response_model=SupplierRankingResponse)
def read_supplier_ranking(
    include_inactive: bool = Query(
        default=False, description="Also list vendors with neither purchases nor ledger entries"),
    sort_by: Literal["purchases", "balance"] = Query(
        default="purchases", description="Rank by purchase amount or by absolute ledger balance"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Rank vendors by purchase volume (or ledger balance) with document count, ledger balance and channel.
    Vendors that only have ledger entries are included by default."""
    return get_supplier_ranking(conn, include_inactive=include_inactive, sort_by=sort_by)


@router.get("/purchase-trend", response_model=PurchaseTrendResponse)
def read_purchase_trend(
    supplier_id: str | None = Query(default=None, description="Optional Dim_Supplier supplier_key filter"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return ISO-weekly purchase amounts split by source channel."""
    return get_purchase_trend(conn, supplier_id=supplier_id)


@router.get("/{supplier_id}", response_model=SupplierDetailResponse)
def read_supplier_detail(
    supplier_id: str,
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Return one vendor's purchases, ledger balance and data_entry_lag_days (404 if unknown)."""
    return get_supplier_detail(conn, supplier_id)
