"""Phase 7 supplier and importer performance analytics.

Purchase volume and weekly trends come from Fact_Purchases. Document counts, data-entry lag and
ledger balances need fields the warehouse does not keep (document ids, createdAt, ledger), so they
are read from the raw backup the same way Phase 5 reads expenses and returns.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd

from src.analytics.kpis import _get_raw_store, _iso_week_key

CHANNELS: tuple[str, ...] = ("supplier_purchase", "importer_invoice")

SUPPLIER_CAVEATS: tuple[str, ...] = (
    "The two channels are NOT interchangeable. supplier_purchase rows come from supplierPurchases with a "
    "real productId and unitCost. importer_invoice rows come from importer invoices, are keyed by manual "
    "item name only, and their unit price is NOT a verified cost.",
    "The direction of the importer_invoice channel is unverified: importer invoice payments are 'COL-' "
    "collection receipts, and importer ledger settlements bring cash in (positive treasuryEffect). Both "
    "suggest these may be wholesale sales TO importers rather than purchases. Business confirmation is needed.",
    "True supplier lead time is unavailable: there are no purchase-order or goods-receipt dates. "
    "data_entry_lag_days = createdAt (UTC date) - invoiceDate. It measures how quickly a document was typed "
    "in, not procurement lead time, and is 0 for most documents.",
    "ledger_balance is the signed sum of the vendor's ledger rows: negative = the business owes the vendor "
    "(payable), positive = the vendor owes the business (receivable). This convention is inferred from "
    "treasuryEffect: settlements that pay cash out carry positive amounts. The ledger holds only opening "
    "balances, settlements and one return; purchase documents are not posted to it, so the balance is not "
    "reconciled against purchase volume. It is null for vendors with no ledger rows.",
    "Fact_Purchases includes 2 cancelled supplierPurchases (11,775.00) but excludes the 10 cancelled importer "
    "invoices, so cancellation handling is inconsistent between channels (see cancelled_* fields).",
    "4 invoices with accountPartyType='supplier' (3 active, 5,550.00) are not in Fact_Purchases and are "
    "not counted here.",
    "Only 15 of 106 supplier phone numbers are valid Egyptian mobiles; the rest are placeholders such as "
    "'010000' or '111111'. This is a contactability gap and is not repaired.",
)


class SupplierNotFoundError(LookupError):
    """Raised when a requested supplier_id does not exist in Dim_Supplier."""


def _to_day(series: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(series, format="mixed", utc=True, errors="coerce")
    return parsed.dt.tz_localize(None).dt.normalize()


def _text(value: object) -> str:
    return "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value).strip()


def _non_empty(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def _vendor_documents(backup_path: str | Path | None) -> pd.DataFrame | None:
    """One row per purchase document that feeds Fact_Purchases, tagged by channel; None if no backup."""
    sp = _get_raw_store("supplierPurchases", None, backup_path)
    inv = _get_raw_store("invoices", None, backup_path)
    if sp is None or inv is None:
        return None

    frames: list[pd.DataFrame] = []
    if not sp.empty:
        frames.append(
            pd.DataFrame(
                {
                    "vendor_id": _non_empty(sp["supplierId"]),
                    "document_id": sp["id"].astype(str),
                    "document_number": _non_empty(sp.get("number", pd.Series("", index=sp.index))),
                    "channel": "supplier_purchase",
                    "invoice_date": _to_day(sp["invoiceDate"]),
                    "created_date": _to_day(sp["createdAt"]),
                    "total": pd.to_numeric(sp["total"], errors="coerce").fillna(0.0),
                    "cancelled": _non_empty(sp.get("status", pd.Series("", index=sp.index))) == "cancelled",
                }
            )
        )
    if not inv.empty:
        imp = inv.loc[(inv["accountPartyType"] == "importer") & (inv["status"] != "cancelled")]
        supplier_id = _non_empty(imp.get("supplierId", pd.Series("", index=imp.index)))
        vendor_id = supplier_id.where(supplier_id != "", _non_empty(imp["customerId"]))
        frames.append(
            pd.DataFrame(
                {
                    "vendor_id": vendor_id,
                    "document_id": imp["id"].astype(str),
                    "document_number": _non_empty(imp.get("number", pd.Series("", index=imp.index))),
                    "channel": "importer_invoice",
                    "invoice_date": _to_day(imp["invoiceDate"]),
                    "created_date": _to_day(imp["createdAt"]),
                    "total": pd.to_numeric(imp["total"], errors="coerce").fillna(0.0),
                    "cancelled": False,
                }
            )
        )
    if not frames:
        return pd.DataFrame(
            columns=["vendor_id", "document_id", "document_number", "channel", "invoice_date",
                     "created_date", "total", "cancelled", "data_entry_lag_days"]
        )
    docs = pd.concat(frames, ignore_index=True)
    docs["data_entry_lag_days"] = (docs["created_date"] - docs["invoice_date"]).dt.days
    return docs


def _ledger(backup_path: str | Path | None) -> pd.DataFrame | None:
    ledger = _get_raw_store("ledger", None, backup_path)
    if ledger is None:
        return None
    if ledger.empty:
        return pd.DataFrame(columns=["partyId", "partyType", "amount", "kind", "source", "date", "treasuryEffect"])
    out = ledger.copy()
    out["partyId"] = _non_empty(out["partyId"])
    out["amount"] = pd.to_numeric(out["amount"], errors="coerce").fillna(0.0)
    return out


def _balance_direction(balance: float | None) -> str | None:
    if balance is None:
        return None
    if balance < 0:
        return "payable"
    if balance > 0:
        return "receivable"
    return "settled"


def _lag_summary(lags: pd.Series) -> dict[str, Any]:
    clean = lags.dropna()
    if clean.empty:
        return {"documents": 0, "zero_lag_documents": 0, "mean_days": None, "median_days": None, "max_days": None}
    return {
        "documents": int(len(clean)),
        "zero_lag_documents": int((clean == 0).sum()),
        "mean_days": round(float(clean.mean()), 2),
        "median_days": round(float(clean.median()), 2),
        "max_days": int(clean.max()),
    }


def _purchase_lines(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql_query(
        "SELECT supplier_key, source, COUNT(*) AS line_count, COALESCE(SUM(amount), 0.0) AS line_amount "
        "FROM Fact_Purchases GROUP BY supplier_key, source",
        conn,
    )


def get_supplier_ranking(
    conn: sqlite3.Connection,
    include_inactive: bool = False,
    backup_path: str | Path | None = None,
    sort_by: str = "purchases",
) -> dict[str, Any]:
    """T7.2: Rank vendors by purchase volume (or by |ledger balance|) with documents, balance and channel.

    Vendors with ledger entries but no purchase documents are listed by default: they carry some of the largest
    balances. include_inactive adds vendors with neither purchases nor ledger entries.
    """
    if sort_by not in ("purchases", "balance"):
        raise ValueError("sort_by must be 'purchases' or 'balance'")
    vendors = pd.read_sql_query(
        "SELECT supplier_key, supplier_name, type, phone FROM Dim_Supplier", conn
    )
    lines = _purchase_lines(conn)
    docs = _vendor_documents(backup_path)
    ledger = _ledger(backup_path)

    line_by_vendor = lines.groupby("supplier_key")[["line_count", "line_amount"]].sum()
    channel_by_vendor = lines.groupby("supplier_key")["source"].agg(lambda s: ",".join(sorted(set(s))))
    ledger_by_vendor = (
        ledger.groupby("partyId")["amount"].agg(["size", "sum"]) if ledger is not None else None
    )
    docs_by_vendor = docs.groupby("vendor_id") if docs is not None else None

    rows: list[dict[str, Any]] = []
    for v in vendors.to_dict(orient="records"):
        key = str(v["supplier_key"])
        active = key in line_by_vendor.index
        in_ledger = ledger_by_vendor is not None and key in ledger_by_vendor.index
        if not active and not in_ledger and not include_inactive:
            continue
        row: dict[str, Any] = {
            "supplier_id": key,
            "supplier_name": str(v["supplier_name"] or ""),
            "supplier_type": str(v["type"] or ""),
            "channel": channel_by_vendor.get(key) if active else None,
            "purchase_amount": round(float(line_by_vendor.at[key, "line_amount"]), 2) if active else 0.0,
            "line_count": int(line_by_vendor.at[key, "line_count"]) if active else 0,
            "document_count": None,
            "cancelled_document_count": None,
            "cancelled_amount": None,
            "mean_data_entry_lag_days": None,
            "ledger_entries": None,
            "ledger_balance": None,
            "balance_direction": None,
            "has_valid_phone": bool(str(v["phone"] or "").strip()),
        }
        if docs_by_vendor is not None:
            vd = docs_by_vendor.get_group(key) if key in docs_by_vendor.groups else docs.iloc[0:0]
            row["document_count"] = int(len(vd))
            row["cancelled_document_count"] = int(vd["cancelled"].sum())
            row["cancelled_amount"] = round(float(vd.loc[vd["cancelled"], "total"].sum()), 2)
            row["mean_data_entry_lag_days"] = _lag_summary(vd["data_entry_lag_days"])["mean_days"]
        if ledger_by_vendor is not None:
            row["ledger_entries"] = int(ledger_by_vendor.at[key, "size"]) if key in ledger_by_vendor.index else 0
            if key in ledger_by_vendor.index:
                row["ledger_balance"] = round(float(ledger_by_vendor.at[key, "sum"]), 2)
                row["balance_direction"] = _balance_direction(row["ledger_balance"])
        rows.append(row)

    if sort_by == "balance":
        rows.sort(key=lambda r: (-abs(r["ledger_balance"] or 0.0), r["supplier_id"]))
    else:
        rows.sort(key=lambda r: (-r["purchase_amount"], -abs(r["ledger_balance"] or 0.0), r["supplier_id"]))
    for rank, r in enumerate(rows, start=1):
        r["rank"] = rank

    channel_sets = {ch: set(lines.loc[lines["source"] == ch, "supplier_key"]) for ch in CHANNELS}
    channels: list[dict[str, Any]] = []
    for ch in CHANNELS:
        ch_lines = lines.loc[lines["source"] == ch]
        ch_docs = docs.loc[docs["channel"] == ch] if docs is not None else None
        channels.append(
            {
                "channel": ch,
                "vendors": len(channel_sets[ch]),
                "line_count": int(ch_lines["line_count"].sum()),
                "line_amount": round(float(ch_lines["line_amount"].sum()), 2),
                "document_count": int(len(ch_docs)) if ch_docs is not None else None,
                "document_total": round(float(ch_docs["total"].sum()), 2) if ch_docs is not None else None,
                "cancelled_documents_included": int(ch_docs["cancelled"].sum()) if ch_docs is not None else None,
                "cancelled_amount_included": (
                    round(float(ch_docs.loc[ch_docs["cancelled"], "total"].sum()), 2) if ch_docs is not None else None
                ),
                "cost_verified": ch == "supplier_purchase",
                "data_entry_lag": _lag_summary(ch_docs["data_entry_lag_days"]) if ch_docs is not None else None,
            }
        )

    active_vendors = set().union(*channel_sets.values())
    ledger_balances = ledger_by_vendor["sum"] if ledger_by_vendor is not None else None
    caveats = list(SUPPLIER_CAVEATS)
    if docs is None or ledger is None:
        caveats.append(
            "Raw backup unavailable: document counts, data_entry_lag_days and ledger balances are null."
        )

    return {
        "vendors_total": int(len(vendors)),
        "vendors_with_transactions": len(active_vendors),
        "vendors_without_transactions": int(len(vendors)) - len(active_vendors),
        "vendors_ledger_only": sum(1 for r in rows if r["purchase_amount"] == 0.0 and (r["ledger_entries"] or 0) > 0),
        "sort_by": sort_by,
        "channel_overlap_vendors": len(channel_sets["supplier_purchase"] & channel_sets["importer_invoice"]),
        "valid_phone_count": int(sum(bool(str(p or "").strip()) for p in vendors["phone"])),
        "combined_line_amount": round(float(lines["line_amount"].sum()), 2),
        "combined_line_count": int(lines["line_count"].sum()),
        "ledger_parties": int(ledger["partyId"].nunique()) if ledger is not None else None,
        "ledger_payable_total": (
            round(float(-ledger_balances[ledger_balances < 0].sum()), 2) if ledger_balances is not None else None
        ),
        "ledger_receivable_total": (
            round(float(ledger_balances[ledger_balances > 0].sum()), 2) if ledger_balances is not None else None
        ),
        "channels": channels,
        "vendors": rows,
        "caveats": caveats,
    }


def get_purchase_trend(conn: sqlite3.Connection, supplier_id: str | None = None) -> dict[str, Any]:
    """T7.1: ISO-weekly purchase lines and amounts from Fact_Purchases, split by source channel."""
    if supplier_id is not None:
        _require_supplier(conn, supplier_id)

    params: list[Any] = []
    join_filter = ""
    if supplier_id is not None:
        join_filter = "AND f.supplier_key = ?"
        params.append(supplier_id)
    rows = conn.execute(
        f"""
        SELECT d.date, f.source, COUNT(f.supplier_key) AS line_count, COALESCE(SUM(f.amount), 0.0) AS amount
        FROM Dim_Date AS d
        LEFT JOIN Fact_Purchases AS f ON f.date_key = d.date_key {join_filter}
        GROUP BY d.date, f.source
        ORDER BY d.date
        """,
        params,
    ).fetchall()

    buckets: dict[tuple[int, int, str], dict[str, Any]] = {}
    for r in rows:
        wk = _iso_week_key(str(r[0]))
        bucket = buckets.setdefault(wk, {f"{ch}_{m}": 0 for ch in CHANNELS for m in ("lines", "amount")})
        if r[1] in CHANNELS:
            bucket[f"{r[1]}_lines"] += int(r[2] or 0)
            bucket[f"{r[1]}_amount"] += float(r[3] or 0.0)

    points: list[dict[str, Any]] = []
    for wk in sorted(buckets):
        b = buckets[wk]
        point: dict[str, Any] = {"period": wk[2]}
        for ch in CHANNELS:
            point[f"{ch}_lines"] = b[f"{ch}_lines"]
            point[f"{ch}_amount"] = round(b[f"{ch}_amount"], 2)
        point["combined_lines"] = sum(b[f"{ch}_lines"] for ch in CHANNELS)
        point["combined_amount"] = round(sum(b[f"{ch}_amount"] for ch in CHANNELS), 2)
        points.append(point)

    totals = {
        f"{ch}_amount": round(sum(p[f"{ch}_amount"] for p in points), 2) for ch in CHANNELS
    }
    return {
        "freq": "week",
        "supplier_id": supplier_id,
        **{f"total_{k}": v for k, v in totals.items()},
        "total_combined_amount": round(sum(totals.values()), 2),
        "points": points,
        "caveats": [SUPPLIER_CAVEATS[0], SUPPLIER_CAVEATS[1], SUPPLIER_CAVEATS[4]],
    }


def _require_supplier(conn: sqlite3.Connection, supplier_id: str) -> tuple[Any, ...]:
    row = conn.execute(
        "SELECT supplier_key, supplier_name, type, phone FROM Dim_Supplier WHERE supplier_key = ?",
        (supplier_id,),
    ).fetchone()
    if row is None:
        raise SupplierNotFoundError(f"Unknown supplier_id: {supplier_id}")
    return tuple(row)


def get_supplier_detail(
    conn: sqlite3.Connection, supplier_id: str, backup_path: str | Path | None = None
) -> dict[str, Any]:
    """T7.3/T7.4: One vendor's purchases, ledger balance and data_entry_lag_days."""
    key, name, vtype, phone = _require_supplier(conn, supplier_id)
    lines = _purchase_lines(conn)
    vlines = lines.loc[lines["supplier_key"] == key]
    docs = _vendor_documents(backup_path)
    ledger = _ledger(backup_path)

    documents: list[dict[str, Any]] | None = None
    lag = None
    if docs is not None:
        vd = docs.loc[docs["vendor_id"] == key].sort_values(["invoice_date", "document_id"])
        documents = [
            {
                "document_id": d["document_id"],
                "document_number": d["document_number"],
                "channel": d["channel"],
                "invoice_date": d["invoice_date"].date().isoformat() if pd.notna(d["invoice_date"]) else None,
                "created_date": d["created_date"].date().isoformat() if pd.notna(d["created_date"]) else None,
                "total": round(float(d["total"]), 2),
                "cancelled": bool(d["cancelled"]),
                "data_entry_lag_days": int(d["data_entry_lag_days"]) if pd.notna(d["data_entry_lag_days"]) else None,
            }
            for d in vd.to_dict(orient="records")
        ]
        lag = _lag_summary(vd["data_entry_lag_days"])

    ledger_entries: list[dict[str, Any]] | None = None
    ledger_balance = None
    if ledger is not None:
        vl = ledger.loc[ledger["partyId"] == key].sort_values("date", kind="stable")
        ledger_entries = [
            {
                "date": _text(e.get("date")) or None,
                "party_type": _text(e.get("partyType")),
                "kind": _text(e.get("kind")),
                "source": _text(e.get("source")),
                "amount": round(float(e["amount"]), 2),
                "treasury_effect": (
                    round(float(e["treasuryEffect"]), 2)
                    if e.get("treasuryEffect") is not None and pd.notna(e.get("treasuryEffect"))
                    else None
                ),
            }
            for e in vl.to_dict(orient="records")
        ]
        if ledger_entries:
            ledger_balance = round(float(vl["amount"].sum()), 2)

    caveats = list(SUPPLIER_CAVEATS[:5])
    if vlines.empty:
        caveats.append("This vendor has no purchase transactions in Fact_Purchases.")
    if docs is None or ledger is None:
        caveats.append("Raw backup unavailable: documents, data_entry_lag_days and ledger fields are null.")

    return {
        "supplier_id": str(key),
        "supplier_name": str(name or ""),
        "supplier_type": str(vtype or ""),
        "has_valid_phone": bool(str(phone or "").strip()),
        "channel": ",".join(sorted(vlines["source"])) if not vlines.empty else None,
        "purchase_amount": round(float(vlines["line_amount"].sum()), 2),
        "line_count": int(vlines["line_count"].sum()),
        "document_count": len(documents) if documents is not None else None,
        "data_entry_lag": lag,
        "ledger_balance": ledger_balance,
        "balance_direction": _balance_direction(ledger_balance),
        "documents": documents,
        "ledger_entries": ledger_entries,
        "caveats": caveats,
    }
