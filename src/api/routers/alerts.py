"""Alerts and recommendations endpoints router (Phase 9)."""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from src.analytics.alerts import get_alerts, get_recommendations
from src.api.db import get_db
from src.api.schemas import AlertsResponse, AlertType, RecommendationsResponse, Severity

router = APIRouter(tags=["Alerts"])


@router.get("/alerts", response_model=AlertsResponse)
def read_alerts(
    type: AlertType | None = Query(default=None, description="Filter by alert type"),  # noqa: A002
    severity: Severity | None = Query(default=None, description="Filter by severity"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict[str, Any]:
    """Rule-based alerts plus the status of every rule (incl. empty and not-computable checks)."""
    return get_alerts(conn, type=type, severity=severity)


@router.get("/recommendations", response_model=RecommendationsResponse)
def read_recommendations(conn: sqlite3.Connection = Depends(get_db)) -> dict[str, Any]:
    """Recommendations, each with the measured evidence behind it."""
    return get_recommendations(conn)
