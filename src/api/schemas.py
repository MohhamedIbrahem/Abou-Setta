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


# ---------------------------------------------------------------- Phase 6: customers


class SegmentItem(BaseModel):
    """Single RFM segment row in GET /customers/segments."""

    segment: Literal["Champions", "Loyal", "Potential", "New", "At Risk"]
    customers: int
    share_pct: float | None = None
    revenue: float
    revenue_share_pct: float | None = None
    rule: str


class CustomerSegmentsResponse(BaseModel):
    """Response schema for GET /customers/segments."""

    as_of: str | None = None
    customers_total: int
    customers_with_sales: int
    customers_without_sales: int
    total_revenue: float
    recency_days_min: int | None = None
    recency_days_max: int | None = None
    frequency_min: int | None = None
    frequency_max: int | None = None
    repeat_purchase_rate_pct: float | None = None
    avg_invoices_per_customer: float | None = None
    segments: list[SegmentItem]
    recency_note: str | None = Field(
        default=None,
        description="Set when Recency cannot discriminate (nobody can be At Risk); explains why.",
    )
    caveats: list[str]


class TopCustomerItem(BaseModel):
    """Single ranked customer in GET /customers/top."""

    rank: int
    customer_key: str
    customer_name: str
    first_purchase: str
    last_purchase: str
    recency_days: int
    frequency: int
    monetary: float
    segment: str
    revenue_share_pct: float | None = None
    cumulative_share_pct: float | None = None


class TopCustomersResponse(BaseModel):
    """Response schema for GET /customers/top."""

    as_of: str | None = None
    limit: int
    customers_with_sales: int
    total_revenue: float
    top_customer_share_pct: float | None = None
    customers: list[TopCustomerItem]
    caveat: str


class CustomerPurchaseItem(BaseModel):
    """Single invoice in a customer's purchase history."""

    invoice_key: str
    invoice_number: str
    date: str
    store_key: str
    total: float
    amount_only: bool


class CustomerDetailResponse(BaseModel):
    """Response schema for GET /customers/{customer_id}."""

    customer_key: str
    customer_name: str
    branch: str | None = None
    as_of: str | None = None
    has_sales: bool
    recency_days: int | None = None
    frequency: int | None = None
    monetary: float | None = None
    first_purchase: str | None = None
    last_purchase: str | None = None
    segment: str | None = None
    account_balance: float | None = Field(
        default=None,
        description="Unavailable (null): the ledger store has no customer rows.",
    )
    purchases: list[CustomerPurchaseItem]
    caveats: list[str]


# ---------------------------------------------------------------- Phase 7: suppliers


class DataEntryLagSummary(BaseModel):
    """createdAt - invoiceDate in days. A data-entry delay, NOT procurement lead time."""

    documents: int
    zero_lag_documents: int
    mean_days: float | None = None
    median_days: float | None = None
    max_days: int | None = None


class ChannelSummary(BaseModel):
    """Per-channel purchase totals in GET /suppliers/ranking."""

    channel: Literal["supplier_purchase", "importer_invoice"]
    vendors: int
    line_count: int
    line_amount: float
    document_count: int | None = None
    document_total: float | None = None
    cancelled_documents_included: int | None = None
    cancelled_amount_included: float | None = None
    cost_verified: bool
    data_entry_lag: DataEntryLagSummary | None = None


class SupplierRankingItem(BaseModel):
    """Single ranked vendor in GET /suppliers/ranking."""

    rank: int
    supplier_id: str
    supplier_name: str
    supplier_type: str
    channel: str | None = None
    purchase_amount: float
    line_count: int
    document_count: int | None = None
    cancelled_document_count: int | None = None
    cancelled_amount: float | None = None
    mean_data_entry_lag_days: float | None = None
    ledger_entries: int | None = None
    ledger_balance: float | None = Field(
        default=None,
        description="Signed ledger sum: negative = payable to vendor, positive = receivable. Null if no ledger rows.",
    )
    balance_direction: Literal["payable", "receivable", "settled"] | None = None
    has_valid_phone: bool


class SupplierRankingResponse(BaseModel):
    """Response schema for GET /suppliers/ranking."""

    vendors_total: int
    vendors_with_transactions: int
    vendors_without_transactions: int
    channel_overlap_vendors: int
    valid_phone_count: int
    combined_line_amount: float
    combined_line_count: int
    ledger_parties: int | None = None
    ledger_payable_total: float | None = None
    ledger_receivable_total: float | None = None
    channels: list[ChannelSummary]
    vendors: list[SupplierRankingItem]
    caveats: list[str]


class PurchaseTrendPoint(BaseModel):
    """Single ISO-week bucket in GET /suppliers/purchase-trend."""

    period: str
    supplier_purchase_lines: int
    supplier_purchase_amount: float
    importer_invoice_lines: int
    importer_invoice_amount: float
    combined_lines: int
    combined_amount: float


class PurchaseTrendResponse(BaseModel):
    """Response schema for GET /suppliers/purchase-trend."""

    freq: Literal["week"]
    supplier_id: str | None = None
    total_supplier_purchase_amount: float
    total_importer_invoice_amount: float
    total_combined_amount: float
    points: list[PurchaseTrendPoint]
    caveats: list[str]


class SupplierDocumentItem(BaseModel):
    """Single purchase document of a vendor in GET /suppliers/{supplier_id}."""

    document_id: str
    document_number: str
    channel: Literal["supplier_purchase", "importer_invoice"]
    invoice_date: str | None = None
    created_date: str | None = None
    total: float
    cancelled: bool
    data_entry_lag_days: int | None = None


class LedgerEntryItem(BaseModel):
    """Single ledger row of a vendor in GET /suppliers/{supplier_id}."""

    date: str | None = None
    party_type: str
    kind: str
    source: str
    amount: float
    treasury_effect: float | None = None


class SupplierDetailResponse(BaseModel):
    """Response schema for GET /suppliers/{supplier_id}."""

    supplier_id: str
    supplier_name: str
    supplier_type: str
    has_valid_phone: bool
    channel: str | None = None
    purchase_amount: float
    line_count: int
    document_count: int | None = None
    data_entry_lag: DataEntryLagSummary | None = None
    ledger_balance: float | None = None
    balance_direction: Literal["payable", "receivable", "settled"] | None = None
    documents: list[SupplierDocumentItem] | None = None
    ledger_entries: list[LedgerEntryItem] | None = None
    caveats: list[str]
