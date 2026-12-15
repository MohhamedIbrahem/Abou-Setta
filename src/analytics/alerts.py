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
from src.analytics.rfm import dominant_history_account, compute_rfm, get_customer_segments, get_top_customers
from src.clean import filter_sales_invoices
from src.analytics.suppliers import _ledger

ANOMALY_Z_THRESHOLD = 2.0
ANOMALY_HIGH_Z = 3.0
DISCOUNT_RATIO_THRESHOLD = 0.20
DISCOUNT_HIGH_RATIO = 0.50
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


def _discount_reasons(backup_path: str | Path | None) -> dict[str, str] | None:
    """invoice id -> discountReason text from the raw backup (the warehouse does not keep it)."""
    inv = _get_raw_store("invoices", None, backup_path)
    if inv is None or "discountReason" not in inv.columns:
        return None
    return {str(i): str(r or "") for i, r in zip(inv["id"], inv["discountReason"])}


def _vendor_balances(
    conn: sqlite3.Connection, backup_path: str | Path | None
) -> tuple[list[dict[str, Any]], list[str]] | None:
    """Every vendor ledger account with |balance| >= VENDOR_MIN_BALANCE, largest first, plus ids booked under >1
    partyType.

    Balances are summed per partyId across 'supplier' and 'importer' rows, the same rule the supplier ranking uses,
    so alerts and ranking always agree. Parties booked under both types are listed so the possible duplicate can be
    checked.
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
    types = ledger.groupby("partyId")["partyType"].agg(lambda s: ",".join(sorted(set(s))))
    grouped = ledger.groupby("partyId")["amount"].sum()
    grouped = grouped.loc[grouped.abs() >= VENDOR_MIN_BALANCE]
    grouped = grouped.reindex(grouped.abs().sort_values(ascending=False).index)
    rows = [
        {"party_id": str(pid), "party_name": str(names.get(pid, "") or ""), "party_type": types[pid],
         "balance": round(float(bal), 2), "mixed_types": str(pid) in mixed}
        for pid, bal in grouped.items()
    ]
    return rows, mixed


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
    reasons = _discount_reasons(backup_path)
    for f in discounts["flagged"]:
        ratio = f["discount_ratio_pct"]
        reason = (reasons or {}).get(f["invoice_key"], "").strip()
        alerts.append(_alert(
            "large_discount", "high" if ratio >= DISCOUNT_HIGH_RATIO * 100 and not reason else "medium",
            f"Large discount on {f['invoice_number']}",
            f"Discount {f['discount']:,.2f} on subtotal {f['subtotal']:,.2f} ({ratio:.2f}%), invoice total "
            f"{f['total']:,.2f}. "
            + (f"Reason recorded: \u201c{reason}\u201d. Check it was approved." if reason
               else "No reason recorded: check who approved it."),
            entity_id=f["invoice_key"], date=f["date"], value=ratio,
            threshold=discounts["ratio_threshold_pct"],
        ))
    check("large_discount", before, f"discount / subtotal > {DISCOUNT_RATIO_THRESHOLD:.0%}; "
          f">= {DISCOUNT_HIGH_RATIO:.0%} with no recorded reason is high severity; with a reason it is medium.")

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
    big = [v for v in vendors or [] if abs(v["balance"]) >= VENDOR_HIGH_BALANCE]
    rest = [v for v in vendors or [] if abs(v["balance"]) < VENDOR_HIGH_BALANCE]
    for v in big:
        direction = "we owe" if v["balance"] < 0 else "owes us"
        alerts.append(_alert(
            "vendor_balance", "high",
            f"Large ledger balance: {v['party_name'] or v['party_id']}",
            f"Ledger balance {v['balance']:,.2f} ({direction}; {v['party_type']}). Sign convention: negative = the "
            "business owes the vendor. Purchase documents are not posted to the ledger, so this is unreconciled."
            + (" This party is booked as both supplier and importer; check for a duplicated account."
               if v["mixed_types"] else ""),
            entity_id=v["party_id"], value=v["balance"], threshold=VENDOR_HIGH_BALANCE,
        ))
    if rest:
        owed = round(sum(v["balance"] for v in rest if v["balance"] < 0), 2)
        alerts.append(_alert(
            "vendor_balance", "medium",
            f"{len(rest)} more vendors with balances over {VENDOR_MIN_BALANCE:,.0f}",
            f"{len(rest)} vendor accounts have |balance| between {VENDOR_MIN_BALANCE:,.0f} and "
            f"{VENDOR_HIGH_BALANCE:,.0f} (we owe {-owed:,.2f} across them). The largest: "
            + "; ".join(f"{v['party_name'] or v['party_id']} {v['balance']:,.0f}" for v in rest[:5])
            + ". See Suppliers, sorted by balance, for the full list.",
            entity_id=None, value=float(len(rest)), threshold=VENDOR_MIN_BALANCE,
        ))
    vendor_note = (
        f"Every supplier/importer ledger account with |balance| >= {VENDOR_MIN_BALANCE:,.0f}, summed per vendor "
        f"(same rule as the supplier ranking). |balance| >= {VENDOR_HIGH_BALANCE:,.0f} gets its own high alert; "
        "the rest are grouped in one medium alert."
    )
    if mixed_parties:
        vendor_note += (
            f" {len(mixed_parties)} parties ({', '.join(mixed_parties)}) carry an opening balance and settlements "
            "under BOTH 'supplier' and 'importer' on the same dates, which looks like a duplicated account; their "
            "balance is summed here and needs checking."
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
        dom = dominant_history_account(conn)
        alerts.append(_alert(
            "revenue_concentration", "high" if share > CONCENTRATION_HIGH_PCT else "medium",
            "Single-customer revenue dependence",
            f"Customer {c['customer_name'] or c['customer_key']} accounts for {share:.2f}% of revenue "
            f"({c['monetary']:,.2f} of {top['total_revenue']:,.2f}) over {c['frequency']} invoices. "
            "Losing this one account would remove most sales."
            + (" Note: this account also holds almost all invoices before the main customer base started, so it may "
               "be a shared or back-filled account; confirm before acting." if dom and dom["flagged"]
               and dom["customer_key"] == c["customer_key"] else ""),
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


def _importer_evidence(backup_path: str | Path | None) -> dict[str, Any] | None:
    """Facts that bear on whether 'importer' invoices are purchases or wholesale sales (owner must decide)."""
    inv = _get_raw_store("invoices", None, backup_path)
    led = _get_raw_store("ledger", None, backup_path)
    mov = _get_raw_store("inventoryMovements", None, backup_path)
    if inv is None or inv.empty:
        return None
    imp = inv.loc[inv["accountPartyType"] == "importer"]
    live = imp.loc[imp["status"].fillna("") != "cancelled"]
    receipts = [str(pm.get("receiptNumber") or "") for pms in imp["payments"] if isinstance(pms, list)
                for pm in pms if isinstance(pm, dict)]
    settle = (led.loc[(led["partyType"] == "importer") & (led["kind"] == "settlement")]
              if led is not None and "treasuryEffect" in led.columns else None)
    refs = set(mov["reference"].astype(str)) if mov is not None and "reference" in mov.columns else set()
    applied = imp.loc[imp["stockApplied"] == True]  # noqa: E712
    return {
        "importer_invoices": int(len(live)),
        "importer_invoice_total": round(float(pd.to_numeric(live["total"], errors="coerce").sum()), 2),
        "payments": len(receipts),
        "collection_receipts": sum(1 for r in receipts if r.startswith("COL-")),
        "settlements": int(len(settle)) if settle is not None else None,
        "settlements_cash_in": int((pd.to_numeric(settle["treasuryEffect"], errors="coerce") > 0).sum())
        if settle is not None else None,
        "stock_applied_invoices": int(len(applied)),
        "stock_applied_with_movement": int(sum(1 for i, n in zip(applied["id"], applied["number"])
                                               if str(i) in refs or str(n) in refs)),
    }


def _sale_stock_movements(backup_path: str | Path | None) -> tuple[int, int] | None:
    mov = _get_raw_store("inventoryMovements", None, backup_path)
    if mov is None or "type" not in mov.columns:
        return None
    types = mov["type"].fillna("").astype(str)
    return int(types.str.contains("sale|invoice", case=False, regex=True).sum()), int(len(mov))


def _expense_dates(backup_path: str | Path | None) -> tuple[int, int] | None:
    exp = _get_raw_store("expenses", None, backup_path)
    if exp is None:
        return None
    has_date = [c for c in ("date", "expenseDate", "businessDate") if c in exp.columns]
    dated = int(exp[has_date[0]].notna().sum()) if has_date else 0
    return dated, int(len(exp))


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
    importer = _importer_evidence(backup_path)
    dominant = dominant_history_account(conn)
    sale_moves = _sale_stock_movements(backup_path)
    exp_dates = _expense_dates(backup_path)
    vendor_result = _vendor_balances(conn, backup_path)
    vendors = vendor_result[0] if vendor_result is not None else None
    pct = lambda a, b: round(a / b * 100.0, 2) if a is not None and b else None  # noqa: E731
    shared = bool(dominant and dominant["flagged"] and top["customers"]
                  and dominant["customer_key"] == top["customers"][0]["customer_key"])

    we_owe = (round(-sum(v["balance"] for v in vendors if v["balance"] < 0), 2) if vendors is not None else None)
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
            "title": "Capture cost at the time of sale, and the business date of each expense",
            "detected": "No invoice line records what the item cost, and expenses carry only the time they were "
                        "typed in.",
            "why_it_matters": "Gross profit, margins and below-cost sales cannot be measured, and revenue minus "
                              "expenses per period is approximate.",
            "evidence": {
                "scope": "all invoice line items (sales and purchase documents)",
                "items": raw and raw["items"],
                "items_with_zero_cost_price": raw and raw["items_zero_cost"],
                "gross_profit_computable": False,
                "expenses": exp_dates[1] if exp_dates else None,
                "expenses_with_business_date": exp_dates[0] if exp_dates else None,
            },
            "action": "Store the product cost on each sold line (copied from the catalog when the line is "
                      "created), and add an expense date (and branch) field on the expense screen.",
        },
        {
            "id": "R3", "priority": "high", "area": "commercial_risk",
            "title": ("Check whether the top customer is a shared or back-filled account" if shared
                      else "Reduce dependence on a single customer"),
            "detected": ("One account holds most of the revenue and almost all of the early sales history."
                         if shared else 'One customer accounts for most of the revenue.'),
            "why_it_matters": ("If this is a cash/walk-in account or history typed in under one name, the "
                               "concentration, the Champion segment and the early trend describe data entry, not "
                               "a customer." if shared else
                               'If this customer slows down or leaves, most of the sales go with them.'),
            "evidence": {
                "top_customer_key": top["customers"][0]["customer_key"] if top["customers"] else None,
                "top_customer_revenue": top["customers"][0]["monetary"] if top["customers"] else None,
                "total_revenue": top["total_revenue"],
                "top_customer_share_pct": top["top_customer_share_pct"],
                "early_cutoff": dominant["early_cutoff"] if dominant else None,
                "account_early_invoices": dominant["account_early_invoices"] if dominant else None,
                "early_invoices": dominant["early_invoices"] if dominant else None,
                "account_early_share_pct": dominant["account_early_share_pct"] if dominant else None,
            },
            "action": ("Confirm with the owner who this account is. If it is shared, record the real customer on new "
                       "invoices and read concentration and segments without it; if it is one real buyer, put an "
                       "account plan around them." if shared else
                       "Put a named account plan around this customer (terms, credit, relationship owner) and set a "
                       f"target to grow the other {max(top['customers_with_sales'] - 1, 0)} buying customers' share."),
        },
        {
            "id": "R4", "priority": "medium", "area": "data_capture",
            "title": "Require a branch and a sales rep on every sales invoice",
            "detected": "A large share of sales invoices has no branch, and none records the sales rep.",
            "why_it_matters": "Branch comparisons are distorted while this much revenue is unassigned, and rep "
                              "performance and commissions cannot be analysed.",
            "evidence": {
                "unassigned_invoices": branch["unassigned_orders"],
                "invoices": branch["total_orders"],
                "unassigned_revenue": branch["unassigned_revenue"],
                "unassigned_share_pct": branch["unassigned_share_pct"],
                "invoices_without_sales_id": raw and raw["sales_id_empty"],
                "sales_id_empty_share_pct": pct(raw and raw["sales_id_empty"], raw and raw["sales_invoices"]),
            },
            "action": "Make branchId (default to the user's branch) and salesId required on customer invoices.",
        },
        {
            "id": "R5", "priority": "high", "area": "business_definition",
            "title": "Confirm what an importer invoice is (purchase or wholesale sale)",
            "detected": "Importer invoices are treated as purchases and left out of sales, but their payments and "
                        "settlements look like money coming in.",
            "why_it_matters": "If they are wholesale sales, revenue and every sales figure are understated several "
                              "times over; if they are purchases, supplier costs come from unverified prices.",
            "evidence": importer or {},
            "action": "The owner confirms how importer invoices are used. Until then, sales figures cover customer "
                      "invoices only, as the dashboard states.",
        },
        {
            "id": "R6", "priority": "high", "area": "inventory",
            "title": "Reduce stock when a sale is made, and set real reorder thresholds",
            "detected": "No sale has ever reduced stock (movements are purchases and edits only), and no product has "
                        "a reorder threshold.",
            "why_it_matters": "On-hand quantities, days of cover and excess-stock signals are overstated, so pausing "
                              "orders on them can cause stock-outs; low-stock alerts rely on an assumed cover.",
            "evidence": {
                "sale_movements": sale_moves[0] if sale_moves else None,
                "movements": sale_moves[1] if sale_moves else None,
                "products": low[1] if low else None,
                "products_with_low_stock_unset": low[0] if low else None,
            },
            "action": "Post a stock-out for every sold line (needs R1) and set lowStock per product. Until then, "
                      "count stock physically before changing any order.",
        },
        {
            "id": "R7", "priority": "high", "area": "finance",
            "title": "Reconcile the largest supplier balances and fix supplier contacts",
            "detected": "Many vendor ledger accounts carry large balances, some with no purchase documents, and most "
                        "suppliers have a placeholder phone number.",
            "why_it_matters": "These are likely real payables: without reconciliation the business does not know "
                              "what it owes, and the vendors may be hard to reach to settle.",
            "evidence": {
                "vendors_over_threshold": len(vendors) if vendors is not None else None,
                "threshold": VENDOR_MIN_BALANCE,
                "we_owe_total": we_owe,
                "largest_balance": vendors[0]["balance"] if vendors else None,
                "suppliers": int(phones[1] or 0),
                "suppliers_with_valid_phone": int(phones[0] or 0),
                "share_pct": pct(int(phones[0] or 0), int(phones[1] or 0)),
            },
            "action": "Reconcile vendors (Suppliers page, sorted by balance) against their statements, starting with "
                      "balances over 300,000, post purchase documents to the ledger, and replace placeholder phones "
                      "(e.g. '010000') for those vendors first.",
        },
    ]
    order = {"high": 0, "medium": 1, "low": 2}
    recs.sort(key=lambda r: order[r["priority"]])
    caveats = ["Each recommendation's evidence is computed live; null evidence means the raw backup was unavailable."]
    return {"count": len(recs), "recommendations": recs, "caveats": caveats}
