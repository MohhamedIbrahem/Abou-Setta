"""Pydantic response schemas for Phase 5 FastAPI endpoints."""

from __future__ import annotations

from typing import Any, Literal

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
        description="Revenue growth (%) of the last 7 days of the selection vs the 7 days before. Null when the "
        "previous 7 days had no sales or fall outside the selection.",
    )
    wow_basis: dict[str, Any] | None = Field(
        default=None, description="The two 7-day windows and their revenue behind wow_growth."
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
    share_of_assigned_pct: float | None = Field(
        default=None, description="Share of the revenue that has a branch (null for Unassigned).")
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
    excluded_non_product_lines: int = 0
    excluded_non_product_sales: float = 0.0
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
    vendors_ledger_only: int = Field(
        default=0, description="Listed vendors with ledger entries but no purchase documents.")
    sort_by: Literal["purchases", "balance"] = "purchases"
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


# ---------------------------------------------------------------- Phase 8: forecasting


class DailySalesPoint(BaseModel):
    """One calendar day of sales history (0.0 on days without sales)."""

    date: str
    weekday: str
    orders: int
    revenue: float
    ma7: float | None = Field(default=None, description="7-day moving average; null until 7 days exist.")


class ForecastPoint(BaseModel):
    """One projected day in GET /forecast/sales."""

    date: str
    weekday: str
    predicted_revenue: float
    clamped_at_zero: bool


class TrendFit(BaseModel):
    """Linear regression of daily revenue on the day index."""

    slope_per_day: float
    intercept: float
    r2: float | None = None


class ModelEvaluation(BaseModel):
    """Hold-out evaluation: fit on all days before the last `holdout_days`, score on them."""

    holdout_days: int
    train_days: int | None = None
    mae: float | None = None
    baseline_mae: float | None = Field(default=None, description="MAE of predicting the training mean every day.")
    holdout_actual_total: float | None = None
    holdout_predicted_total: float | None = None


class ModelQuality(BaseModel):
    """How much the forecast can be trusted (it cannot, on this data)."""

    reliable: bool
    projection_usable: bool = Field(
        default=False, description="True only when the trend beats every simple baseline in the backtest.")
    backtest: dict[str, Any] | None = Field(
        default=None, description="Rolling-origin backtest: MAE per method, rank of the trend, best method.")
    basis: str
    history_days: int
    active_days: int
    zero_days: int
    zero_day_share_pct: float | None = None
    mean_daily_revenue_all_days: float | None = None
    mean_daily_revenue_active_days: float | None = None
    r2: float | None = None
    mae_last_7_days: float | None = None
    baseline_mae_last_7_days: float | None = None
    evaluation: ModelEvaluation
    statement: str


class SalesForecastResponse(BaseModel):
    """Response schema for GET /forecast/sales."""

    days: int
    history_start: str | None = None
    history_end: str | None = None
    history: list[DailySalesPoint]
    trend: TrendFit | None = None
    forecast: list[ForecastPoint]
    forecast_total: float | None = None
    model_quality: ModelQuality | None = None
    caveats: list[str]


class WeekdayItem(BaseModel):
    """One weekday row in GET /forecast/weekday-pattern."""

    weekday: str
    days_in_range: int
    active_days: int
    total_revenue: float
    mean_revenue_all_days: float | None = None
    mean_revenue_active_days: float | None = None
    max_day_revenue: float | None = None
    revenue_share_pct: float | None = None


class WeekdayPatternResponse(BaseModel):
    """Response schema for GET /forecast/weekday-pattern."""

    history_start: str | None = None
    history_end: str | None = None
    reliable: bool = False
    min_active_days_per_weekday: int | None = None
    basis: str
    equal_weekday_counts: bool
    highest_weekday: str | None = None
    lowest_weekday: str | None = None
    weekdays: list[WeekdayItem]
    caveats: list[str]


class RestockItem(BaseModel):
    """One catalog product with a name-matched demand estimate in GET /inventory/restock."""

    product_id: str
    product_name: str
    sku: str | None = None
    sales_lines: int
    units_sold: float
    first_sale: str
    last_sale: str
    avg_daily_units: float
    required_units: float
    on_hand_qty: float | None = None
    days_of_cover: float | None = None
    shortfall_units: float | None = None
    reorder_needed: bool | None = None


class RestockResponse(BaseModel):
    """Response schema for GET /inventory/restock."""

    cover_days: int
    history_days: int
    catalog_products: int
    products_with_balance: int | None = None
    products_with_demand_estimate: int
    coverage_pct: float | None = None
    total_on_hand_qty: float | None = None
    zero_stock_product_ids: list[str] | None = None
    low_stock_threshold_configured: bool | None = Field(
        default=None, description="False when lowStock is 0 on every product (never configured)."
    )
    products_needing_reorder: int
    products: list[RestockItem]
    caveats: list[str]


# ---------------------------------------------------------------- Phase 9: alerts


AlertType = Literal[
    "sales_anomaly", "large_discount", "below_cost_sale", "stock_depletion",
    "at_risk_customer", "vendor_balance", "revenue_concentration",
]
Severity = Literal["high", "medium", "low"]


class AlertItem(BaseModel):
    """One rule-based alert."""

    type: AlertType
    severity: Severity
    title: str
    message: str
    entity_id: str | None = None
    date: str | None = None
    value: float | None = None
    threshold: float | None = None


class AlertCheck(BaseModel):
    """Outcome of one alert rule, including rules that found nothing or cannot be computed."""

    type: AlertType
    status: Literal["alerts", "no_alerts", "not_computable"]
    alert_count: int
    explanation: str


class AnomalySummary(BaseModel):
    """Statistics behind the sales_anomaly rule."""

    days_evaluated: int
    mean_daily_revenue: float
    sd_daily_revenue: float
    sd_convention: str
    z_threshold: float
    note: str


class DiscountSummary(BaseModel):
    """Statistics behind the large_discount rule."""

    invoices: int
    invoices_with_discount: int
    total_discount: float
    ratio_basis: str
    ratio_threshold_pct: float
    invoices_above_threshold: int
    max_ratio_pct: float | None = None
    max_ratio_invoice: str | None = None


class AtRiskCustomers(BaseModel):
    """At-risk customer check (empty on this data, with the reason)."""

    customers: list[str]
    count: int
    rule: str
    explanation: str


class AlertsResponse(BaseModel):
    """Response schema for GET /alerts."""

    type: AlertType | None = None
    severity: Severity | None = None
    total_alerts: int
    counts_by_type: dict[str, int]
    counts_by_severity: dict[str, int]
    alerts: list[AlertItem]
    checks: list[AlertCheck]
    anomaly_summary: AnomalySummary
    discount_summary: DiscountSummary
    at_risk_customers: AtRiskCustomers
    caveats: list[str]


class RecommendationItem(BaseModel):
    """One recommendation with the measured evidence behind it."""

    id: str
    priority: Literal["high", "medium", "low"]
    area: str
    title: str
    detected: str | None = None
    why_it_matters: str | None = None
    evidence: dict[str, float | int | str | bool | None]
    action: str


class RecommendationsResponse(BaseModel):
    """Response schema for GET /recommendations."""

    count: int
    recommendations: list[RecommendationItem]
    caveats: list[str]


# ---------------------------------------------------------------- AI assistant


class AIStatus(BaseModel):
    """Whether the Gemini assistant is configured (the key itself is never returned)."""

    configured: bool
    model: str
    fallback_model: str | None = None


class Insight(BaseModel):
    """One proactive finding, computed from the data (no LLM)."""

    id: str
    area: str
    title: str
    detected: str
    why_it_matters: str
    evidence: dict[str, Any]
    action: str
    urgency: Literal["high", "medium", "low", "info"]
    confidence: Literal["high", "medium", "low", "insufficient"]
    kind: Literal["fact", "forecast", "gap"]


class InsightsResponse(BaseModel):
    as_of: str | None
    data_range: list[str] | None
    insights: list[Insight]


class InsightsSummaryRequest(BaseModel):
    lang: Literal["en", "ar"] = "en"


class InsightsSummaryResponse(BaseModel):
    summary: str
    as_of: str | None
    model: str
    lang: str


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)
    facts: str | None = Field(
        default=None, max_length=4000,
        description="For assistant messages: the 'facts' returned with that answer, sent back for follow-ups.")


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=60)


class ChatSource(BaseModel):
    tool: str
    label: str
    args: dict[str, Any]
    ok: bool


class ChatResponse(BaseModel):
    answer: str
    sources: list[ChatSource]
    artifacts: list[dict[str, Any]]
    model: str
    facts: str | None = Field(
        default=None, description="Compact data behind the answer. Send it back on this message for follow-ups.")
