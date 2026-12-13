"""Phase 1 data audit computations and Markdown report generator."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from src.extract import DEFAULT_BACKUP_PATH, load_backup

_ALEF_PATTERN = re.compile("[\u0623\u0625\u0622]")
_WHITESPACE_PATTERN = re.compile(r"\s+")
_NON_DIGIT_PATTERN = re.compile(r"\D")

PLAN_TOTAL_STORES_CLAIMED = 27
PLAN_INVOICE_START_CLAIMED = "2026-10-22"

_RELATIONSHIP_SPECS: list[tuple[str, str, str, str]] = [
    ("invoices", "supplierId", "suppliers", "id"),
    ("invoices", "branchId", "branches", "id"),
    ("invoices", "salesId", "sales", "id"),
    ("supplierPurchases", "supplierId", "suppliers", "id"),
    ("supplierPurchases", "branchId", "branches", "id"),
    ("customers", "branchId", "branches", "id"),
    ("sales", "branchId", "branches", "id"),
    ("inventoryBalances", "productId", "products", "id"),
    ("inventoryMovements", "productId", "products", "id"),
    ("ledger", "partyId", "suppliers", "id"),
    ("returns", "invoiceId", "invoices", "id"),
]


def normalize_arabic(text: object) -> str:
    """Normalize Arabic text for consistent name matching.

    Strips outer whitespace, collapses internal whitespace runs to a single
    space, maps alef variants (أ/إ/آ) to plain alef (ا), taa marbuta (ة) to
    haa (ه), and alef maqsura (ى) to yaa (ي).
    """
    if text is None or (isinstance(text, float) and np.isnan(text)):
        return ""
    value = _WHITESPACE_PATTERN.sub(" ", str(text).strip())
    if not value:
        return ""
    value = _ALEF_PATTERN.sub("\u0627", value)
    value = value.replace("\u0629", "\u0647")
    value = value.replace("\u0649", "\u064a")
    return value


def clean_phone(phone: object) -> str:
    """Extract digits and keep only valid 11-digit Egyptian mobile numbers starting with '01'."""
    if phone is None or (isinstance(phone, float) and np.isnan(phone)):
        return ""
    digits = _NON_DIGIT_PATTERN.sub("", str(phone))
    if len(digits) == 11 and digits.startswith("01"):
        return digits
    return ""


def filter_sales_invoices(invoices: pd.DataFrame) -> pd.DataFrame:
    """Return non-cancelled customer sales invoices (`accountPartyType == 'customer'`)."""
    if invoices.empty:
        return invoices.copy()
    mask = (invoices["accountPartyType"] == "customer") & (invoices["status"] != "cancelled")
    return invoices.loc[mask].copy()


def _is_missing_cell(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and np.isnan(value):
        return True
    if isinstance(value, str) and value.strip() == "":
        return True
    if isinstance(value, (list, dict)) and len(value) == 0:
        return True
    return False


def _is_non_empty_fk(value: object) -> bool:
    return not _is_missing_cell(value)


def _extract_invoice_items(invoices: pd.DataFrame) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    if invoices.empty or "items" not in invoices.columns:
        return pd.DataFrame(rows)
    for inv_id, items in zip(invoices["id"], invoices["items"]):
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                rows.append({"invoiceId": inv_id, **item})
    return pd.DataFrame(rows)


def _infer_date_columns(df: pd.DataFrame) -> list[str]:
    return [
        col
        for col in df.columns
        if ("date" in col.lower() or col.lower().endswith("at"))
    ]


def summarize_source_mapping(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.1: Summarize non-empty stores with row count, column count, and schema."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        if df.empty:
            continue
        cols_summary = ", ".join(f"{col} ({dtype})" for col, dtype in df.dtypes.items())
        records.append(
            {
                "store": store_name,
                "row_count": int(len(df)),
                "col_count": int(len(df.columns)),
                "columns_and_dtypes": cols_summary,
            }
        )
    return pd.DataFrame(records)


def summarize_store_columns(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.1: Return one row per column in non-empty stores with inferred pandas dtype."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        if df.empty:
            continue
        for col, dtype in df.dtypes.items():
            records.append(
                {
                    "store": store_name,
                    "column": col,
                    "inferred_dtype": str(dtype),
                }
            )
    return pd.DataFrame(records)


def summarize_invoice_party_types(invoices: pd.DataFrame) -> pd.DataFrame:
    """Summarize invoices by `accountPartyType` and cancellation status."""
    if invoices.empty:
        return pd.DataFrame(
            columns=[
                "account_party_type",
                "total_invoices",
                "cancelled_invoices",
                "non_cancelled_invoices",
                "all_total_sum",
                "non_cancelled_total_sum",
                "share_of_non_cancelled_total_pct",
            ]
        )

    all_non_canc_total = float(
        invoices.loc[invoices["status"] != "cancelled", "total"].fillna(0).sum()
    )
    records: list[dict[str, object]] = []
    for party_type, grp in invoices.groupby("accountPartyType", dropna=False):
        non_canc = grp.loc[grp["status"] != "cancelled"]
        nc_sum = float(non_canc["total"].fillna(0).sum())
        share = round(100.0 * nc_sum / all_non_canc_total, 2) if all_non_canc_total else 0.0
        records.append(
            {
                "account_party_type": str(party_type),
                "total_invoices": int(len(grp)),
                "cancelled_invoices": int((grp["status"] == "cancelled").sum()),
                "non_cancelled_invoices": int(len(non_canc)),
                "all_total_sum": round(float(grp["total"].fillna(0).sum()), 2),
                "non_cancelled_total_sum": round(nc_sum, 2),
                "share_of_non_cancelled_total_pct": share,
            }
        )
    return pd.DataFrame(records).sort_values("total_invoices", ascending=False).reset_index(drop=True)


def _check_fk_series(
    relationship: str,
    series: pd.Series,
    target_ids: set[object],
    notes: str,
) -> dict[str, object]:
    total_rows = int(len(series))
    non_empty_vals = [val for val in series if _is_non_empty_fk(val)]
    non_empty = len(non_empty_vals)
    empty = total_rows - non_empty
    matched = sum(1 for val in non_empty_vals if val in target_ids)
    orphans = non_empty - matched
    orphan_pct = round(100.0 * orphans / non_empty, 2) if non_empty else 0.0
    return {
        "relationship": relationship,
        "parent_rows": total_rows,
        "non_empty_fk": non_empty,
        "empty_fk": empty,
        "matched_target": matched,
        "orphan_count": orphans,
        "orphan_pct": orphan_pct,
        "notes": notes,
    }


def audit_foreign_keys(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.1 & T1.3: Verify every store-to-store ID relationship and count orphans."""
    records: list[dict[str, object]] = []
    invoices = stores.get("invoices", pd.DataFrame())
    customers = stores.get("customers", pd.DataFrame())
    suppliers = stores.get("suppliers", pd.DataFrame())
    products = stores.get("products", pd.DataFrame())

    cust_ids = set(customers["id"]) if "id" in customers.columns else set()
    supp_ids = set(suppliers["id"]) if "id" in suppliers.columns else set()
    prod_ids = set(products["id"]) if "id" in products.columns else set()

    if not invoices.empty and "customerId" in invoices.columns:
        records.append(
            _check_fk_series(
                "invoices.customerId -> customers.id (ALL)",
                invoices["customerId"],
                cust_ids,
                "Includes importer/supplier docs whose customerId holds a supplier ID",
            )
        )
        for party_type in ("customer", "importer", "supplier"):
            sub = invoices.loc[invoices["accountPartyType"] == party_type]
            if sub.empty:
                continue
            records.append(
                _check_fk_series(
                    f"invoices[accountPartyType={party_type}].customerId -> customers.id",
                    sub["customerId"],
                    cust_ids,
                    "Real customer FK" if party_type == "customer" else "Misnamed FK pointing to suppliers",
                )
            )
            if party_type != "customer":
                records.append(
                    _check_fk_series(
                        f"invoices[accountPartyType={party_type}].customerId -> suppliers.id",
                        sub["customerId"],
                        supp_ids,
                        "Verifies non-customer invoices resolve against suppliers.id",
                    )
                )

    for parent_store, fk_col, target_store, target_col in _RELATIONSHIP_SPECS:
        parent_df = stores.get(parent_store, pd.DataFrame())
        target_df = stores.get(target_store, pd.DataFrame())
        if parent_df.empty or fk_col not in parent_df.columns:
            continue
        target_ids = set(target_df[target_col]) if target_col in target_df.columns else set()
        note = ""
        if parent_store == "invoices" and fk_col == "salesId":
            note = "Sparse rep attribution on invoices"
        elif parent_store == "invoices" and fk_col == "supplierId":
            note = "Populated only on importer invoices"
        elif parent_store == "customers" and fk_col == "branchId":
            note = "Customers unassigned to a branch when empty"
        records.append(
            _check_fk_series(
                f"{parent_store}.{fk_col} -> {target_store}.{target_col}",
                parent_df[fk_col],
                target_ids,
                note,
            )
        )

    items_df = _extract_invoice_items(invoices)
    if not items_df.empty and "productId" in items_df.columns:
        records.append(
            _check_fk_series(
                "invoices.items[].productId -> products.id",
                items_df["productId"],
                prod_ids,
                "100% manual line items with empty productId",
            )
        )

    return pd.DataFrame(records)


def audit_store_availability(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.2: Summarize row count and empty/non-empty status across all stores."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        records.append(
            {
                "store": store_name,
                "row_count": int(len(df)),
                "col_count": int(len(df.columns)),
                "is_empty": bool(df.empty),
            }
        )
    return pd.DataFrame(records)


def audit_date_ranges(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.2: Compute min/max date range for each date-bearing field across non-empty stores."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        if df.empty:
            continue
        for col in _infer_date_columns(df):
            vals = [str(v) for v in df[col] if _is_non_empty_fk(v)]
            if not vals:
                continue
            records.append(
                {
                    "store": store_name,
                    "date_field": col,
                    "populated_count": len(vals),
                    "total_rows": int(len(df)),
                    "min_date": min(vals),
                    "max_date": max(vals),
                }
            )
    return pd.DataFrame(records)


def audit_invoice_date_lag(invoices: pd.DataFrame) -> pd.DataFrame:
    """T1.2: Compare invoiceDate vs createdAt calendar days on invoices."""
    if invoices.empty:
        return pd.DataFrame(columns=["metric", "value"])
    inv_day = invoices["invoiceDate"].fillna("").astype(str).str.slice(0, 10)
    created_day = invoices["createdAt"].fillna("").astype(str).str.slice(0, 10)
    diff_mask = inv_day != created_day
    total = len(invoices)
    diff_count = int(diff_mask.sum())

    parsed_inv = pd.to_datetime(inv_day, errors="coerce")
    parsed_created = pd.to_datetime(created_day, errors="coerce")
    lag_days = (parsed_created - parsed_inv).dt.days

    return pd.DataFrame(
        [
            {"metric": "total_invoices", "value": total},
            {"metric": "invoiceDate_min", "value": str(inv_day.min())},
            {"metric": "invoiceDate_max", "value": str(inv_day.max())},
            {"metric": "differs_from_createdAt_day_count", "value": diff_count},
            {
                "metric": "differs_from_createdAt_day_pct",
                "value": round(100.0 * diff_count / total, 2) if total else 0.0,
            },
            {
                "metric": "max_entry_lag_days",
                "value": int(lag_days.max()) if lag_days.notna().any() else 0,
            },
        ]
    )


def audit_null_percentages(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.2: Compute strict null (%) and effective missing (% incl. empty string/list) per column."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        if df.empty:
            continue
        n = len(df)
        for col in df.columns:
            series = df[col]
            null_count = int(series.isna().sum())
            empty_str_count = int(
                sum(isinstance(v, str) and v.strip() == "" for v in series)
            )
            empty_container_count = int(
                sum(isinstance(v, (list, dict)) and len(v) == 0 for v in series)
            )
            missing_total = null_count + empty_str_count + empty_container_count
            records.append(
                {
                    "store": store_name,
                    "column": col,
                    "row_count": n,
                    "null_count": null_count,
                    "null_pct": round(100.0 * null_count / n, 2),
                    "empty_str_or_list_count": empty_str_count + empty_container_count,
                    "effective_missing_pct": round(100.0 * missing_total / n, 2),
                }
            )
    return pd.DataFrame(records)


def find_duplicate_keys(
    df: pd.DataFrame,
    key_col: str,
    normalizer: Callable[[object], str] | None = None,
    id_col: str = "id",
) -> pd.DataFrame:
    """Find duplicate business keys in a DataFrame after optional normalization."""
    columns = ["normalized_key", "count", "record_ids"]
    if df.empty or key_col not in df.columns:
        return pd.DataFrame(columns=columns)

    transform = normalizer if normalizer is not None else (lambda v: "" if _is_missing_cell(v) else str(v).strip())
    keys = df[key_col].map(transform)
    ids = df[id_col] if id_col in df.columns else pd.Series(df.index.astype(str), index=df.index)

    work = pd.DataFrame({"normalized_key": keys, "_id": ids.astype(str)})
    work = work.loc[work["normalized_key"] != ""]
    if work.empty:
        return pd.DataFrame(columns=columns)

    grouped = (
        work.groupby("normalized_key", as_index=False)
        .agg(count=("_id", "size"), record_ids=("_id", ", ".join))
    )
    return grouped.loc[grouped["count"] > 1].reset_index(drop=True)


def audit_duplicates(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.3: Check exact row duplicates, duplicate IDs, and business-key duplicates."""
    records: list[dict[str, object]] = []
    for store_name, df in stores.items():
        if df.empty:
            continue
        serialized = [
            json.dumps(rec, sort_keys=True, ensure_ascii=False, default=str)
            for rec in df.to_dict(orient="records")
        ]
        exact_dup_rows = len(serialized) - len(set(serialized))
        dup_ids = int(df["id"].duplicated().sum()) if "id" in df.columns else 0
        records.append(
            {
                "store": store_name,
                "check": "exact_row_duplicates",
                "row_count": int(len(df)),
                "duplicate_groups_or_rows": exact_dup_rows,
            }
        )
        records.append(
            {
                "store": store_name,
                "check": "duplicate_id",
                "row_count": int(len(df)),
                "duplicate_groups_or_rows": dup_ids,
            }
        )

    biz_checks: list[tuple[str, str, str, Callable[[object], str] | None]] = [
        ("customers", "cleaned_phone", "phone", clean_phone),
        ("customers", "normalized_name", "name", normalize_arabic),
        ("suppliers", "cleaned_phone", "phone", clean_phone),
        ("suppliers", "normalized_name", "name", normalize_arabic),
        ("products", "sku", "sku", None),
        ("products", "normalized_name", "name", normalize_arabic),
    ]
    for store_name, check_label, col, norm_fn in biz_checks:
        df = stores.get(store_name, pd.DataFrame())
        if df.empty:
            continue
        dups = find_duplicate_keys(df, key_col=col, normalizer=norm_fn)
        records.append(
            {
                "store": store_name,
                "check": f"duplicate_{check_label}",
                "row_count": int(len(df)),
                "duplicate_groups_or_rows": int(len(dups)),
            }
        )
    return pd.DataFrame(records)


def audit_phone_quality(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.3: Evaluate phone validity (11 digits starting with '01') on party stores."""
    records: list[dict[str, object]] = []
    for store_name in ("customers", "suppliers", "sales"):
        df = stores.get(store_name, pd.DataFrame())
        if df.empty or "phone" not in df.columns:
            continue
        total = len(df)
        empty = int(sum(_is_missing_cell(v) for v in df["phone"]))
        valid = int(sum(clean_phone(v) != "" for v in df["phone"]))
        invalid_non_empty = total - empty - valid
        records.append(
            {
                "store": store_name,
                "total_rows": total,
                "valid_11_digit_01": valid,
                "invalid_non_empty": invalid_non_empty,
                "empty_phone": empty,
                "valid_pct": round(100.0 * valid / total, 2) if total else 0.0,
            }
        )
    return pd.DataFrame(records)


def audit_negative_values(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.3: Check for negative values across invoice, item, product, and financial fields."""
    records: list[dict[str, object]] = []
    invoices = stores.get("invoices", pd.DataFrame())
    items_df = _extract_invoice_items(invoices)

    checks: list[tuple[str, pd.DataFrame, list[str], str]] = [
        ("invoices", invoices, ["subtotal", "discount", "shippingCost", "total"], "Unexpected if < 0"),
        ("invoices.items", items_df, ["qty", "unitPrice", "costPrice", "lineTotal"], "Unexpected if < 0"),
        ("products", stores.get("products", pd.DataFrame()), ["salePrice", "costPrice"], "Unexpected if < 0"),
        ("expenses", stores.get("expenses", pd.DataFrame()), ["amount"], "Unexpected if < 0"),
        ("supplierPurchases", stores.get("supplierPurchases", pd.DataFrame()), ["total"], "Unexpected if < 0"),
        ("inventoryBalances", stores.get("inventoryBalances", pd.DataFrame()), ["qty"], "Unexpected if < 0"),
        ("inventoryMovements", stores.get("inventoryMovements", pd.DataFrame()), ["delta", "afterQty"], "delta < 0 reflects stock-out"),
        ("ledger", stores.get("ledger", pd.DataFrame()), ["amount"], "Negative amounts represent settlements/credits"),
    ]
    for store_label, df, cols, note in checks:
        if df.empty:
            continue
        for col in cols:
            if col not in df.columns:
                continue
            vals = pd.to_numeric(df[col], errors="coerce")
            neg_count = int((vals < 0).sum())
            min_val = round(float(vals.min()), 2) if vals.notna().any() else 0.0
            records.append(
                {
                    "store": store_label,
                    "column": col,
                    "row_count": int(len(df)),
                    "negative_count": neg_count,
                    "negative_pct": round(100.0 * neg_count / len(df), 2),
                    "min_value": min_val,
                    "note": note,
                }
            )
    return pd.DataFrame(records)


def audit_catalog_and_items(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.3: Audit product zero-prices/setup flags, manual line items, and customer defaults."""
    records: list[dict[str, object]] = []
    products = stores.get("products", pd.DataFrame())
    invoices = stores.get("invoices", pd.DataFrame())
    customers = stores.get("customers", pd.DataFrame())
    items_df = _extract_invoice_items(invoices)

    def _add(check: str, count: int, total: int, impact: str) -> None:
        records.append(
            {
                "check": check,
                "count": int(count),
                "denominator": int(total),
                "pct": round(100.0 * count / total, 2) if total else 0.0,
                "impact": impact,
            }
        )

    if not products.empty:
        n_p = len(products)
        _add("products.salePrice == 0", int((products["salePrice"] == 0).sum()), n_p, "Catalog has no usable selling price")
        _add("products.costPrice == 0", int((products["costPrice"] == 0).sum()), n_p, "Product unit costs")
        _add("products.needsSetup == True", int(products["needsSetup"].fillna(False).astype(bool).sum()), n_p, "Products flagged incomplete")

    if not items_df.empty:
        n_i = len(items_df)
        _add("items.manual == True", int(items_df["manual"].fillna(False).astype(bool).sum()), n_i, "All line items free-typed")
        _add("items.productId empty", int(sum(_is_missing_cell(v) for v in items_df["productId"])), n_i, "No FK link to products store")
        _add("items.costPrice == 0", int((pd.to_numeric(items_df["costPrice"], errors="coerce").fillna(0) == 0).sum()), n_i, "Item-level gross profit cannot use item costPrice")
        _add("items.unitPrice == 0", int((pd.to_numeric(items_df["unitPrice"], errors="coerce").fillna(0) == 0).sum()), n_i, "Zero-priced line items")
        qty_price_diff = (
            pd.to_numeric(items_df["qty"], errors="coerce").fillna(0)
            * pd.to_numeric(items_df["unitPrice"], errors="coerce").fillna(0)
            - pd.to_numeric(items_df["lineTotal"], errors="coerce").fillna(0)
        ).abs()
        _add("items qty*unitPrice != lineTotal", int((qty_price_diff > 1e-6).sum()), n_i, "Line-item multiplication check")

    if not customers.empty:
        n_c = len(customers)
        _add("customers.branchId empty", int(sum(_is_missing_cell(v) for v in customers["branchId"])), n_c, "Customers unassigned to a branch")
        distinct_seg = int(customers["segment"].nunique(dropna=True)) if "segment" in customers.columns else 0
        _add("customers with identical default segment", n_c if distinct_seg == 1 else 0, n_c, "Existing segment has zero variance; RFM required")

    return pd.DataFrame(records)


def audit_invoice_arithmetic(invoices: pd.DataFrame, tol: float = 1e-6) -> pd.DataFrame:
    """T1.3: Verify sum(items.lineTotal)==subtotal and subtotal-discount+shippingCost==total per invoice."""
    cols = [
        "id",
        "number",
        "accountPartyType",
        "status",
        "amountOnly",
        "item_count",
        "items_line_total_sum",
        "subtotal",
        "items_subtotal_diff",
        "items_subtotal_ok",
        "discount",
        "shippingCost",
        "expected_total",
        "total",
        "total_diff",
        "total_ok",
    ]
    if invoices.empty:
        return pd.DataFrame(columns=cols)

    records: list[dict[str, object]] = []
    for rec in invoices.to_dict(orient="records"):
        items = rec.get("items")
        items_list = items if isinstance(items, list) else []
        items_sum = round(
            sum(float(it.get("lineTotal") or 0.0) for it in items_list if isinstance(it, dict)),
            2,
        )
        subtotal = float(rec.get("subtotal") or 0.0)
        discount = float(rec.get("discount") or 0.0)
        shipping = float(rec.get("shippingCost") or 0.0)
        total = float(rec.get("total") or 0.0)

        items_diff = round(abs(items_sum - subtotal), 2)
        expected_total = round(subtotal - discount + shipping, 2)
        total_diff = round(abs(expected_total - total), 2)

        records.append(
            {
                "id": rec.get("id", ""),
                "number": rec.get("number", ""),
                "accountPartyType": rec.get("accountPartyType", ""),
                "status": rec.get("status", ""),
                "amountOnly": bool(rec.get("amountOnly")) if rec.get("amountOnly") is not None else False,
                "item_count": len(items_list),
                "items_line_total_sum": items_sum,
                "subtotal": subtotal,
                "items_subtotal_diff": items_diff,
                "items_subtotal_ok": items_diff <= tol,
                "discount": discount,
                "shippingCost": shipping,
                "expected_total": expected_total,
                "total": total,
                "total_diff": total_diff,
                "total_ok": total_diff <= tol,
            }
        )
    return pd.DataFrame(records, columns=cols)


def summarize_invoice_arithmetic(arith_df: pd.DataFrame) -> pd.DataFrame:
    """T1.3: Summarize counts failing each invoice arithmetic identity and worst mismatch."""
    if arith_df.empty:
        return pd.DataFrame(
            columns=["identity", "total_invoices", "failing_count", "failing_pct", "worst_mismatch"]
        )
    total = len(arith_df)
    fail_items = int((~arith_df["items_subtotal_ok"]).sum())
    worst_items = round(float(arith_df["items_subtotal_diff"].max()), 2)
    fail_total = int((~arith_df["total_ok"]).sum())
    worst_total = round(float(arith_df["total_diff"].max()), 2)
    return pd.DataFrame(
        [
            {
                "identity": "sum(items.lineTotal) == subtotal",
                "total_invoices": total,
                "failing_count": fail_items,
                "failing_pct": round(100.0 * fail_items / total, 2),
                "worst_mismatch": worst_items,
            },
            {
                "identity": "subtotal - discount + shippingCost == total",
                "total_invoices": total,
                "failing_count": fail_total,
                "failing_pct": round(100.0 * fail_total / total, 2),
                "worst_mismatch": worst_total,
            },
        ]
    )


def build_pain_points(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.4: Compute measured pain points (count, percentage, and analytical impact)."""
    invoices = stores.get("invoices", pd.DataFrame())
    items_df = _extract_invoice_items(invoices)
    products = stores.get("products", pd.DataFrame())
    customers = stores.get("customers", pd.DataFrame())
    suppliers = stores.get("suppliers", pd.DataFrame())
    arith_df = audit_invoice_arithmetic(invoices)

    n_inv = len(invoices)
    non_canc = invoices.loc[invoices["status"] != "cancelled"]
    n_non_canc = len(non_canc)
    all_nc_sum = float(non_canc["total"].fillna(0).sum())

    cust_nc = filter_sales_invoices(invoices)
    n_cust_inv = int((invoices["accountPartyType"] == "customer").sum())
    cust_nc_sum = float(cust_nc["total"].fillna(0).sum())
    imp_inv = int((invoices["accountPartyType"] == "importer").sum())
    supp_inv = int((invoices["accountPartyType"] == "supplier").sum())
    non_cust_inv = imp_inv + supp_inv
    ratio = round(all_nc_sum / cust_nc_sum, 2) if cust_nc_sum else 0.0

    supp_nc = invoices.loc[(invoices["accountPartyType"] == "supplier") & (invoices["status"] != "cancelled")]
    non_imp_nc_count = len(cust_nc) + len(supp_nc)
    non_imp_nc_sum = cust_nc_sum + float(supp_nc["total"].fillna(0).sum())

    n_items = len(items_df)
    manual_items = int(items_df["manual"].fillna(False).astype(bool).sum()) if n_items else 0
    zero_cost_items = int((pd.to_numeric(items_df["costPrice"], errors="coerce").fillna(0) == 0).sum()) if n_items else 0

    n_prod = len(products)
    zero_sale_prod = int((products["salePrice"] == 0).sum()) if n_prod else 0

    empty_sales_id = int(sum(_is_missing_cell(v) for v in invoices["salesId"])) if n_inv else 0
    empty_branch_id = int(sum(_is_missing_cell(v) for v in invoices["branchId"])) if n_inv else 0
    cancelled_inv = int((invoices["status"] == "cancelled").sum()) if n_inv else 0
    fail_items_math = int((~arith_df["items_subtotal_ok"]).sum()) if not arith_df.empty else 0

    inv_day = invoices["invoiceDate"].fillna("").astype(str).str.slice(0, 10)
    created_day = invoices["createdAt"].fillna("").astype(str).str.slice(0, 10)
    date_diff_count = int((inv_day != created_day).sum()) if n_inv else 0

    n_cust = len(customers)
    cust_empty_branch = int(sum(_is_missing_cell(v) for v in customers["branchId"])) if n_cust else 0
    cust_bad_phone = int(sum(clean_phone(v) == "" for v in customers["phone"])) if n_cust else 0
    cust_single_seg = n_cust if ("segment" in customers.columns and customers["segment"].nunique() == 1) else 0

    n_supp = len(suppliers)
    supp_bad_phone = int(sum(clean_phone(v) == "" for v in suppliers["phone"])) if n_supp else 0

    empty_stores_count = sum(1 for df in stores.values() if df.empty)
    total_stores_count = len(stores)

    rows = [
        {
            "priority": 1,
            "pain_point": "Mixed document types in invoices (importer/supplier mixed with customer sales)",
            "count": f"{non_cust_inv} / {n_inv}",
            "pct": round(100.0 * non_cust_inv / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": (
                f"Naive non-cancelled sum is {all_nc_sum:,.2f} vs pure customer sales "
                f"{cust_nc_sum:,.2f} across {len(cust_nc)} invoices (~{ratio}x overstatement; "
                f"customer+supplier non-cancelled is {non_imp_nc_sum:,.2f} across {non_imp_nc_count}). "
                "All sales KPIs must filter accountPartyType == 'customer' and status != 'cancelled'."
            ),
        },
        {
            "priority": 2,
            "pain_point": "100% manual invoice line items (empty productId) and zero item costPrice",
            "count": f"{manual_items} / {n_items} items (costPrice=0: {zero_cost_items}/{n_items})",
            "pct": round(100.0 * manual_items / n_items, 2) if n_items else 0.0,
            "impact_on_analysis": (
                "No direct FK join from invoice items to products; product analytics require Arabic name "
                "normalization, and item-level gross margin cannot rely on items.costPrice."
            ),
        },
        {
            "priority": 3,
            "pain_point": "Unconfigured product catalog (salePrice = 0, needsSetup = true) and empty categories",
            "count": f"{zero_sale_prod} / {n_prod} products (categories: 0 rows)",
            "pct": round(100.0 * zero_sale_prod / n_prod, 2) if n_prod else 0.0,
            "impact_on_analysis": (
                "Products store cannot supply selling prices or categories; category dimensions must be "
                "derived from normalized item/product names or labeled Unknown."
            ),
        },
        {
            "priority": 4,
            "pain_point": "Missing salesId on invoices",
            "count": f"{empty_sales_id} / {n_inv}",
            "pct": round(100.0 * empty_sales_id / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": f"Sales-rep attribution covers only {n_inv - empty_sales_id} of {n_inv} invoices, making rep rankings non-viable.",
        },
        {
            "priority": 5,
            "pain_point": "Missing branchId on invoices",
            "count": f"{empty_branch_id} / {n_inv}",
            "pct": round(100.0 * empty_branch_id / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": "Branch-level sales and purchase breakdowns will carry a large Unassigned bucket.",
        },
        {
            "priority": 6,
            "pain_point": "amountOnly invoices with empty items array",
            "count": f"{fail_items_math} / {n_inv}",
            "pct": round(100.0 * fail_items_math / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": (
                f"{fail_items_math} invoices store subtotal/total without line items; invoice-level revenue "
                "exceeds sum of flattened line_items unless handled explicitly."
            ),
        },
        {
            "priority": 7,
            "pain_point": "invoiceDate differs from createdAt calendar day + short ~10-week window",
            "count": f"{date_diff_count} / {n_inv}",
            "pct": round(100.0 * date_diff_count / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": (
                "Backdated/late entry requires using invoiceDate as official sale date; ~10 weeks "
                f"({inv_day.min()} to {inv_day.max()}) restricts forecasting to short-horizon trend/MA."
            ),
        },
        {
            "priority": 8,
            "pain_point": "Cancelled invoices present in store",
            "count": f"{cancelled_inv} / {n_inv} ({n_non_canc} non-cancelled)",
            "pct": round(100.0 * cancelled_inv / n_inv, 2) if n_inv else 0.0,
            "impact_on_analysis": "Must exclude status == 'cancelled' before revenue, purchase, and RFM calculations.",
        },
        {
            "priority": 9,
            "pain_point": "Customer segment uninformative, missing customer branchId, and invalid party phones",
            "count": f"segment=1 val: {cust_single_seg}/{n_cust}; branchId empty: {cust_empty_branch}/{n_cust}; bad phones: cust {cust_bad_phone}/{n_cust}, supp {supp_bad_phone}/{n_supp}",
            "pct": round(100.0 * supp_bad_phone / n_supp, 2) if n_supp else 0.0,
            "impact_on_analysis": (
                "Requires building RFM segmentation from scratch, handling missing customer branches, and "
                "avoiding strict phone-only joins on suppliers."
            ),
        },
        {
            "priority": 10,
            "pain_point": "Documentation mismatches in PLAN.md / CLAUDE.md vs actual backup",
            "count": f"{total_stores_count} stores ({empty_stores_count} empty) vs {PLAN_TOTAL_STORES_CLAIMED} claimed; start {inv_day.min()} vs {PLAN_INVOICE_START_CLAIMED}",
            "pct": 100.0,
            "impact_on_analysis": "Downstream ETL and forecasting must read actual schema and date bounds rather than doc assumptions.",
        },
    ]
    return pd.DataFrame(rows)


def build_business_requirements() -> pd.DataFrame:
    """T1.5: Catalog business questions and KPIs required across PLAN.md Phases 5-9."""
    return pd.DataFrame(
        [
            {"phase": "Phase 5 (KPI & BI API)", "business_question": "What are overall sales, order count, AOV, gross profit, return rate, and WoW growth?", "required_kpis_outputs": "Revenue, Orders, AOV, Gross Profit, Return Rate, WoW Growth (%)"},
            {"phase": "Phase 5 (KPI & BI API)", "business_question": "How do sales trend daily/weekly and across branches?", "required_kpis_outputs": "Sales trend (day/week), Sales by branch, Top products (via normalized item names), Top reps (gap)"},
            {"phase": "Phase 6 (Customer Analytics)", "business_question": "Who are our best, loyal, new, and at-risk customers?", "required_kpis_outputs": "RFM scores & segments (Champions/Loyal/Potential/At Risk/New), Repeat Purchase Rate, Avg Orders/Customer"},
            {"phase": "Phase 7 (Supplier Performance)", "business_question": "Which suppliers/importers drive purchase volume and carry outstanding balances?", "required_kpis_outputs": "Weekly purchase trends, Vendor ranking (volume, invoice count, ledger balance), Proxy entry lag"},
            {"phase": "Phase 8 (Forecast & Inventory)", "business_question": "What are expected sales over the next 14 days and which SKUs need restocking?", "required_kpis_outputs": "7-day MA, 14-day Linear Regression forecast + MAE, Weekday seasonality, Restock list"},
            {"phase": "Phase 9 (Alerts & Next Steps)", "business_question": "Which sales days, discounts, low-stock items, or balances require immediate action?", "required_kpis_outputs": "Z-score > 2 anomalies, High-discount/below-cost flags, Low-stock/At-Risk/Supplier alerts, Executive summary"},
        ]
    )


def build_data_gaps(stores: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """T1.5: List business questions the current data cannot answer and upstream fixes."""
    invoices = stores.get("invoices", pd.DataFrame())
    items_df = _extract_invoice_items(invoices)
    categories = stores.get("categories", pd.DataFrame())

    n_inv = len(invoices)
    empty_sales_id = int(sum(_is_missing_cell(v) for v in invoices["salesId"])) if n_inv else 0
    n_items = len(items_df)
    manual_items = int(items_df["manual"].fillna(False).astype(bool).sum()) if n_items else 0
    empty_prod_id = int(sum(_is_missing_cell(v) for v in items_df["productId"])) if n_items else 0
    amount_only_cnt = int(invoices["amountOnly"].fillna(False).astype(bool).sum()) if "amountOnly" in invoices.columns else 0
    zero_cost_items = int((pd.to_numeric(items_df["costPrice"], errors="coerce").fillna(0) == 0).sum()) if n_items else 0

    return pd.DataFrame(
        [
            {
                "gap": "Conversion rate",
                "observed_evidence": "No foot-traffic, web session, quote, or visit store in backup",
                "upstream_capture_needed": "Capture POS walk-in/inquiry counts or e-commerce session/cart-start events with timestamps",
            },
            {
                "gap": "Real supplier lead time",
                "observed_evidence": "No purchase-order request date vs goods-received date (only invoiceDate vs createdAt entry lag)",
                "upstream_capture_needed": "Record PO creation/order date and warehouse receiving date per supplier purchase",
            },
            {
                "gap": "Online vs. in-store channel split",
                "observed_evidence": "No channel/source field on invoices; shippingRequired/shippingStatus are uninformative",
                "upstream_capture_needed": "Add a mandatory sales channel enum (e.g. store, online, phone, wholesale) on every invoice",
            },
            {
                "gap": "Product category",
                "observed_evidence": f"categories store has {len(categories)} rows; products store has no category column",
                "upstream_capture_needed": "Populate categories taxonomy and require categoryId on every product record",
            },
            {
                "gap": "Product-level sales & SKU linkage",
                "observed_evidence": f"{manual_items}/{n_items} (100%) line items are manual=true with empty productId ({empty_prod_id}); {amount_only_cnt}/{n_inv} invoices are amountOnly with 0 items",
                "upstream_capture_needed": "Enforce catalog SKU selection at POS (disable free-text manual items and require item lines on invoices)",
            },
            {
                "gap": "Sales-rep performance",
                "observed_evidence": f"invoices.salesId is empty on {empty_sales_id}/{n_inv} ({round(100.0 * empty_sales_id / n_inv, 2) if n_inv else 0.0}%) invoices",
                "upstream_capture_needed": "Make salesId a required field when creating customer sales invoices",
            },
            {
                "gap": "Item-level gross profit / realized margin",
                "observed_evidence": f"items.costPrice is 0 on {zero_cost_items}/{n_items} (100%) invoice line items",
                "upstream_capture_needed": "Snapshot weighted-average or catalog costPrice onto each invoice line item at sale time",
            },
        ]
    )


def _df_to_markdown(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No rows._"
    cols = list(df.columns)
    header = "| " + " | ".join(str(c) for c in cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    lines = [header, sep]
    for _, row in df.iterrows():
        cells: list[str] = []
        for col in cols:
            val = row[col]
            if val is None or (isinstance(val, float) and np.isnan(val)):
                cell = "0"
            elif isinstance(val, float):
                cell = f"{val:,.2f}"
            else:
                cell = str(val).replace("|", "\\|").replace("\n", " ")
            cells.append(cell)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def generate_audit_report(stores: dict[str, pd.DataFrame]) -> str:
    """Run all Phase 1 audit checks and format the full `reports/data_audit.md` document."""
    source_df = summarize_source_mapping(stores)
    party_df = summarize_invoice_party_types(stores.get("invoices", pd.DataFrame()))
    fk_df = audit_foreign_keys(stores)

    avail_df = audit_store_availability(stores)
    dates_df = audit_date_ranges(stores)
    lag_df = audit_invoice_date_lag(stores.get("invoices", pd.DataFrame()))
    nulls_df = audit_null_percentages(stores)

    dups_df = audit_duplicates(stores)
    phones_df = audit_phone_quality(stores)
    neg_df = audit_negative_values(stores)
    cat_items_df = audit_catalog_and_items(stores)
    arith_df = audit_invoice_arithmetic(stores.get("invoices", pd.DataFrame()))
    arith_summary_df = summarize_invoice_arithmetic(arith_df)

    pain_df = build_pain_points(stores)
    req_df = build_business_requirements()
    gaps_df = build_data_gaps(stores)

    total_stores = len(stores)
    empty_stores = sorted(name for name, df in stores.items() if df.empty)
    non_empty_count = total_stores - len(empty_stores)

    invoices = stores.get("invoices", pd.DataFrame())
    all_nc_sum = float(invoices.loc[invoices["status"] != "cancelled", "total"].fillna(0).sum())
    cust_nc = filter_sales_invoices(invoices)
    cust_nc_sum = float(cust_nc["total"].fillna(0).sum())
    supp_nc = invoices.loc[(invoices["accountPartyType"] == "supplier") & (invoices["status"] != "cancelled")]
    supp_nc_sum = float(supp_nc["total"].fillna(0).sum())
    non_imp_sum = cust_nc_sum + supp_nc_sum
    non_imp_cnt = len(cust_nc) + len(supp_nc)

    failing_items_mask = ~arith_df["items_subtotal_ok"]
    failing_items_total = int(failing_items_mask.sum())
    failing_amount_only = int((failing_items_mask & arith_df["amountOnly"]).sum())

    sections = [
        "# AboSetta Data Audit Report (Phase 1)",
        "",
        "> Generated automatically by `python -m src.audit` from `data/raw/abosetta_backup.json` (read-only, UTF-8).",
        "",
        "## Executive Summary & Headline Findings",
        "",
        f"- **Store inventory discrepancy**: The backup contains **{total_stores} stores** ({non_empty_count} non-empty, **{len(empty_stores)} empty**: `{', '.join(empty_stores)}`), not 27 stores as claimed in `PLAN.md` and `CLAUDE.md`.",
        f"- **Mixed `invoices` document types (Critical)**: `invoices` ({len(invoices)} rows) combines customer sales (`customer`: {int((invoices['accountPartyType']=='customer').sum())}), importer purchases (`importer`: {int((invoices['accountPartyType']=='importer').sum())}, `isSupplierImporter=true`), and supplier-party invoices (`supplier`: {int((invoices['accountPartyType']=='supplier').sum())}).",
        f"  - All non-cancelled invoices (`status != 'cancelled'`, {int((invoices['status']!='cancelled').sum())} rows) sum to **{all_nc_sum:,.2f}**.",
        f"  - Strict customer sales (`accountPartyType == 'customer'`, non-cancelled) total **{cust_nc_sum:,.2f}** across **{len(cust_nc)}** invoices (~{all_nc_sum / cust_nc_sum:.2f}x lower than the naive total).",
        f"  - Note on `supplier`-party invoices: {len(supp_nc)} non-cancelled rows add **{supp_nc_sum:,.2f}** (their `customerId` points to `suppliers.id`, not `customers.id`). Excluding only `importer` (`customer` + `supplier` non-cancelled) yields **{non_imp_cnt}** invoices totaling **{non_imp_sum:,.2f}**.",
        f"- **Date window discrepancy**: `invoiceDate` spans **{invoices['invoiceDate'].min()} to {invoices['invoiceDate'].max()}** (~10 weeks), contradicting the `2026-10-22` start date stated in `PLAN.md` and `CLAUDE.md`.",
        "",
        "## T1.1 Source Mapping",
        "",
        "### Non-Empty Stores & Inferred Schema",
        "",
        _df_to_markdown(source_df),
        "",
        "### `invoices` Breakdown by `accountPartyType` & `status`",
        "",
        _df_to_markdown(party_df),
        "",
        "### Store ID Relationships & Foreign-Key Verification",
        "",
        _df_to_markdown(fk_df),
        "",
        "## T1.2 Data Availability",
        "",
        "### Row Count Across All 25 Stores",
        "",
        _df_to_markdown(avail_df),
        "",
        "### Date Ranges per Date-Bearing Store",
        "",
        _df_to_markdown(dates_df),
        "",
        "### Invoice Date vs `createdAt` Comparison",
        "",
        _df_to_markdown(lag_df),
        "",
        "### Null & Missing Value Percentages per Column (Non-Empty Stores)",
        "",
        _df_to_markdown(nulls_df),
        "",
        "## T1.3 Data Quality Checks",
        "",
        "### Duplicate Rows, IDs, and Business Keys",
        "",
        _df_to_markdown(dups_df),
        "",
        "### Phone Number Quality (11-Digit Starting with `01`)",
        "",
        _df_to_markdown(phones_df),
        "",
        "### Negative Value Checks",
        "",
        _df_to_markdown(neg_df),
        "",
        "### Catalog Zero-Price, Manual Item, and Customer Default Checks",
        "",
        _df_to_markdown(cat_items_df),
        "",
        "### Invoice Arithmetic Consistency",
        "",
        _df_to_markdown(arith_summary_df),
        "",
        f"> Note: {failing_amount_only} of {failing_items_total} invoices failing `sum(items.lineTotal) == subtotal` are `amountOnly = True` invoices with `items = []` (`sum = 0`) and `subtotal > 0`.",
        "",
        "## T1.4 Pain Points",
        "",
        _df_to_markdown(pain_df),
        "",
        "## T1.5 Requirement Gathering & Data Gaps",
        "",
        "### Business Questions & Required KPIs (PLAN.md Phases 5-9)",
        "",
        _df_to_markdown(req_df),
        "",
        "### Explicit Data Gaps (Cannot Be Answered from Current Backup)",
        "",
        _df_to_markdown(gaps_df),
        "",
    ]
    return "\n".join(sections)


def write_audit_report(
    output_path: str | Path = "reports/data_audit.md",
    backup_path: str | Path = DEFAULT_BACKUP_PATH,
) -> Path:
    """Load the backup, generate the Markdown audit report, and write it as UTF-8."""
    stores = load_backup(backup_path)
    report = generate_audit_report(stores)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    return out


if __name__ == "__main__":
    written = write_audit_report()
    print(f"Wrote {written.as_posix()}")
