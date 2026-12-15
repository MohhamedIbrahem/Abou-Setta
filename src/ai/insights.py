"""Proactive, data-driven business insights (deterministic: no LLM in this module).

Every number here is computed from the warehouse with plain statistics. Gemini only explains these results
(src/ai/assistant.py); it never produces figures of its own. Each insight says what was detected, why it
matters, the evidence, the suggested action, how urgent it is, how confident the data allows us to be, and
whether it is a historical fact, a forecast, or a data gap.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from typing import Any

import pandas as pd

from src.analytics.alerts import detect_large_discounts, detect_sales_anomalies
from src.analytics.forecast import get_restock_plan, get_sales_forecast
from src.analytics.kpis import get_kpi_summary, get_sales_by_branch, non_product_keys
from src.analytics.rfm import dominant_history_account, get_top_customers

WINDOW_DAYS = 14
EXCESS_COVER_DAYS = 180
MIN_TENURE_FOR_CHURN_DAYS = 30
OVERDUE_GAP_MULTIPLE = 2.0
OVERDUE_MIN_DAYS = 7


def _pct_change(current: float, previous: float) -> float | None:
    return round((current - previous) / previous * 100.0, 1) if previous else None


def sales_date_range(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    row = conn.execute(
        "SELECT MIN(d.date), MAX(d.date) FROM Fact_Sales_Invoice i JOIN Dim_Date d ON i.date_key = d.date_key"
    ).fetchone()
    return row[0], row[1]


def period_summary(
    conn: sqlite3.Connection, start: str, end: str, branch_id: str | None = None
) -> dict[str, Any]:
    s = get_kpi_summary(conn, start_date=start, end_date=end, branch_id=branch_id)
    return {"start_date": start, "end_date": end, "revenue": s["revenue"], "orders": s["orders"], "aov": s["aov"]}


def compare_periods(
    conn: sqlite3.Connection,
    current_start: str,
    current_end: str,
    previous_start: str,
    previous_end: str,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """Revenue, invoice count and average invoice for two periods, with percentage changes."""
    cur = period_summary(conn, current_start, current_end, branch_id)
    prev = period_summary(conn, previous_start, previous_end, branch_id)
    days_cur = (date.fromisoformat(current_end) - date.fromisoformat(current_start)).days + 1
    days_prev = (date.fromisoformat(previous_end) - date.fromisoformat(previous_start)).days + 1
    return {
        "branch_id": branch_id,
        "current_days": days_cur,
        "previous_days": days_prev,
        "like_for_like": days_cur == days_prev,
        "note": None if days_cur == days_prev else (
            f"Not like-for-like: the current period has {days_cur} days and the previous {days_prev}. Do not call "
            "them the same period; for a partial month compare with the same days of the previous month."),
        "current": cur,
        "previous": prev,
        "revenue_change_pct": _pct_change(cur["revenue"], prev["revenue"]),
        "orders_change_pct": _pct_change(cur["orders"], prev["orders"]),
        "aov_change_pct": _pct_change(cur["aov"] or 0.0, prev["aov"] or 0.0),
    }


def month_over_month(conn: sqlite3.Connection, branch_id: str | None = None) -> dict[str, Any]:
    """This month to date vs the same days of last month (like-for-like), plus last month in full as context."""
    _, last = sales_date_range(conn)
    if last is None:
        return {"error": "No sales data"}
    as_of = date.fromisoformat(last)
    m_start = as_of.replace(day=1)
    pm_end = m_start - timedelta(days=1)
    pm_start = pm_end.replace(day=1)
    same = pm_start.replace(day=min(as_of.day, pm_end.day))
    like = compare_periods(conn, m_start.isoformat(), last, pm_start.isoformat(), same.isoformat(), branch_id)
    return {
        "as_of": last,
        "month_is_partial": True,
        "like_for_like": like,
        "previous_month_full": period_summary(conn, pm_start.isoformat(), pm_end.isoformat(), branch_id),
        "how_to_read": "like_for_like compares the same days of both months and is the fair comparison. "
                       "previous_month_full is context only: it covers more days than this month so far.",
    }


def _windows(as_of: date, days: int = WINDOW_DAYS) -> tuple[tuple[str, str], tuple[str, str]]:
    recent = (as_of - timedelta(days=days - 1), as_of)
    previous = (as_of - timedelta(days=2 * days - 1), as_of - timedelta(days=days))
    return (recent[0].isoformat(), recent[1].isoformat()), (previous[0].isoformat(), previous[1].isoformat())


def item_demand_trend(conn: sqlite3.Connection, days: int = WINDOW_DAYS, limit: int = 5) -> dict[str, Any]:
    """Units and sales per item in the last `days` vs the `days` before (items grouped by normalized name)."""
    lines = pd.read_sql_query(
        """
        SELECT f.product_key, p.product_name, p.catalog_match, d.date, f.quantity, f.sales_amount
        FROM Fact_Sales f JOIN Dim_Date d ON f.date_key = d.date_key
        JOIN Dim_Product p ON f.product_key = p.product_key
        """,
        conn,
    )
    lines = lines.loc[~lines["product_key"].isin(non_product_keys(conn))]
    _, last = sales_date_range(conn)
    if lines.empty or last is None:
        return {"as_of": last, "rising": [], "declining": [], "slow_movers": [], "items": 0}
    as_of = date.fromisoformat(last)
    (r0, r1), (p0, p1) = _windows(as_of, days)
    lines["window"] = "older"
    lines.loc[lines["date"].between(r0, r1), "window"] = "recent"
    lines.loc[lines["date"].between(p0, p1), "window"] = "previous"
    pivot = lines.pivot_table(
        index=["product_key", "product_name"], columns="window", values=["quantity", "sales_amount"],
        aggfunc="sum", fill_value=0.0,
    )
    pivot.columns = [f"{a}_{b}" for a, b in pivot.columns]
    for col in ("quantity_recent", "quantity_previous", "quantity_older", "sales_amount_recent", "sales_amount_previous"):
        if col not in pivot.columns:
            pivot[col] = 0.0
    counts = lines.groupby("product_key").agg(lines=("date", "size"), last_sale=("date", "max"))
    pivot = pivot.reset_index().merge(counts, left_on="product_key", right_index=True)

    def row(r: pd.Series) -> dict[str, Any]:
        return {
            "item": str(r["product_name"]),
            "units_recent": round(float(r["quantity_recent"]), 2),
            "units_previous": round(float(r["quantity_previous"]), 2),
            "sales_recent": round(float(r["sales_amount_recent"]), 2),
            "sales_previous": round(float(r["sales_amount_previous"]), 2),
            "lines": int(r["lines"]),
            "last_sale": str(r["last_sale"]),
        }

    both = pivot[(pivot["quantity_recent"] + pivot["quantity_previous"]) > 0].copy()
    both["delta"] = both["sales_amount_recent"] - both["sales_amount_previous"]
    rising = both[both["delta"] > 0].sort_values(["delta", "product_key"], ascending=[False, True]).head(limit)
    declining = both[both["delta"] < 0].sort_values(["delta", "product_key"]).head(limit)
    slow = pivot[(pivot["lines"] == 1) & (pivot["quantity_recent"] == 0)].sort_values("last_sale")
    itemised, revenue = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN amount_only = 0 THEN total ELSE 0 END), 0), COALESCE(SUM(total), 0) "
        "FROM Fact_Sales_Invoice"
    ).fetchone()
    return {
        "as_of": last,
        "recent_window": [r0, r1],
        "previous_window": [p0, p1],
        "items": int(len(pivot)),
        "items_sold_in_both_windows": int(((pivot["quantity_recent"] > 0) & (pivot["quantity_previous"] > 0)).sum()),
        "rising": [row(r) for _, r in rising.iterrows()],
        "declining": [row(r) for _, r in declining.iterrows()],
        "slow_movers_count": int(len(slow)),
        "slow_movers": [row(r) for _, r in slow.head(limit).iterrows()],
        "itemised_share_of_revenue_pct": round(float(itemised) / float(revenue) * 100.0, 1) if revenue else None,
        "method": f"Item sales in the last {days} days vs the {days} days before, from itemised invoice lines. "
                  "Items are grouped by their typed name (lines carry no product id). Lump-sum lines (e.g. "
                  "'total', 'discount') are not products and are left out.",
    }


def customer_behavior(conn: sqlite3.Connection) -> dict[str, Any]:
    """Purchase-gap based churn signal and spend growth per customer."""
    inv = pd.read_sql_query(
        """
        SELECT i.customer_key, c.customer_name, d.date, i.total
        FROM Fact_Sales_Invoice i JOIN Dim_Date d ON i.date_key = d.date_key
        LEFT JOIN Dim_Customer c ON i.customer_key = c.customer_key
        """,
        conn,
    )
    _, last = sales_date_range(conn)
    if inv.empty or last is None:
        return {"as_of": last, "customers": 0}
    as_of = date.fromisoformat(last)
    (r0, r1), (p0, p1) = _windows(as_of)
    overdue, growing, tenures = [], [], []
    for key, g in inv.groupby("customer_key"):
        dates = sorted({date.fromisoformat(d) for d in g["date"]})
        tenures.append((as_of - dates[0]).days)
        since = (as_of - dates[-1]).days
        name = str(g["customer_name"].iloc[0] or key)
        if len(dates) >= 3:
            gap = median((b - a).days for a, b in zip(dates, dates[1:]))
            if since > max(OVERDUE_GAP_MULTIPLE * gap, OVERDUE_MIN_DAYS):
                overdue.append({"customer_key": key, "customer_name": name, "days_since_last": since,
                                "typical_gap_days": gap, "invoices": len(g)})
        recent = float(g.loc[g["date"].between(r0, r1), "total"].sum())
        prev = float(g.loc[g["date"].between(p0, p1), "total"].sum())
        if prev > 0 and recent > prev:
            growing.append({"customer_key": key, "customer_name": name, "spend_recent": round(recent, 2),
                            "spend_previous": round(prev, 2), "change_pct": _pct_change(recent, prev)})
    new_last_7 = int((inv.groupby("customer_key")["date"].min() >= (as_of - timedelta(days=6)).isoformat()).sum())
    med_tenure = median(tenures) if tenures else 0
    return {
        "as_of": last,
        "customers": int(inv["customer_key"].nunique()),
        "median_customer_history_days": med_tenure,
        "new_customers_last_7_days": new_last_7,
        "churn_signal_reliable": med_tenure >= MIN_TENURE_FOR_CHURN_DAYS,
        "overdue_customers": sorted(overdue, key=lambda c: -c["days_since_last"]),
        "growing_customers": sorted(growing, key=lambda c: -(c["spend_recent"] - c["spend_previous"]))[:5],
        "method": f"A customer with 3+ invoices is 'overdue' when days since their last purchase exceed "
                  f"{OVERDUE_GAP_MULTIPLE:g}x their usual gap between purchases (and at least {OVERDUE_MIN_DAYS} days). "
                  f"'Growing' = more spend in the last {WINDOW_DAYS} days than the {WINDOW_DAYS} before.",
    }


def inventory_signals(conn: sqlite3.Connection, backup_path: str | Path | None = None) -> dict[str, Any]:
    plan = get_restock_plan(conn, backup_path=backup_path)
    products = plan["products"]
    reorder = [p for p in products if p["reorder_needed"]]
    excess = [p for p in products if (p["days_of_cover"] or 0) > EXCESS_COVER_DAYS]
    keep = ("product_name", "on_hand_qty", "avg_daily_units", "days_of_cover", "required_units", "shortfall_units")
    return {
        "products_with_demand_estimate": plan["products_with_demand_estimate"],
        "catalog_products": plan["catalog_products"],
        "reorder": [{k: p[k] for k in keep} for p in reorder],
        "excess_threshold_days": EXCESS_COVER_DAYS,
        "excess": [{k: p[k] for k in keep} for p in sorted(excess, key=lambda p: -(p["days_of_cover"] or 0))],
        "zero_stock_products": len(plan["zero_stock_product_ids"] or []),
        "on_hand_overstated": any("overstated" in c for c in plan["caveats"]),
    }


def _insight(id_: str, area: str, title: str, detected: str, why: str, evidence: dict[str, Any], action: str,
             urgency: str, confidence: str, kind: str = "fact") -> dict[str, Any]:
    return {"id": id_, "area": area, "title": title, "detected": detected, "why_it_matters": why,
            "evidence": evidence, "action": action, "urgency": urgency, "confidence": confidence, "kind": kind}


def compute_insights(conn: sqlite3.Connection, backup_path: str | Path | None = None) -> dict[str, Any]:
    """All proactive insights, most urgent first."""
    first, last = sales_date_range(conn)
    if last is None:
        return {"as_of": None, "data_range": None, "insights": []}
    as_of = date.fromisoformat(last)
    out: list[dict[str, Any]] = []

    # Sales momentum: last 7 days vs the 7 before, and month-to-date vs the same days last month.
    w = compare_periods(conn, (as_of - timedelta(days=6)).isoformat(), last,
                        (as_of - timedelta(days=13)).isoformat(), (as_of - timedelta(days=7)).isoformat())
    ch = w["revenue_change_pct"]
    if ch is not None:
        up = ch > 0
        out.append(_insight(
            "sales_week", "sales", f"Sales {'up' if up else 'down'} {abs(ch):.1f}% on the previous week",
            f"Revenue was {w['current']['revenue']:,.0f} from {w['current']['orders']} invoices in the 7 days to {last}, "
            f"vs {w['previous']['revenue']:,.0f} from {w['previous']['orders']} invoices the week before.",
            "Week-on-week change is the earliest sign of momentum shifting." if not up else
            "A jump this size is worth confirming before planning around it: it may be a one-off.",
            {"current_revenue": w["current"]["revenue"], "previous_revenue": w["previous"]["revenue"],
             "change_pct": ch, "current_orders": w["current"]["orders"], "previous_orders": w["previous"]["orders"]},
            "Check which customers and items drove the change." if up else "Look at which customers bought less this week.",
            "medium" if abs(ch) >= 25 else "low", "medium"))
    m_start = as_of.replace(day=1)
    pm_end = m_start - timedelta(days=1)
    pm_start = pm_end.replace(day=1)
    same_day = min(as_of.day, pm_end.day)
    m = compare_periods(conn, m_start.isoformat(), last, pm_start.isoformat(),
                        pm_start.replace(day=same_day).isoformat())
    if m["revenue_change_pct"] is not None:
        out.append(_insight(
            "sales_mtd", "sales", f"Month to date: {m['revenue_change_pct']:+.1f}% vs the same days last month",
            f"{m['current']['revenue']:,.0f} in sales from {m_start.isoformat()} to {last} vs "
            f"{m['previous']['revenue']:,.0f} over {pm_start.isoformat()} to {pm_start.replace(day=same_day).isoformat()}.",
            "Comparing like-for-like days avoids reading a partial month as a decline.",
            {"current_revenue": m["current"]["revenue"], "previous_revenue": m["previous"]["revenue"],
             "change_pct": m["revenue_change_pct"], "days_compared": same_day},
            "Use this as the monthly pace; the month is not finished.", "low", "medium"))

    # Concentration on one customer.
    top = get_top_customers(conn, limit=1)
    dom = dominant_history_account(conn)
    shared = bool(dom and dom["flagged"] and top["customers"] and dom["customer_key"] == top["customers"][0]["customer_key"])
    if shared:
        out.append(_insight(
            "shared_account", "customers", "One account holds almost all of the early sales history",
            f"{dom['customer_name'] or dom['customer_key']} holds {dom['account_early_invoices']} of the "
            f"{dom['early_invoices']} invoices dated before {dom['early_cutoff']} ({dom['account_early_share_pct']:.0f}%).",
            "This pattern usually means a shared cash/walk-in account or history typed in under one name. If so, "
            "the revenue concentration, the Champion segment and the early sales trend describe data entry, not a "
            "single buyer.",
            {k: dom[k] for k in ("customer_key", "early_cutoff", "early_invoices", "account_early_invoices",
                                 "account_early_share_pct", "account_early_revenue")},
            "Confirm who this account is before acting on customer concentration.", "high", "medium", "gap"))
    if top["customers"] and (top["top_customer_share_pct"] or 0) > 25:
        c = top["customers"][0]
        out.append(_insight(
            "customer_concentration", "customers", "One customer brings most of the revenue",
            f"{c['customer_name'] or c['customer_key']} accounts for {top['top_customer_share_pct']:.1f}% of all sales "
            f"({c['monetary']:,.0f} over {c['frequency']} invoices).",
            "Losing or slowing this one account would remove most of the business's sales."
            + (" But this account may be shared or back-filled (see the early-history insight)." if shared else ""),
            {"customer_key": c["customer_key"], "share_pct": top["top_customer_share_pct"],
             "revenue": c["monetary"], "invoices": c["frequency"]},
            "Confirm who this account is first; if it is one real buyer, protect it and grow the other customers' "
            "share." if shared else "Protect this account (terms, relationship owner) and grow the other customers' share.",
            "high" if top["top_customer_share_pct"] > 50 else "medium", "low" if shared else "high"))

    # Item demand.
    demand = item_demand_trend(conn)
    if demand["rising"]:
        r = demand["rising"][0]
        out.append(_insight(
            "demand_rising", "products", f"Rising demand: {r['item']}",
            f"{r['item']} sold {r['sales_recent']:,.0f} in the last {WINDOW_DAYS} days vs {r['sales_previous']:,.0f} "
            f"in the {WINDOW_DAYS} days before. {len(demand['rising'])} items rose in total.",
            "Items gaining demand are the first to run short.",
            {"rising_items": [x["item"] for x in demand["rising"]], "top_item_sales_recent": r["sales_recent"],
             "top_item_sales_previous": r["sales_previous"],
             "itemised_share_of_revenue_pct": demand["itemised_share_of_revenue_pct"]},
            "Check stock for these items and reorder if they are running low.", "medium", "low"))
    if demand["declining"]:
        d = demand["declining"][0]
        out.append(_insight(
            "demand_declining", "products", f"Falling demand: {d['item']}",
            f"{d['item']} sold {d['sales_recent']:,.0f} in the last {WINDOW_DAYS} days vs {d['sales_previous']:,.0f} "
            f"before. {len(demand['declining'])} items fell in total.",
            "Falling items tie up stock and cash.",
            {"declining_items": [x["item"] for x in demand["declining"]], "top_item_sales_recent": d["sales_recent"],
             "top_item_sales_previous": d["sales_previous"]},
            "Review price or promotion for these items before reordering them.", "low", "low"))
    if demand["slow_movers_count"]:
        out.append(_insight(
            "slow_movers", "products", f"{demand['slow_movers_count']} items sold only once",
            f"{demand['slow_movers_count']} of {demand['items']} items have a single sale line and none in the last "
            f"{WINDOW_DAYS} days.",
            "One-off items may be mis-typed names or products that do not sell.",
            {"slow_movers": demand["slow_movers_count"], "items": demand["items"],
             "examples": [x["item"] for x in demand["slow_movers"]]},
            "Check whether these are real products; if so, review whether to keep stocking them.", "low", "low"))

    # Inventory.
    inv = inventory_signals(conn, backup_path)
    if inv["reorder"]:
        out.append(_insight(
            "stock_reorder", "inventory", f"{len(inv['reorder'])} products need restocking",
            f"{len(inv['reorder'])} products have less stock than {WINDOW_DAYS} days of their average sales.",
            "Running out loses sales.", {"products": [p["product_name"] for p in inv["reorder"]]},
            "Reorder these products.", "high", "low"))
    if inv["excess"]:
        e = inv["excess"][0]
        out.append(_insight(
            "stock_excess", "inventory", f"{len(inv['excess'])} products hold far more stock than they sell",
            f"{len(inv['excess'])} of {inv['products_with_demand_estimate']} products with measured sales have over "
            f"{EXCESS_COVER_DAYS} days of stock; the highest is {e['product_name']} with {e['days_of_cover']:,.0f} days.",
            "Excess stock ties up cash and shelf space, but these figures are likely overstated: sales never reduce "
            "stock in the system and demand is only measured for products whose name matches a sale.",
            {"products": [p["product_name"] for p in inv["excess"]], "max_days_of_cover": e["days_of_cover"],
             "threshold_days": EXCESS_COVER_DAYS, "on_hand_overstated": inv["on_hand_overstated"]},
            "Count these products physically before changing any order; only then consider pausing reorders or a "
            "promotion.", "medium", "low"))

    # Customers.
    cb = customer_behavior(conn)
    if not cb.get("churn_signal_reliable", False):
        out.append(_insight(
            "churn_insufficient", "customers", "Too early to tell which customers are leaving",
            f"Half the customers have {cb.get('median_customer_history_days', 0)} days of history or less, and "
            f"{cb.get('new_customers_last_7_days', 0)} of {cb.get('customers', 0)} first bought in the last 7 days.",
            "Predicting who stops buying needs several purchase cycles per customer.",
            {"median_customer_history_days": cb.get("median_customer_history_days"),
             "new_customers_last_7_days": cb.get("new_customers_last_7_days"),
             "overdue_customers": len(cb.get("overdue_customers", []))},
            "Revisit after at least a month of regular sales.", "info", "insufficient", "gap"))
    elif cb["overdue_customers"]:
        out.append(_insight(
            "churn_overdue", "customers", f"{len(cb['overdue_customers'])} regular customers are overdue",
            "These customers have gone much longer than usual without buying.",
            "Overdue regulars are the most likely to be lost.",
            {"customers": [c["customer_name"] for c in cb["overdue_customers"][:5]]},
            "Contact them before they lapse.", "medium", "medium"))
    if cb.get("growing_customers"):
        g = cb["growing_customers"][0]
        out.append(_insight(
            "customers_growing", "customers", f"{len(cb['growing_customers'])} {'customer is' if len(cb['growing_customers']) == 1 else 'customers are'} buying more",
            f"{g['customer_name']} spent {g['spend_recent']:,.0f} in the last {WINDOW_DAYS} days vs "
            f"{g['spend_previous']:,.0f} before.",
            "Customers who are increasing spend are the best upsell opportunity.",
            {"customers": [c["customer_name"] for c in cb["growing_customers"]]},
            "Offer these customers volume terms or related items.", "low", "medium"))

    # Anomalies and discounts.
    an = detect_sales_anomalies(conn)
    if an["anomalous_days"]:
        out.append(_insight(
            "sales_anomalies", "sales", f"{len(an['anomalous_days'])} unusual sales days",
            "Days with sales far above normal: " + ", ".join(d["date"] for d in an["anomalous_days"]) + ".",
            "Spikes can be genuine (a big order) or data-entry batches; both distort averages and forecasts.",
            {"days": [d["date"] for d in an["anomalous_days"]], "z_threshold": 2.0,
             "mean_daily_revenue": an["mean_daily_revenue"]},
            "Confirm these days are real sales.", "medium", "high"))
    disc = detect_large_discounts(conn)
    if disc["invoices_above_threshold"]:
        out.append(_insight(
            "large_discounts", "sales", f"{disc['invoices_above_threshold']} invoices with discounts over 20%",
            f"The largest is {disc['max_ratio_pct']:.1f}% of the invoice. Total discounts: {disc['total_discount']:,.0f}.",
            "Unchecked discounts erode revenue.",
            {"invoices": disc["invoices_above_threshold"], "max_ratio_pct": disc["max_ratio_pct"],
             "total_discount": disc["total_discount"]},
            "Agree a discount limit and who can approve more.", "medium", "high"))

    # Branch attribution.
    br = get_sales_by_branch(conn)
    if br["unassigned_orders"]:
        out.append(_insight(
            "branch_unassigned", "operations", f"{br['unassigned_share_pct']:.0f}% of sales have no branch",
            f"{br['unassigned_orders']} invoices ({br['unassigned_revenue']:,.0f}) were saved without a branch.",
            "Branch comparisons are unreliable while this much is unassigned.",
            {"invoices": br["unassigned_orders"], "revenue": br["unassigned_revenue"],
             "share_pct": br["unassigned_share_pct"]},
            "Make branch a required field on invoices.", "medium", "high"))

    # Forecast (clearly labelled as a forecast). Only quoted when it beats simple baselines in the backtest.
    fc = get_sales_forecast(conn, days=WINDOW_DAYS)
    mq = fc["model_quality"]
    bt = mq.get("backtest") or {}
    if mq.get("projection_usable"):
        out.append(_insight(
            "forecast_sales", "forecast", f"Next {WINDOW_DAYS} days: about {fc['forecast_total']:,.0f} projected",
            f"A straight-line trend over {mq['history_days']} days projects {fc['forecast_total']:,.0f} in sales for "
            f"the next {WINDOW_DAYS} days, and beat simple averages in a backtest.",
            f"Only {mq['active_days']} of {mq['history_days']} days had sales, so treat it as a rough guide.",
            {"forecast_total": fc["forecast_total"], "reliable": mq["reliable"], "r2": mq["r2"],
             "backtest_trend_rank": bt.get("trend_rank"), "active_days": mq["active_days"]},
            "Use it as a rough guide only.", "info", "low", "forecast"))
    else:
        out.append(_insight(
            "forecast_sales", "forecast", "No dependable sales forecast yet",
            f"Tested on {bt.get('origins', 0)} past forecasts, the trend line ranked {bt.get('trend_rank')} of "
            f"{bt.get('methods_compared')} methods; the best was {bt.get('best_method')}. No projected total is given.",
            f"Only {mq['active_days']} of {mq['history_days']} days had sales, with most volume in the final week.",
            {"reliable": mq["reliable"], "projection_usable": False, "backtest_trend_rank": bt.get("trend_rank"),
             "backtest_methods": bt.get("methods_compared"), "backtest_best_method": bt.get("best_method"),
             "trend_mae": (bt.get("mae") or {}).get("linear_trend"),
             "best_mae": (bt.get("mae") or {}).get(bt.get("best_method")) if bt.get("best_method") else None,
             "active_days": mq["active_days"]},
            "Plan purchasing from actual recent sales, not a projection. Revisit after a few months of regular sales.",
            "info", "insufficient", "gap"))

    # Known gaps.
    out.append(_insight(
        "gap_profit", "operations", "Profit and expense trends can't be measured",
        "Invoice lines carry no cost, and expenses have no business date.",
        "Without cost there is no gross profit or margin per product, and expense changes can't be tracked over time.",
        {"gross_profit_computable": False, "expense_trend_computable": False},
        "Record cost on each sold line and the date on each expense.", "info", "high", "gap"))

    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    out.sort(key=lambda i: order[i["urgency"]])
    return {"as_of": last, "data_range": [first, last], "insights": out}
