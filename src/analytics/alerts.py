"""Phase 9 anomaly detection, smart alerts and data-driven recommendations.

The "AI" here is simple statistics and explicit rules (PLAN.md section 6). Every rule's threshold is a
module constant and is echoed in the response; checks that cannot be computed, or that legitimately
find nothing, are reported as such rather than padded with weaker alerts.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd

from src.analytics.forecast import DEFAULT_COVER_DAYS, daily_sales_series, get_restock_plan
from src.analytics.kpis import _get_raw_store, get_sales_by_branch
from src.analytics.rfm import compute_rfm, get_customer_segments, get_top_customers
from src.clean import filter_sales_invoices
from src.analytics.suppliers import _ledger

ANOMALY_Z_THRESHOLD = 2.0
ANOMALY_HIGH_Z = 3.0
DISCOUNT_RATIO_THRESHOLD = 0.20
DISCOUNT_HIGH_RATIO = 0.50
VENDOR_ALERT_TOP_N = 5
VENDOR_HIGH_BALANCE = 300_000.0
VENDOR_MIN_BALANCE = 50_000.0
VENDOR_PARTY_TYPES = ("supplier", "importer")
CONCENTRATION_MEDIUM_PCT = 25.0
CONCENTRATION_HIGH_PCT = 50.0

ALERT_TYPES: tuple[str, ...] = (
    "sales_anomaly",
    "large_discount",
    "below_cost_sale",
    "stock_depletion",
    "at_risk_customer",
    "vendor_balance",
    "revenue_concentration",
)
SEVERITIES: tuple[str, ...] = ("high", "medium", "low")

BELOW_COST_GAP = (
    "Not computable: all 2,010 invoice line items have costPrice = 0 and none carry a productId, so there is no "
    "cost to compare the sale price against. The catalog cost_price is NOT substituted: it could only be "
    "attached to the ~12.7% of lines whose name matches a catalog product, and would be an approximation."
)


def _alert(
    type_: str, severity: str, title: str, message: str, *,
    entity_id: str | None = None, date: str | None = None,
    value: float | None = None, threshold: float | None = None,
) -> dict[str, Any]:
    return {
        "type": type_, "severity": severity, "title": title, "message": message,
        "entity_id": entity_id, "date": date, "value": value, "threshold": threshold,
    }


# ---------------------------------------------------------------- T9.1 anomaly detection


def detect_sales_anomalies(conn: sqlite3.Connection, z_threshold: float = ANOMALY_Z_THRESHOLD) -> dict[str, Any]:
    """Days whose revenue z-score exceeds `z_threshold` on the full zero-filled daily series.

    Uses the POPULATION standard deviation (ddof=0): the 70 days are the whole period being described,
    not a sample. (With the sample sd, ddof=1, z-scores are ~0.7% smaller; the same 4 days qualify here.)
    """
    series = daily_sales_series(conn)
    y = series["revenue"].astype(float)
    mean = float(y.mean()) if len(y) else 0.0
    sd = float(y.std(ddof=0)) if len(y) else 0.0
    days: list[dict[str, Any]] = []
    if sd > 0:
        z = (y - mean) / sd
        for i in series.index[z > z_threshold]:
            days.append(
                {
                    "date": series.at[i, "date"].date().isoformat(),
                    "weekday": series.at[i, "weekday"],
                    "revenue": round(float(y[i]), 2),
                    "orders": int(series.at[i, "orders"]),
                    "z_score": round(float(z[i]), 2),
                }
            )
    return {
        "days_evaluated": int(len(y)),
        "mean_daily_revenue": round(mean, 2),
        "sd_daily_revenue": round(sd, 2),
        "sd_convention": "population (ddof=0)",
        "z_threshold": z_threshold,
        "anomalous_days": days,
        "note": (
            "Only high-side anomalies are possible: with 44 of 70 days at 0.0, mean - 2*sd is negative, "
            "so no low day can reach z < -2."
        ),
    }


def detect_large_discounts(
    conn: sqlite3.Connection, ratio_threshold: float = DISCOUNT_RATIO_THRESHOLD
) -> dict[str, Any]:
    """Sales invoices whose discount / subtotal (pre-discount amount) exceeds `ratio_threshold`."""
    inv = pd.read_sql_query(
        """
        SELECT i.invoice_key, i.invoice_number, d.date, i.customer_key, i.subtotal, i.discount, i.total
        FROM Fact_Sales_Invoice AS i JOIN Dim_Date AS d ON i.date_key = d.date_key
        """,
        conn,
    )
    discounted = inv.loc[inv["discount"] > 0].copy()
    # A discount on a zero/NULL subtotal wipes out the whole invoice: count it as a 100% discount
    # instead of letting the NaN ratio drop it silently.
    subtotal = discounted["subtotal"].fillna(0.0)
    discounted["ratio"] = (discounted["discount"] / subtotal.where(subtotal > 0)).fillna(1.0)
    discounted["subtotal"] = subtotal
    flagged = discounted.loc[discounted["ratio"] > ratio_threshold].sort_values(
        ["ratio", "invoice_key"], ascending=[False, True]
    )
    top = flagged.iloc[0] if not flagged.empty else None
    return {
        "invoices": int(len(inv)),
        "invoices_with_discount": int(len(discounted)),
        "total_discount": round(float(discounted["discount"].sum()), 2),
        "ratio_basis": "discount / subtotal (the pre-discount invoice amount); a discount on a zero or "
                       "missing subtotal counts as 100%",
        "ratio_threshold_pct": round(ratio_threshold * 100.0, 2),
        "invoices_above_threshold": int(len(flagged)),
        "max_ratio_pct": round(float(top["ratio"]) * 100.0, 2) if top is not None else None,
        "max_ratio_invoice": str(top["invoice_key"]) if top is not None else None,
        "flagged": [
            {
                "invoice_key": str(r["invoice_key"]),
                "invoice_number": str(r["invoice_number"]),
                "date": str(r["date"]),
                "customer_key": str(r["customer_key"]),
                "subtotal": round(float(r["subtotal"]), 2),
                "discount": round(float(r["discount"]), 2),
                "total": round(float(r["total"]), 2),
                "discount_ratio_pct": round(float(r["ratio"]) * 100.0, 2),
            }
            for r in flagged.to_dict(orient="records")
        ],
    }


# ---------------------------------------------------------------- T9.2 smart alerts


def _vendor_balances(
    conn: sqlite3.Connection, backup_path: str | Path | None
) -> tuple[list[dict[str, Any]], list[str]] | None:
    """Top ledger accounts by |balance|, keyed by (partyId, partyType), plus ids booked under >1 partyType.

    Balances are kept per (partyId, partyType): two parties carry an opening balance and settlements
    under BOTH 'supplier' and 'importer', so summing across types would likely double-count them.
    """
    ledger = _ledger(backup_path)
    if ledger is None:
        return None
    if ledger.empty:
        return [], []
    names = dict(conn.execute("SELECT supplier_key, supplier_name FROM Dim_Supplier").fetchall())
    ledger = ledger.assign(partyType=ledger["partyType"].fillna("").astype(str))
    ledger = ledger.loc[ledger["partyType"].isin(VENDOR_PARTY_TYPES)]
    if ledger.empty:
        return [], []
    types_per_party = ledger.groupby("partyId")["partyType"].nunique()
    mixed = sorted(types_per_party[types_per_party > 1].index.astype(str))
    grouped = ledger.groupby(["partyId", "partyType"])["amount"].sum()
    grouped = grouped.loc[grouped.abs() >= VENDOR_MIN_BALANCE]
    grouped = grouped.reindex(grouped.abs().sort_values(ascending=False).index)
    top = [
        {"party_id": str(pid), "party_name": str(names.get(pid, "") or ""), "party_type": ptype,
         "balance": round(float(bal), 2)}
        for (pid, ptype), bal in grouped.head(VENDOR_ALERT_TOP_N).items()
    ]
    return top, mixed


def _build_alerts(
    conn: sqlite3.Connection, cover_days: int, backup_path: str | Path | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Return (alerts, per-check status, detail blocks) over every rule, unfiltered."""
    alerts: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    def check(type_: str, before: int, explanation: str, status: str | None = None) -> None:
        n = len(alerts) - before
        checks.append({"type": type_, "status": status or ("alerts" if n else "no_alerts"),
                       "alert_count": n, "explanation": explanation})

    # Sales anomalies
    before = len(alerts)
    anomalies = detect_sales_anomalies(conn)
    for d in anomalies["anomalous_days"]:
        alerts.append(_alert(
            "sales_anomaly", "high" if d["z_score"] > ANOMALY_HIGH_Z else "medium",
            f"Unusual sales day {d['date']}",
            f"{d['revenue']:,.2f} from {d['orders']} invoices on {d['weekday']} {d['date']} "
            f"(z = {d['z_score']} vs mean {anomalies['mean_daily_revenue']:,.2f}, population sd "
            f"{anomalies['sd_daily_revenue']:,.2f}). Verify it is genuine and not a batch data entry.",
            date=d["date"], value=d["revenue"], threshold=ANOMALY_Z_THRESHOLD,
        ))
    check("sales_anomaly", before, f"z-score > {ANOMALY_Z_THRESHOLD:g} on the zero-filled daily series; "
          f"z > {ANOMALY_HIGH_Z:g} is high severity.")

    # Large discounts
    before = len(alerts)
    discounts = detect_large_discounts(conn)
    for f in discounts["flagged"]:
        ratio = f["discount_ratio_pct"]
        alerts.append(_alert(
            "large_discount", "high" if ratio >= DISCOUNT_HIGH_RATIO * 100 else "medium",
            f"Large discount on {f['invoice_number']}",
            f"Discount {f['discount']:,.2f} on subtotal {f['subtotal']:,.2f} ({ratio:.2f}%), invoice total "
            f"{f['total']:,.2f}. Check who approved it (discountReason is not validated).",
            entity_id=f["invoice_key"], date=f["date"], value=ratio,
            threshold=discounts["ratio_threshold_pct"],
        ))
    check("large_discount", before, f"discount / subtotal > {DISCOUNT_RATIO_THRESHOLD:.0%}; "
          f">= {DISCOUNT_HIGH_RATIO:.0%} is high severity.")

    # Sale price below cost: a gap, never an alert
    checks.append({"type": "below_cost_sale", "status": "not_computable", "alert_count": 0,
                   "explanation": BELOW_COST_GAP})

    # Stock depletion
    before = len(alerts)
    restock = get_restock_plan(conn, cover_days=cover_days, backup_path=backup_path)
    demand_ids = set()
    for p in restock["products"]:
        demand_ids.add(p["product_id"])
        if p["reorder_needed"]:
            alerts.append(_alert(
                "stock_depletion", "high" if (p["on_hand_qty"] or 0) <= 0 else "medium",
                f"Reorder {p['product_name']}",
                f"On hand {p['on_hand_qty']:g} vs {p['required_units']:g} units needed for {cover_days} days "
                f"(avg {p['avg_daily_units']:g}/day from name-matched sales).",
                entity_id=p["product_id"], value=p["on_hand_qty"], threshold=p["required_units"],
            ))
    for pid in restock["zero_stock_product_ids"] or []:
        if pid in demand_ids:
            continue
        alerts.append(_alert(
            "stock_depletion", "medium", f"Out of stock: {pid}",
            "On-hand qty is 0 or below. Demand is unknown (no sales line matches this product), so urgency cannot be "
            "judged from the data.",
            entity_id=pid, value=0.0, threshold=None,
        ))
    check("stock_depletion", before,
          f"Products with a demand estimate ({restock['products_with_demand_estimate']} of "
          f"{restock['catalog_products']}) alert when on_hand < avg daily units x {cover_days} cover days; "
          "every product at qty <= 0 also alerts. lowStock is unset (0) on all products, so it is not used.")

    # At-risk customers: report the empty result honestly
    before = len(alerts)
    segments = get_customer_segments(conn)
    at_risk = next(s for s in segments["segments"] if s["segment"] == "At Risk")
    at_risk_members = [c for c in compute_rfm(conn)["customers"] if c["segment"] == "At Risk"]
    for c in at_risk_members:
        alerts.append(_alert(
            "at_risk_customer", "medium", f"At-risk customer: {c['customer_name'] or c['customer_key']}",
            f"Last purchase {c['last_purchase']} ({c['recency_days']} days ago), {c['frequency']} invoices, "
            f"{c['monetary']:,.2f} total. Reach out before the account lapses.",
            entity_id=c["customer_key"], date=c["last_purchase"], value=float(c["recency_days"]),
        ))
    at_risk_block = {
        "customers": [c["customer_key"] for c in at_risk_members],
        "count": len(at_risk_members),
        "rule": at_risk["rule"],
        "explanation": (
            f"{len(at_risk_members)} customers meet the At Risk rule." if at_risk_members
            else segments["recency_note"] or "No customer meets the At Risk rule."
        ),
    }
    check("at_risk_customer", before,
          f"Phase 6 RFM rule '{at_risk['rule']}' finds {at_risk['customers']} customers. The threshold is not "
          "lowered to manufacture alerts. " + (segments["recency_note"] or ""))

    # Vendor balances
    before = len(alerts)
    vendor_result = _vendor_balances(conn, backup_path)
    vendors, mixed_parties = vendor_result if vendor_result is not None else (None, [])
    for v in vendors or []:
        direction = "we owe" if v["balance"] < 0 else ("owes us" if v["balance"] > 0 else "settled")
        alerts.append(_alert(
            "vendor_balance", "high" if abs(v["balance"]) >= VENDOR_HIGH_BALANCE else "medium",
            f"Large ledger balance: {v['party_name'] or v['party_id']}",
            f"Ledger balance {v['balance']:,.2f} ({direction}; {v['party_type']}). Sign convention inferred "
            "from treasuryEffect; purchase documents are not posted to the ledger, so this is unreconciled.",
            entity_id=v["party_id"], value=v["balance"], threshold=VENDOR_HIGH_BALANCE,
        ))
    vendor_note = (
        f"Top {VENDOR_ALERT_TOP_N} supplier/importer ledger accounts by absolute balance, per (partyId, "
        f"partyType), with |balance| >= {VENDOR_MIN_BALANCE:,.0f}; "
        f"|balance| >= {VENDOR_HIGH_BALANCE:,.0f} is high severity."
    )
    if mixed_parties:
        vendor_note += (
            f" {len(mixed_parties)} parties ({', '.join(mixed_parties)}) carry an opening balance and settlements "
            "under BOTH 'supplier' and 'importer' on the same dates, which looks like a duplicated account; their "
            "two balances are kept separate here and need checking (the Phase 7 ranking sums them)."
        )
    check("vendor_balance", before,
          vendor_note if vendors is not None else "Raw backup unavailable: ledger not read.",
          status=None if vendors is not None else "not_computable")

    # Revenue concentration
    before = len(alerts)
    top = get_top_customers(conn, limit=1)
    share = top["top_customer_share_pct"]
    if share is not None and share > CONCENTRATION_MEDIUM_PCT:
        c = top["customers"][0]
        alerts.append(_alert(
            "revenue_concentration", "high" if share > CONCENTRATION_HIGH_PCT else "medium",
            "Single-customer revenue dependence",
            f"Customer {c['customer_name'] or c['customer_key']} accounts for {share:.2f}% of revenue "
            f"({c['monetary']:,.2f} of {top['total_revenue']:,.2f}) over {c['frequency']} invoices. "
            "Losing this one account would remove most sales.",
            entity_id=c["customer_key"], value=share, threshold=CONCENTRATION_HIGH_PCT,
        ))
    check("revenue_concentration", before, f"Top customer share of revenue > {CONCENTRATION_MEDIUM_PCT:g}%; "
          f"> {CONCENTRATION_HIGH_PCT:g}% is high severity.")

    details = {"anomalies": anomalies, "discounts": discounts, "at_risk_customers": at_risk_block}
    return alerts, checks, details


def get_alerts(
    conn: sqlite3.Connection,
    type: str | None = None,  # noqa: A002 - mirrors the query parameter name
    severity: str | None = None,
    cover_days: int = DEFAULT_COVER_DAYS,
    backup_path: str | Path | None = None,
) -> dict[str, Any]:
    """T9.1/T9.2: All rule-based alerts, optionally filtered by type and severity."""
    if type is not None and type not in ALERT_TYPES:
        raise ValueError(f"Invalid type {type!r}; expected one of {ALERT_TYPES}")
    if severity is not None and severity not in SEVERITIES:
        raise ValueError(f"Invalid severity {severity!r}; expected one of {SEVERITIES}")

    alerts, checks, details = _build_alerts(conn, cover_days, backup_path)
    rank = {s: i for i, s in enumerate(SEVERITIES)}
    alerts.sort(key=lambda a: (rank[a["severity"]], ALERT_TYPES.index(a["type"]), a["date"] or "", a["entity_id"] or ""))
    selected = [a for a in alerts if (type is None or a["type"] == type)
                and (severity is None or a["severity"] == severity)]

    return {
        "type": type,
        "severity": severity,
        "total_alerts": len(selected),
        "counts_by_type": {t: sum(1 for a in alerts if a["type"] == t) for t in ALERT_TYPES},
        "counts_by_severity": {s: sum(1 for a in alerts if a["severity"] == s) for s in SEVERITIES},
        "alerts": selected,
        "checks": [c for c in checks if type is None or c["type"] == type],
        "anomaly_summary": {k: v for k, v in details["anomalies"].items() if k != "anomalous_days"},
        "discount_summary": {k: v for k, v in details["discounts"].items() if k != "flagged"},
        "at_risk_customers": details["at_risk_customers"],
        "caveats": [
            "counts_by_type and counts_by_severity are over all alerts, before the type/severity filter.",
            "Sales figures cover the 171 non-cancelled customer invoices only; importer invoices are excluded "
            "pending the open importer-classification question.",
        ],
    }


# ---------------------------------------------------------------- T9.3 recommendations


def _raw_invoice_metrics(backup_path: str | Path | None) -> dict[str, int] | None:
    inv = _get_raw_store("invoices", None, backup_path)
    if inv is None or inv.empty:
        return None
    items = [it for its in inv["items"] if isinstance(its, list) for it in its if isinstance(it, dict)]
    sales = filter_sales_invoices(inv)
    return {
        "sales_invoices": int(len(sales)),
        "sales_id_empty": int((sales["salesId"].fillna("").astype(str).str.strip() == "").sum()),
        "items": len(items),
        "items_manual_no_product": sum(
            1 for it in items if it.get("manual") is True and not str(it.get("productId") or "").strip()),
        "items_zero_cost": sum(1 for it in items if float(it.get("costPrice") or 0) == 0),
    }


def _low_stock_unset(backup_path: str | Path | None) -> tuple[int, int] | None:
    products = _get_raw_store("products", None, backup_path)
    if products is None or "lowStock" not in products.columns:
        return None
    low = pd.to_numeric(products["lowStock"], errors="coerce").fillna(0.0)
    return int((low <= 0).sum()), int(len(products))


def get_recommendations(conn: sqlite3.Connection, backup_path: str | Path | None = None) -> dict[str, Any]:
    """T9.3: Recommendations, each backed by a figure measured live from the warehouse or raw backup."""
    raw = _raw_invoice_metrics(backup_path)
    branch = get_sales_by_branch(conn)
    top = get_top_customers(conn, limit=1)
    phones = conn.execute(
        "SELECT SUM(CASE WHEN TRIM(COALESCE(phone, '')) != '' THEN 1 ELSE 0 END), COUNT(*) FROM Dim_Supplier"
    ).fetchone()
    low = _low_stock_unset(backup_path)
    pct = lambda a, b: round(a / b * 100.0, 2) if a is not None and b else None  # noqa: E731

    recs = [
        {
            "id": "R1", "priority": "high", "area": "data_capture",
            "title": "Link every invoice line to a catalog product",
            "detected": 'Every invoice line is typed by hand with no link to a product.',
            "why_it_matters": 'Without the link, sales per product, stock deduction on sale and restock planning only work for the few items whose names happen to match.',
            "evidence": {
                "scope": "all invoice line items (sales and purchase documents)",
                "items": raw and raw["items"],
                "items_manual_without_product_id": raw and raw["items_manual_no_product"],
                "share_pct": pct(raw and raw["items_manual_no_product"], raw and raw["items"]),
            },
            "action": "Make product selection mandatory on the invoice screen (productId required, free-text only "
                      "as an exception). This unlocks product sales, stock decrement on sale and restock planning "
                      "beyond the 11 name-matched products.",
        },
        {
            "id": "R2", "priority": "high", "area": "data_capture",
            "title": "Capture cost at the time of sale",
            "detected": 'No invoice line records what the item cost.',
            "why_it_matters": 'Gross profit, margins and below-cost sales cannot be measured at all.',
            "evidence": {
                "scope": "all invoice line items (sales and purchase documents)",
                "items": raw and raw["items"],
                "items_with_zero_cost_price": raw and raw["items_zero_cost"],
                "gross_profit_computable": False,
            },
            "action": "Store the product cost on each sold line (copied from the catalog when the line is "
                      "created). Without it gross profit and below-cost sales cannot be measured.",
        },
        {
            "id": "R3", "priority": "high", "area": "commercial_risk",
            "title": "Reduce dependence on a single customer",
            "detected": 'One customer accounts for most of the revenue.',
            "why_it_matters": 'If this customer slows down or leaves, most of the sales go with them.',
            "evidence": {
                "top_customer_key": top["customers"][0]["customer_key"] if top["customers"] else None,
                "top_customer_revenue": top["customers"][0]["monetary"] if top["customers"] else None,
                "total_revenue": top["total_revenue"],
                "top_customer_share_pct": top["top_customer_share_pct"],
            },
            "action": "Put a named account plan around this customer (terms, credit, relationship owner) and set a "
                      f"target to grow the other {max(top['customers_with_sales'] - 1, 0)} buying customers' share.",
        },
        {
            "id": "R4", "priority": "medium", "area": "data_capture",
            "title": "Require a branch on every sales invoice",
            "detected": 'A large share of sales invoices has no branch.',
            "why_it_matters": 'Branch comparisons are distorted while this much revenue is unassigned.',
            "evidence": {
                "unassigned_invoices": branch["unassigned_orders"],
                "invoices": branch["total_orders"],
                "unassigned_revenue": branch["unassigned_revenue"],
                "unassigned_share_pct": branch["unassigned_share_pct"],
            },
            "action": "Make branchId mandatory (default to the user's branch). Branch comparisons are unreliable "
                      "while this share of revenue is unassigned.",
        },
        {
            "id": "R5", "priority": "medium", "area": "data_capture",
            "title": "Record the sales rep on each invoice",
            "detected": 'No sales invoice records which sales rep made the sale.',
            "why_it_matters": 'Rep performance and commissions cannot be analysed.',
            "evidence": {
                "scope": "non-cancelled customer sales invoices",
                "invoices": raw and raw["sales_invoices"],
                "invoices_without_sales_id": raw and raw["sales_id_empty"],
                "share_pct": pct(raw and raw["sales_id_empty"], raw and raw["sales_invoices"]),
            },
            "action": "Make salesId required for customer invoices so rep performance and commissions can be "
                      "analysed.",
        },
        {
            "id": "R6", "priority": "medium", "area": "inventory",
            "title": "Set real reorder thresholds (lowStock)",
            "detected": 'No product has a reorder threshold configured.',
            "why_it_matters": "Low-stock alerts depend on an assumed number of cover days instead of the business's own limits.",
            "evidence": {
                "products": low[1] if low else None,
                "products_with_low_stock_unset": low[0] if low else None,
            },
            "action": "Set lowStock per product (start with the 11 products that have measured demand) so stock "
                      "alerts stop depending on an assumed cover_days.",
        },
        {
            "id": "R7", "priority": "low", "area": "data_quality",
            "title": "Fix supplier contact data",
            "detected": 'Most suppliers have a placeholder or invalid phone number.',
            "why_it_matters": 'Suppliers with large balances may be hard to reach to settle or reorder.',
            "evidence": {
                "suppliers": int(phones[1] or 0),
                "suppliers_with_valid_phone": int(phones[0] or 0),
                "share_pct": pct(int(phones[0] or 0), int(phones[1] or 0)),
            },
            "action": "Replace placeholder phone numbers (e.g. '010000', '111111') starting with the vendors that "
                      "carry the largest ledger balances.",
        },
    ]
    caveats = ["Each recommendation's evidence is computed live; null evidence means the raw backup was unavailable."]
    return {"count": len(recs), "recommendations": recs, "caveats": caveats}
