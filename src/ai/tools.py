"""Read-only tools the assistant can call. Each wraps an existing analytics function; none writes anything.

Gemini decides which tool answers a question; the tool computes the numbers from the warehouse. Results are
trimmed so they fit the model's context, and `artifacts_for` turns them into tables and charts for the UI,
built from the tool output (never from model text), so every displayed number is a computed one.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.ai.insights import (
    compare_periods,
    compute_insights,
    customer_behavior,
    item_demand_trend,
    month_over_month,
    sales_date_range,
)
from src.analytics import alerts, forecast, kpis, rfm, suppliers
from src.clean import normalize_arabic

DATE = {"type": "string", "description": "ISO date YYYY-MM-DD"}
BRANCH = {"type": "string", "description": "Branch id from list_branches; 'UNKNOWN' = invoices with no branch"}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., Any]
    label: str


def _obj(props: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props or {}, "required": required or []}


def _limit(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
    return rows[: max(1, min(int(n), 50))]


# ---------------------------------------------------------------- tool functions


def data_coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    first, last = sales_date_range(conn)
    return {
        "sales_date_range": [first, last],
        "sales_invoices": conn.execute("SELECT COUNT(*) FROM Fact_Sales_Invoice").fetchone()[0],
        "customers": conn.execute("SELECT COUNT(*) FROM Dim_Customer").fetchone()[0],
        "suppliers": conn.execute("SELECT COUNT(*) FROM Dim_Supplier").fetchone()[0],
        "not_available": {
            "gross_profit_and_margins": "invoice lines have no cost price",
            "expense_trends": "expenses have no business date",
            "conversion_rate": "no visit or traffic data",
            "sales_rep_performance": "the sales rep is not recorded on invoices",
            "product_categories": "no categories are defined",
            "supplier_lead_time": "only the gap between document date and entry date exists",
            "online_vs_store": "no channel field",
        },
        "notes": [
            "Sales = non-cancelled customer invoices only; purchase (importer/supplier) invoices are excluded.",
            "Invoice lines are typed by hand: items are grouped by name, and only ~12.7% match the product catalog.",
            "About 40% of sales invoices have no branch (branch id 'UNKNOWN').",
            "OPEN QUESTION for the owner: importer invoices are treated as purchases, but their payments look like "
            "money coming in; if they are wholesale sales, revenue is understated (see recommendation R0).",
            "One customer account holds almost all invoices before December 2026; it may be a shared or back-filled "
            "account, so customer concentration should be read with care.",
            "Stock on hand is overstated: sales never reduce stock in the system.",
            "Amounts are Egyptian pounds (EGP).",
        ],
    }


def list_branches(conn: sqlite3.Connection) -> dict[str, Any]:
    b = kpis.get_sales_by_branch(conn)
    return {"branches": [{"branch_id": r["branch_id"], "branch_name": r["branch_name"]} for r in b["branches"]]}


def kpi_summary(conn: sqlite3.Connection, start_date: str | None = None, end_date: str | None = None,
                branch_id: str | None = None) -> dict[str, Any]:
    return kpis.get_kpi_summary(conn, start_date=start_date, end_date=end_date, branch_id=branch_id)


def periods(conn: sqlite3.Connection, current_start: str, current_end: str, previous_start: str,
            previous_end: str, branch_id: str | None = None) -> dict[str, Any]:
    return compare_periods(conn, current_start, current_end, previous_start, previous_end, branch_id)


def this_vs_last_month(conn: sqlite3.Connection, branch_id: str | None = None) -> dict[str, Any]:
    return month_over_month(conn, branch_id)


def sales_trend(conn: sqlite3.Connection, freq: str = "week", start_date: str | None = None,
                end_date: str | None = None, branch_id: str | None = None) -> dict[str, Any]:
    return kpis.get_sales_trend(conn, freq=freq if freq in ("day", "week") else "week",
                                start_date=start_date, end_date=end_date, branch_id=branch_id)


def sales_by_branch(conn: sqlite3.Connection, start_date: str | None = None,
                    end_date: str | None = None) -> dict[str, Any]:
    return kpis.get_sales_by_branch(conn, start_date=start_date, end_date=end_date)


def items(conn: sqlite3.Connection, order: str = "top", limit: int = 10, start_date: str | None = None,
          end_date: str | None = None, branch_id: str | None = None) -> dict[str, Any]:
    r = kpis.get_top_products(conn, limit=1000, start_date=start_date, end_date=end_date, branch_id=branch_id)
    rows = r["products"] if order != "bottom" else list(reversed(r["products"]))
    keep = ("product_name", "catalog_match", "line_count", "total_quantity", "gross_sales")
    return {"order": order, "items_total": len(r["products"]), "catalog_coverage_pct": r["catalog_coverage_pct"],
            "items": [{k: p[k] for k in keep} for p in _limit(rows, limit)], "caveat": r["caveat"]}


def demand_trend(conn: sqlite3.Connection, days: int = 14) -> dict[str, Any]:
    return item_demand_trend(conn, days=max(3, min(int(days), 35)))


def segments(conn: sqlite3.Connection, members_per_segment: int = 10) -> dict[str, Any]:
    """Segment counts plus the names of the customers in each segment (largest spend first)."""
    out = rfm.get_customer_segments(conn)
    n = max(1, min(int(members_per_segment), 50))
    by_seg: dict[str, list[dict[str, Any]]] = {}
    for c in sorted(rfm.compute_rfm(conn)["customers"], key=lambda c: -c["monetary"]):
        by_seg.setdefault(c["segment"], []).append(
            {"customer_name": c["customer_name"], "frequency": c["frequency"], "monetary": c["monetary"]})
    out["members"] = {seg: rows[:n] for seg, rows in by_seg.items()}
    return out


def top_customers(conn: sqlite3.Connection, limit: int = 10) -> dict[str, Any]:
    return rfm.get_top_customers(conn, limit=max(1, min(int(limit), 50)))


def find_customer(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    q = normalize_arabic(name).lower()
    rows = conn.execute("SELECT customer_key, customer_name FROM Dim_Customer").fetchall()
    hits = [{"customer_key": k, "customer_name": n} for k, n in rows if q and q in normalize_arabic(n).lower()]
    return {"query": name, "matches": hits[:10]}


def customer_detail(conn: sqlite3.Connection, customer_id: str) -> dict[str, Any]:
    d = rfm.get_customer_detail(conn, customer_id)
    d["purchases"] = d["purchases"][-20:]
    return d


def behavior(conn: sqlite3.Connection) -> dict[str, Any]:
    return customer_behavior(conn)


def supplier_ranking(conn: sqlite3.Connection, limit: int = 10, sort_by: str = "purchases") -> dict[str, Any]:
    r = suppliers.get_supplier_ranking(conn, sort_by=sort_by if sort_by in ("purchases", "balance") else "purchases")
    return {k: v for k, v in r.items() if k not in ("vendors", "channels")} | {"vendors": _limit(r["vendors"], limit)}


def find_supplier(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    q = normalize_arabic(name).lower()
    rows = conn.execute("SELECT supplier_key, supplier_name FROM Dim_Supplier").fetchall()
    hits = [{"supplier_id": k, "supplier_name": n} for k, n in rows if q and q in normalize_arabic(n).lower()]
    return {"query": name, "matches": hits[:10]}


def supplier_detail(conn: sqlite3.Connection, supplier_id: str) -> dict[str, Any]:
    d = suppliers.get_supplier_detail(conn, supplier_id)
    d["documents"] = d["documents"][:20]
    return d


def purchase_trend(conn: sqlite3.Connection) -> dict[str, Any]:
    return suppliers.get_purchase_trend(conn)


def sales_forecast(conn: sqlite3.Connection, days: int = 14) -> dict[str, Any]:
    r = forecast.get_sales_forecast(conn, days=max(1, min(int(days), 60)))
    r["history"] = r["history"][-14:]
    return r


def weekday_pattern(conn: sqlite3.Connection) -> dict[str, Any]:
    return forecast.get_weekday_pattern(conn)


def restock(conn: sqlite3.Connection, cover_days: int = 14) -> dict[str, Any]:
    return forecast.get_restock_plan(conn, cover_days=max(1, min(int(cover_days), 365)))


def alert_list(conn: sqlite3.Connection, type: str | None = None, severity: str | None = None) -> dict[str, Any]:  # noqa: A002
    r = alerts.get_alerts(conn, type=type, severity=severity)
    return {k: r[k] for k in ("total_alerts", "counts_by_type", "counts_by_severity", "checks")} | {
        "alerts": r["alerts"][:25]}


def recommendations(conn: sqlite3.Connection) -> dict[str, Any]:
    return alerts.get_recommendations(conn)


def insights(conn: sqlite3.Connection) -> dict[str, Any]:
    return compute_insights(conn)


TOOLS: dict[str, Tool] = {t.name: t for t in [
    Tool("get_data_coverage", "Date range of the data, record counts, and which metrics are NOT available. "
         "Call this when unsure whether the data can answer a question.", _obj(), data_coverage, "Data coverage"),
    Tool("list_branches", "List branch ids and names.", _obj(), list_branches, "Branches"),
    Tool("get_kpi_summary", "Revenue, invoice count, average invoice, week-over-week growth, revenue minus "
         "expenses, return rate for a date range and/or branch. Omit dates for the whole history.",
         _obj({"start_date": DATE, "end_date": DATE, "branch_id": BRANCH}), kpi_summary, "Sales summary"),
    Tool("compare_this_month_vs_last_month", "USE THIS for 'this month vs last month' questions. Compares this "
         "month so far with the same days of last month (fair, like-for-like) and also gives last month in full as "
         "context.", _obj({"branch_id": BRANCH}), this_vs_last_month, "This month vs last month"),
    Tool("compare_periods", "Compare revenue, invoices and average invoice between two date ranges "
         "(e.g. this month vs last month, this week vs last week). For a partial month, compare with the SAME days of "
         "the previous month (e.g. Dec 1-10 vs Nov 1-10); the result says whether the periods are like-for-like.",
         _obj({"current_start": DATE, "current_end": DATE, "previous_start": DATE, "previous_end": DATE,
               "branch_id": BRANCH}, ["current_start", "current_end", "previous_start", "previous_end"]),
         periods, "Period comparison"),
    Tool("get_sales_trend", "Revenue and invoices per day or per ISO week.",
         _obj({"freq": {"type": "string", "enum": ["day", "week"]}, "start_date": DATE, "end_date": DATE,
               "branch_id": BRANCH}), sales_trend, "Sales trend"),
    Tool("get_sales_by_branch", "Revenue and invoices per branch.", _obj({"start_date": DATE, "end_date": DATE}),
         sales_by_branch, "Sales by branch"),
    Tool("get_items", "Best-selling (order='top') or lowest-selling (order='bottom') items by sales amount.",
         _obj({"order": {"type": "string", "enum": ["top", "bottom"]}, "limit": {"type": "integer"},
               "start_date": DATE, "end_date": DATE, "branch_id": BRANCH}), items, "Items by sales"),
    Tool("get_item_demand_trend", "Items whose sales are rising or falling (last N days vs the N days before), "
         "and items that sold only once.", _obj({"days": {"type": "integer"}}), demand_trend, "Item demand trend"),
    Tool("get_customer_segments", "RFM customer segments (Champions, Loyal, Potential, New, At Risk) with counts, "
         "revenue share, repeat purchase rate, and the names of the customers in each segment.",
         _obj({"members_per_segment": {"type": "integer"}}), segments, "Customer segments"),
    Tool("get_top_customers", "Top customers by spend with their share of revenue.",
         _obj({"limit": {"type": "integer"}}), top_customers, "Top customers"),
    Tool("find_customer", "Find customers by (part of) their name, Arabic or English.",
         _obj({"name": {"type": "string"}}, ["name"]), find_customer, "Customer search"),
    Tool("get_customer_detail", "One customer's RFM figures and purchase history.",
         _obj({"customer_id": {"type": "string"}}, ["customer_id"]), customer_detail, "Customer detail"),
    Tool("get_customer_behavior", "Customers who are overdue for a purchase (possible churn), customers whose "
         "spend is growing, and whether there is enough history to judge churn.", _obj(), behavior,
         "Customer behaviour"),
    Tool("get_supplier_ranking", "Suppliers and importers ranked by purchase amount (sort_by='purchases') or by "
         "size of ledger balance (sort_by='balance': USE THIS for highest balances / who we owe most), with ledger "
         "balance (negative = we owe them) and data-entry delay.",
         _obj({"limit": {"type": "integer"}, "sort_by": {"type": "string", "enum": ["purchases", "balance"]}}),
         supplier_ranking, "Supplier ranking"),
    Tool("find_supplier", "Find suppliers by (part of) their name.", _obj({"name": {"type": "string"}}, ["name"]),
         find_supplier, "Supplier search"),
    Tool("get_supplier_detail", "One supplier's documents, ledger entries and entry delay.",
         _obj({"supplier_id": {"type": "string"}}, ["supplier_id"]), supplier_detail, "Supplier detail"),
    Tool("get_purchase_trend", "Purchase amounts per week by channel.", _obj(), purchase_trend, "Purchase trend"),
    Tool("get_sales_forecast", "Statistical sales projection (linear trend) for the next N days, with model "
         "quality. These are FORECASTS, not facts.", _obj({"days": {"type": "integer"}}), sales_forecast,
         "Sales forecast"),
    Tool("get_weekday_pattern", "Average sales per weekday (seasonality within the week).", _obj(),
         weekday_pattern, "Weekday pattern"),
    Tool("get_restock_plan", "Stock on hand vs expected demand per product: what to reorder and days of cover.",
         _obj({"cover_days": {"type": "integer"}}), restock, "Restock plan"),
    Tool("get_alerts", "Detected anomalies and alerts (unusual sales days, large discounts, stock, supplier "
         "balances, revenue concentration).", _obj({"type": {"type": "string"}, "severity": {"type": "string"}}),
         alert_list, "Alerts"),
    Tool("get_recommendations", "Data-quality and business recommendations with evidence.", _obj(),
         recommendations, "Recommendations"),
    Tool("get_insights", "Proactive findings across sales, products, inventory, customers and forecasts, each "
         "with evidence, urgency and confidence.", _obj(), insights, "Insights"),
]}


def run_tool(conn: sqlite3.Connection, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one tool; errors come back as data so the model can explain or retry."""
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Unknown tool {name}"}
    clean = {k: v for k, v in (args or {}).items() if v not in (None, "")}
    try:
        result = tool.fn(conn, **clean)
    except (ValueError, LookupError, TypeError) as exc:
        return {"error": str(exc)}
    return result if isinstance(result, dict) else {"result": result}


# ---------------------------------------------------------------- UI artifacts (built from tool output)


def _table(title: str, cols: list[tuple[str, str, bool]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "table", "title": title,
            "columns": [{"key": k, "label": label, "num": num} for k, label, num in cols],
            "rows": [{k: r.get(k) for k, _, _ in cols} for r in rows]}


def _bar(title: str, points: list[tuple[str, float]], value_label: str, forecast: bool = False) -> dict[str, Any]:
    return {"kind": "bar", "title": title, "value_label": value_label, "forecast": forecast,
            "points": [{"label": lab, "value": round(float(v or 0), 2)} for lab, v in points]}


def artifacts_for(name: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    if "error" in result:
        return []
    if name == "get_sales_trend" and result.get("points"):
        return [_bar("Revenue by " + result.get("freq", "week"), [(p["period"], p["revenue"]) for p in result["points"]],
                     "Revenue")]
    if name == "get_sales_by_branch":
        return [_table("Sales by branch", [("branch_name", "Branch", False), ("orders", "Invoices", True),
                                           ("revenue", "Revenue", True), ("revenue_share_pct", "Share %", True)],
                       result["branches"])]
    if name == "get_items":
        return [_table(("Lowest" if result["order"] == "bottom" else "Best") + "-selling items",
                       [("product_name", "Item", False), ("line_count", "Lines", True),
                        ("total_quantity", "Quantity", True), ("gross_sales", "Sales", True)], result["items"])]
    if name == "get_top_customers":
        return [_table("Top customers", [("customer_name", "Customer", False), ("segment", "Segment", False),
                                         ("frequency", "Invoices", True), ("monetary", "Spend", True),
                                         ("revenue_share_pct", "Share %", True)], result["customers"])]
    if name == "get_customer_segments":
        return [_bar("Customers per segment", [(s["segment"], s["customers"]) for s in result["segments"]],
                     "Customers")]
    if name == "get_supplier_ranking":
        return [_table("Supplier ranking", [("supplier_name", "Supplier", False), ("supplier_type", "Type", False),
                                            ("document_count", "Documents", True),
                                            ("purchase_amount", "Purchases", True)], result["vendors"])]
    if name == "get_sales_forecast" and result.get("forecast"):
        return [_bar("Projected daily sales (forecast, not actual)",
                     [(f["date"][5:], f["predicted_revenue"]) for f in result["forecast"]], "Projected", True)]
    if name == "get_weekday_pattern":
        return [_bar("Average sales per weekday", [(w["weekday"][:3], w["mean_revenue_all_days"])
                                                   for w in result["weekdays"]], "Average")]
    if name == "get_restock_plan":
        return [_table("Restock plan", [("product_name", "Product", False), ("on_hand_qty", "On hand", True),
                                        ("avg_daily_units", "Sold a day", True), ("days_of_cover", "Days of cover", True),
                                        ("reorder_needed", "Reorder", False)], result["products"])]
    if name == "compare_this_month_vs_last_month":
        return artifacts_for("compare_periods", result["like_for_like"])
    if name == "compare_periods":
        cur, prev = result["current"], result["previous"]
        rows = [{"metric": m, "current": cur[k], "previous": prev[k], "change_pct": result[f"{k}_change_pct"]}
                for m, k in (("Revenue", "revenue"), ("Invoices", "orders"), ("Average invoice", "aov"))]
        return [_table(f"{cur['start_date']} to {cur['end_date']} vs {prev['start_date']} to {prev['end_date']}",
                       [("metric", "Metric", False), ("current", "Current", True), ("previous", "Previous", True),
                        ("change_pct", "Change %", True)], rows)]
    if name == "get_item_demand_trend":
        rows = [dict(r, trend="Rising") for r in result["rising"]] + [dict(r, trend="Falling") for r in result["declining"]]
        if rows:
            return [_table("Item demand: last vs previous window",
                           [("item", "Item", False), ("trend", "Trend", False), ("sales_previous", "Before", True),
                            ("sales_recent", "Recent", True)], rows)]
    return []
