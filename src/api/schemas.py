"""Pydantic response schemas for Phase 5 FastAPI endpoints."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response schema for GET /health."""

    status: str
    database_present: bool
    tables: list[str]
    row_counts: dict[str, int]


class KPISummaryResponse(BaseModel):
    """Response schema for GET /kpis/summary."""

    start_date: str | None = None
    end_date: str | None = None
    branch_id: str | None = None
    revenue: float
    orders: int
    aov: float | None = None
    return_rate: float | None = Field(
        default=None,
        description="Customer return rate as a percentage (0.0 when no qualifying customer returns are recorded).",
    )
    importer_refunds_excluded: float | None = Field(
        default=None,
        description="Total returnedValue of importer refunds excluded from customer return_rate.",
    )
    net_after_expenses: float | None = None
    wow_growth: float | None = Field(
        default=None,
        description="Week-over-week revenue growth percentage comparing last two ISO weeks with sales.",
    )
    gross_profit: float | None = Field(
        default=None,
        description="Unavailable (null): all invoice items have costPrice=0 and no productId.",
    )
    conversion_rate: float | None = Field(
        default=None,
        description="Unavailable (null): no store visit or traffic data in backup.",
    )
    data_caveats: list[str]


class TrendPoint(BaseModel):
    """Single day or ISO-week bucket in GET /sales/trend."""

    period: str
    orders: int
    revenue: float
    aov: float | None = None


class SalesTrendResponse(BaseModel):
    """Response schema for GET /sales/trend."""

    freq: Literal["day", "week"]
    start_date: str | None = None
    end_date: str | None = None
    branch_id: str | None = None
    total_orders: int
    total_revenue: float
    points: list[TrendPoint]


class BranchSalesItem(BaseModel):
    """Single branch breakdown row in GET /sales/by-branch."""

    branch_id: str
    branch_name: str
    orders: int
    revenue: float
    aov: float | None = None
    revenue_share_pct: float
    is_unassigned: bool


class SalesByBranchResponse(BaseModel):
    """Response schema for GET /sales/by-branch."""

    start_date: str | None = None
    end_date: str | None = None
    branch_id: str | None = None
    total_orders: int
    total_revenue: float
    unassigned_orders: int
    unassigned_revenue: float
    unassigned_share_pct: float | None = None
    branches: list[BranchSalesItem]
    caveat: str


class TopProductItem(BaseModel):
    """Single manual product row in GET /sales/top-products."""

    product_key: str
    product_name: str
    source: str
    catalog_match: bool
    line_count: int
    total_quantity: float
    gross_sales: float


class TopProductsResponse(BaseModel):
    """Response schema for GET /sales/top-products."""

    limit: int
    start_date: str | None = None
    end_date: str | None = None
    branch_id: str | None = None
    catalog_coverage_pct: float | None = None
    excluded_amount_only_sales: float
    products: list[TopProductItem]
    caveat: str
