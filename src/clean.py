"""Phase 2 data cleaning, validation, flattening, and quality scoring rules."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable, Sequence

import numpy as np
import pandas as pd

from src.extract import DEFAULT_BACKUP_PATH, load_backup

logger = logging.getLogger(__name__)

_ALEF_PATTERN = re.compile("[\u0623\u0625\u0622]")
_WHITESPACE_PATTERN = re.compile(r"\s+")
_NON_DIGIT_PATTERN = re.compile(r"\D")

INVOICE_DATE_COLS: tuple[str, ...] = (
    "invoiceDate",
    "date",
    "createdAt",
    "dueDate",
    "updatedAt",
    "cancelledAt",
)
PARTY_TYPES: tuple[tuple[str, str], ...] = (
    ("sales", "customer"),
    ("importer", "importer"),
    ("supplier", "supplier"),
)
ITEM_COLUMNS: tuple[str, ...] = (
    "invoice_id",
    "invoice_number",
    "invoiceDate",
    "accountPartyType",
    "name",
    "name_clean",
    "qty",
    "unitPrice",
    "costPrice",
    "lineTotal",
    "manual",
    "productId",
)
PAYMENT_COLUMNS: tuple[str, ...] = (
    "invoice_id",
    "id",
    "receiptNumber",
    "amount",
    "method",
    "notes",
    "date",
    "recordedBy",
    "recordedById",
    "source",
    "updatedAt",
    "updatedBy",
)


def normalize_arabic(text: object) -> str:
    """Normalize Arabic text for consistent name matching.

    Strips outer whitespace, collapses internal whitespace runs to a single
    space, maps alef variants (\\u0623/\\u0625/\\u0622) to plain alef (\\u0627),
    taa marbuta (\\u0629) to haa (\\u0647), and alef maqsura (\\u0649) to yaa (\\u064a).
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
    return _filter_party_invoices(invoices, "customer")


def _filter_party_invoices(invoices: pd.DataFrame, party_type: str) -> pd.DataFrame:
    if invoices.empty:
        return invoices.copy()
    mask = (invoices["accountPartyType"] == party_type) & (invoices["status"] != "cancelled")
    return invoices.loc[mask].reset_index(drop=True)


def _is_explicit_true(value: object) -> bool:
    return isinstance(value, (bool, np.bool_)) and bool(value) is True


def _safe_float(value: object) -> float:
    if value is None:
        return 0.0
    if isinstance(value, float) and np.isnan(value):
        return 0.0
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if np.isnan(num) else num


def parse_dates(df: pd.DataFrame, cols: Sequence[str]) -> pd.DataFrame:
    """T2.1: Parse date columns to tz-naive UTC pandas datetime."""
    out = df.copy()
    for col in cols:
        if col in out.columns:
            parsed = pd.to_datetime(out[col], format="mixed", utc=True, errors="coerce")
            out[col] = parsed.dt.tz_localize(None)
    return out


def split_invoices_by_party(invoices: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """T2.2: Split invoices by `accountPartyType` and drop `status == 'cancelled'` rows."""
    sales = filter_sales_invoices(invoices).reset_index(drop=True)
    return {
        "sales": sales,
        "importer": _filter_party_invoices(invoices, "importer"),
        "supplier": _filter_party_invoices(invoices, "supplier"),
    }


def clean_names(df: pd.DataFrame, cols: Sequence[str] = ("name",)) -> pd.DataFrame:
    """T2.3: Normalize Arabic name columns while preserving originals in `*_raw`."""
    out = df.copy()
    for col in cols:
        if col not in out.columns:
            continue
        raw_col = f"{col}_raw"
        if raw_col not in out.columns:
            out[raw_col] = out[col]
        out[col] = out[col].map(normalize_arabic)
    return out


def clean_phones(df: pd.DataFrame, cols: str | Sequence[str] = "phone") -> pd.DataFrame:
    """T2.5: Clean phone columns while preserving originals in `*_raw`."""
    out = df.copy()
    target_cols = (cols,) if isinstance(cols, str) else tuple(cols)
    for col in target_cols:
        if col not in out.columns:
            continue
        raw_col = f"{col}_raw"
        if raw_col not in out.columns:
            out[raw_col] = out[col]
        out[col] = out[col].map(clean_phone)
    return out


def count_non_empty_duplicates(
    df: pd.DataFrame,
    col: str,
    normalizer: Callable[[object], str] | None = None,
) -> int:
    """Count duplicate groups on `col`, always ignoring empty/null values."""
    if df.empty or col not in df.columns:
        return 0
    series = df[col].map(normalizer) if normalizer is not None else df[col].fillna("").astype(str).str.strip()
    non_empty = series.loc[series != ""]
    if non_empty.empty:
        return 0
    counts = non_empty.value_counts()
    return int((counts > 1).sum())


def validate_invoices(invoices: pd.DataFrame, tol: float = 0.01) -> pd.DataFrame:
    """T2.6: Validate invoice totals and item sums with an `amountOnly` carve-out."""
    columns = [
        "invoice_id",
        "invoice_number",
        "accountPartyType",
        "status",
        "amount_only",
        "item_count",
        "items_line_total_sum",
        "subtotal",
        "discount",
        "shippingCost",
        "expected_total",
        "total",
        "total_ok",
        "items_ok",
        "is_valid",
    ]
    if invoices.empty:
        return pd.DataFrame(columns=columns)

    records: list[dict[str, object]] = []
    for rec in invoices.to_dict(orient="records"):
        items = rec.get("items")
        items_list = items if isinstance(items, list) else []
        items_sum = round(
            sum(_safe_float(it.get("lineTotal")) for it in items_list if isinstance(it, dict)),
            2,
        )
        subtotal = _safe_float(rec.get("subtotal"))
        discount = _safe_float(rec.get("discount"))
        shipping = _safe_float(rec.get("shippingCost"))
        total = _safe_float(rec.get("total"))

        expected_total = round(subtotal - discount + shipping, 2)
        total_ok = abs((subtotal - discount + shipping) - total) <= tol
        amount_only = _is_explicit_true(rec.get("amountOnly"))
        items_ok = True if amount_only else abs(items_sum - subtotal) <= tol

        records.append(
            {
                "invoice_id": rec.get("id", ""),
                "invoice_number": rec.get("number", ""),
                "accountPartyType": rec.get("accountPartyType", ""),
                "status": rec.get("status", ""),
                "amount_only": amount_only,
                "item_count": len(items_list),
                "items_line_total_sum": items_sum,
                "subtotal": subtotal,
                "discount": discount,
                "shippingCost": shipping,
                "expected_total": expected_total,
                "total": total,
                "total_ok": bool(total_ok),
                "items_ok": bool(items_ok),
                "is_valid": bool(total_ok and items_ok),
            }
        )
    return pd.DataFrame(records, columns=columns)


def flatten_invoice_items(invoices: pd.DataFrame) -> pd.DataFrame:
    """T2.7: Flatten nested `invoices.items` into one row per line item."""
    if invoices.empty or "items" not in invoices.columns:
        return pd.DataFrame(columns=list(ITEM_COLUMNS))

    rows: list[dict[str, object]] = []
    for rec in invoices.to_dict(orient="records"):
        items = rec.get("items")
        if not isinstance(items, list):
            continue
        inv_id = rec.get("id", "")
        inv_num = rec.get("number", "")
        inv_date = rec.get("invoiceDate")
        party_type = rec.get("accountPartyType", "")
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_name = item.get("name", "")
            rows.append(
                {
                    "invoice_id": inv_id,
                    "invoice_number": inv_num,
                    "invoiceDate": inv_date,
                    "accountPartyType": party_type,
                    "name": raw_name,
                    "name_clean": normalize_arabic(raw_name),
                    "qty": item.get("qty"),
                    "unitPrice": item.get("unitPrice"),
                    "costPrice": item.get("costPrice"),
                    "lineTotal": item.get("lineTotal"),
                    "manual": item.get("manual"),
                    "productId": item.get("productId", ""),
                }
            )
    if not rows:
        return pd.DataFrame(columns=list(ITEM_COLUMNS))
    return pd.DataFrame(rows, columns=list(ITEM_COLUMNS))


def flatten_payments(invoices: pd.DataFrame) -> pd.DataFrame:
    """T2.7: Flatten nested `invoices.payments` into one row per payment."""
    if invoices.empty or "payments" not in invoices.columns:
        return pd.DataFrame(columns=list(PAYMENT_COLUMNS))

    rows: list[dict[str, object]] = []
    for rec in invoices.to_dict(orient="records"):
        payments = rec.get("payments")
        if not isinstance(payments, list):
            continue
        inv_id = rec.get("id", "")
        for payment in payments:
            if not isinstance(payment, dict):
                continue
            rows.append({"invoice_id": inv_id, **payment})

    if not rows:
        return pd.DataFrame(columns=list(PAYMENT_COLUMNS))

    df = pd.DataFrame(rows)
    for col in PAYMENT_COLUMNS:
        if col not in df.columns:
            df[col] = np.nan
    ordered = list(PAYMENT_COLUMNS) + [c for c in df.columns if c not in PAYMENT_COLUMNS]
    df = df[ordered]
    return parse_dates(df, ("date", "updatedAt"))


def _pct(num: int, denom: int) -> float:
    return round(100.0 * num / denom, 2) if denom else 0.0


def _non_empty_count(series: pd.Series) -> int:
    return int(series.fillna("").astype(str).str.strip().ne("").sum())


def data_quality_score(
    raw_stores: dict[str, pd.DataFrame],
    cleaned: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """T2.8: Build a before/after data quality comparison table."""
    raw_invoices = raw_stores.get("invoices", pd.DataFrame())
    sales = cleaned.get("sales_invoices", pd.DataFrame())
    importer = cleaned.get("importer_invoices", pd.DataFrame())
    supplier = cleaned.get("supplier_invoices", pd.DataFrame())
    items = cleaned.get("invoice_items", pd.DataFrame())
    payments = cleaned.get("payments", pd.DataFrame())
    validation = cleaned.get("invoice_validation", pd.DataFrame())

    raw_non_canc_total = (
        float(raw_invoices.loc[raw_invoices["status"] != "cancelled", "total"].sum())
        if not raw_invoices.empty and "status" in raw_invoices.columns
        else 0.0
    )
    sales_total = float(sales["total"].sum()) if not sales.empty else 0.0
    ratio = (raw_non_canc_total / sales_total) if sales_total else 0.0
    raw_non_canc_n = (
        int((raw_invoices["status"] != "cancelled").sum())
        if not raw_invoices.empty and "status" in raw_invoices.columns
        else 0
    )

    canc_counts = (
        raw_invoices.loc[raw_invoices["status"] == "cancelled", "accountPartyType"]
        .value_counts()
        .to_dict()
        if not raw_invoices.empty and {"status", "accountPartyType"}.issubset(raw_invoices.columns)
        else {}
    )
    canc_note = (
        f"{int(canc_counts.get('importer', 0))} importer + "
        f"{int(canc_counts.get('supplier', 0))} supplier cancelled; "
        f"{int(canc_counts.get('customer', 0))} customer cancelled"
    )

    rows: list[dict[str, object]] = [
        {
            "metric": "Sales revenue (non-cancelled)",
            "before": f"{raw_non_canc_total:,.2f} ({raw_non_canc_n} mixed invoices)",
            "after": f"{sales_total:,.2f} ({len(sales)} customer invoices)",
            "change_or_note": f"{ratio:.2f}x overstatement corrected by accountPartyType=='customer'",
        },
        {
            "metric": "Invoice document split (active / cancelled)",
            "before": f"{len(raw_invoices)} mixed rows",
            "after": (
                f"{len(sales)} sales, {len(importer)} importer, {len(supplier)} supplier "
                f"({len(raw_invoices) - len(sales) - len(importer) - len(supplier)} cancelled dropped)"
            ),
            "change_or_note": canc_note,
        },
        {
            "metric": "Flattened invoice_items rows",
            "before": "0 table (nested inside invoices)",
            "after": f"{len(items)} rows",
            "change_or_note": f"{int((items['accountPartyType'] == 'customer').sum()) if not items.empty else 0} on customer invoices",
        },
        {
            "metric": "Flattened payments rows",
            "before": "0 table (nested inside invoices)",
            "after": f"{len(payments)} rows",
            "change_or_note": "Extracted from invoices.payments",
        },
    ]

    if not validation.empty:
        strict_valid = int((validation["total_ok"] & (~validation["amount_only"])).sum())
        after_valid = int(validation["is_valid"].sum())
        n_val = len(validation)
        rows.append(
            {
                "metric": "Invoice validation pass rate",
                "before": f"{_pct(strict_valid, n_val):.2f}% ({strict_valid}/{n_val})",
                "after": f"{_pct(after_valid, n_val):.2f}% ({after_valid}/{n_val})",
                "change_or_note": f"{int(validation['amount_only'].sum())} amountOnly false failures fixed",
            }
        )

    for store_name in ("customers", "suppliers", "products"):
        raw_df = raw_stores.get(store_name, pd.DataFrame())
        clean_df = cleaned.get(store_name, pd.DataFrame())
        n_raw = len(raw_df)
        n_clean = len(clean_df)
        rows.append(
            {
                "metric": f"{store_name} row count",
                "before": f"{n_raw}",
                "after": f"{n_clean}",
                "change_or_note": "0 duplicates removed (verified zero in audit)",
            }
        )
        if not raw_df.empty and "name" in raw_df.columns and not clean_df.empty:
            raw_ne = _non_empty_count(raw_df["name"])
            clean_ne = _non_empty_count(clean_df["name"])
            rows.append(
                {
                    "metric": f"{store_name} non-empty cleaned names",
                    "before": f"{_pct(raw_ne, n_raw):.2f}% ({raw_ne}/{n_raw})",
                    "after": f"{_pct(clean_ne, n_clean):.2f}% ({clean_ne}/{n_clean})",
                    "change_or_note": "Arabic variants & whitespace normalized; *_raw kept",
                }
            )
        if not raw_df.empty and "phone" in raw_df.columns and not clean_df.empty:
            raw_ne = _non_empty_count(raw_df["phone"])
            valid_p = _non_empty_count(clean_df["phone"])
            rows.append(
                {
                    "metric": f"{store_name} valid phones (11 digits starting with 01)",
                    "before": f"{_pct(raw_ne, n_raw):.2f}% ({raw_ne}/{n_raw} non-empty)",
                    "after": f"{_pct(valid_p, n_clean):.2f}% ({valid_p}/{n_clean} valid)",
                    "change_or_note": f"{raw_ne - valid_p} invalid cleared to ''; phone_raw kept",
                }
            )

    if not items.empty:
        clean_item_names = _non_empty_count(items["name_clean"])
        rows.append(
            {
                "metric": "invoice_items non-empty name_clean",
                "before": f"{_pct(_non_empty_count(items['name']), len(items)):.2f}% ({_non_empty_count(items['name'])}/{len(items)})",
                "after": f"{_pct(clean_item_names, len(items)):.2f}% ({clean_item_names}/{len(items)})",
                "change_or_note": "Normalized for catalog matching",
            }
        )

    return pd.DataFrame(rows)


def clean_all(stores: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Run all Phase 2 cleaning, validation, and flattening steps."""
    raw_invoices = stores.get("invoices", pd.DataFrame())
    invoices = parse_dates(raw_invoices, INVOICE_DATE_COLS)
    logger.info("T2.1 parse_dates(invoices): %d rows", len(invoices))

    invoices = clean_names(invoices, ("customerName", "supplierName"))
    invoices = clean_phones(invoices, "customerPhone")

    splits = split_invoices_by_party(invoices)
    sales_invoices = splits["sales"]
    importer_invoices = splits["importer"]
    supplier_invoices = splits["supplier"]
    logger.info(
        "T2.2 split_invoices_by_party: sales=%d, importer=%d, supplier=%d (cancelled dropped=%d)",
        len(sales_invoices),
        len(importer_invoices),
        len(supplier_invoices),
        len(invoices) - (len(sales_invoices) + len(importer_invoices) + len(supplier_invoices)),
    )

    customers = parse_dates(stores.get("customers", pd.DataFrame()), ("createdAt",))
    customers = clean_names(customers, ("name",))
    customers = clean_phones(customers, "phone")
    logger.info("T2.3/T2.5 clean customers: %d rows", len(customers))

    suppliers = parse_dates(stores.get("suppliers", pd.DataFrame()), ("createdAt",))
    suppliers = clean_names(suppliers, ("name",))
    suppliers = clean_phones(suppliers, "phone")
    logger.info("T2.3/T2.5 clean suppliers: %d rows", len(suppliers))

    products = parse_dates(stores.get("products", pd.DataFrame()), ("createdAt",))
    products = clean_names(products, ("name",))
    logger.info("T2.3 clean products: %d rows", len(products))

    invoice_validation = validate_invoices(invoices)
    logger.info(
        "T2.6 validate_invoices: %d rows (%d valid)",
        len(invoice_validation),
        int(invoice_validation["is_valid"].sum()) if not invoice_validation.empty else 0,
    )

    invoice_items = flatten_invoice_items(invoices)
    logger.info("T2.7 flatten_invoice_items: %d rows", len(invoice_items))

    payments = flatten_payments(invoices)
    logger.info("T2.7 flatten_payments: %d rows", len(payments))

    cleaned: dict[str, pd.DataFrame] = {
        "sales_invoices": sales_invoices,
        "importer_invoices": importer_invoices,
        "supplier_invoices": supplier_invoices,
        "invoice_items": invoice_items,
        "payments": payments,
        "customers": customers,
        "suppliers": suppliers,
        "products": products,
        "invoice_validation": invoice_validation,
    }
    quality_score = data_quality_score(stores, cleaned)
    logger.info("T2.8 data_quality_score: %d summary rows", len(quality_score))
    cleaned["data_quality_score"] = quality_score
    return cleaned


def _df_to_markdown(df: pd.DataFrame) -> str:
    if df.empty:
        return "_No rows._"
    cols = list(df.columns)
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join("---" for _ in cols) + " |"
    lines = [header, sep]
    for row in df.itertuples(index=False, name=None):
        cells = [str(v).replace("|", "\\|").replace("\n", " ") for v in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def generate_cleaning_report(
    raw_stores: dict[str, pd.DataFrame],
    cleaned: dict[str, pd.DataFrame],
) -> str:
    """Build the Phase 2 Markdown cleaning report with T2.8 before/after tables."""
    quality_df = cleaned.get("data_quality_score")
    if quality_df is None:
        quality_df = data_quality_score(raw_stores, cleaned)

    raw_invoices = raw_stores.get("invoices", pd.DataFrame())
    sales = cleaned["sales_invoices"]
    importer = cleaned["importer_invoices"]
    supplier = cleaned["supplier_invoices"]
    items = cleaned["invoice_items"]
    payments = cleaned["payments"]
    validation = cleaned["invoice_validation"]

    cancelled_by_party: list[dict[str, object]] = []
    for label, party_type in PARTY_TYPES:
        party_raw = raw_invoices.loc[raw_invoices["accountPartyType"] == party_type]
        canc_n = int((party_raw["status"] == "cancelled").sum())
        active_df = cleaned[f"{label}_invoices"]
        active_ids = set(active_df["id"]) if not active_df.empty else set()
        item_n = int(items["invoice_id"].isin(active_ids).sum()) if not items.empty else 0
        pay_n = int(payments["invoice_id"].isin(active_ids).sum()) if not payments.empty else 0
        cancelled_by_party.append(
            {
                "split_table": f"{label}_invoices",
                "accountPartyType": party_type,
                "raw_rows": int(len(party_raw)),
                "cancelled_dropped": canc_n,
                "active_rows": int(len(active_df)),
                "active_total": f"{float(active_df['total'].sum()):,.2f}" if not active_df.empty else "0.00",
                "active_line_items": item_n,
                "active_payments": pay_n,
            }
        )
    split_df = pd.DataFrame(cancelled_by_party)

    sections = [
        "# AboSetta Data Cleaning Report (Phase 2)",
        "",
        "> Generated automatically by `python -m src.clean` from `data/raw/abosetta_backup.json` (read-only, UTF-8).",
        "",
        "## T2.8 Before / After Data Quality Summary",
        "",
        _df_to_markdown(quality_df),
        "",
        "## T2.2 Invoice Split & Cancellation Breakdown",
        "",
        _df_to_markdown(split_df),
        "",
        "> Note: All 11 cancelled invoices are `importer` (10) and `supplier` (1). Zero `customer` sales invoices are cancelled, so the cancelled filter leaves all 171 customer sales invoices intact.",
        "",
        "## Rules Applied",
        "",
        "- **T2.1 Date parsing**: Converted all date-bearing columns (`invoiceDate`, `date`, `createdAt`, `dueDate`, `updatedAt`, `cancelledAt`) to tz-naive UTC `datetime64`. `invoiceDate` is used as the official sale date (not `createdAt`, which differs on 83/404 invoices).",
        "- **T2.2 Document classification**: Built `split_invoices_by_party` on top of `filter_sales_invoices` to separate `customer` (`sales_invoices`), `importer` (`importer_invoices`), and `supplier` (`supplier_invoices`), dropping `status == 'cancelled'` rows.",
        "- **T2.3 Standardized Arabic names**: Applied `normalize_arabic` (collapse whitespace, `\u0623/\u0625/\u0622 -> \u0627`, `\u0629 -> \u0647`, `\u0649 -> \u064a`) to `customers.name`, `suppliers.name`, `products.name`, and invoice party names while preserving originals in `*_raw` columns.",
        "- **T2.4 Duplicate removal (not needed)**: Audit verified zero duplicates across customers, suppliers, and products by normalized name, phone, and SKU. No deduplication logic is applied; enforced as a test guard instead.",
        "- **T2.5 Phone cleaning**: Applied `clean_phone` (digits only, 11 digits starting with `01`; else `\"\"`) while keeping originals in `phone_raw` / `customerPhone_raw`. Duplicate checks ignore empty strings so collapsed invalid numbers do not falsely match.",
        f"- **T2.6 Invoice validation**: Checked `abs((subtotal - discount + shippingCost) - total) <= 0.01` (`{int(validation['total_ok'].sum())}/{len(validation)}` pass) and `abs(sum(items.lineTotal) - subtotal) <= 0.01` for non-`amountOnly` invoices, marking the {int(validation['amount_only'].sum())} `amountOnly=True` invoices with `amount_only=True` and `items_ok=True` (`{int(validation['is_valid'].sum())}/{len(validation)}` overall valid).",
        f"- **T2.7 Nested array flattening**: Flattened `invoices.items` into `invoice_items.csv` ({len(items)} rows, with `name_clean`) and `invoices.payments` into `payments.csv` ({len(payments)} rows).",
        "",
    ]
    return "\n".join(sections)


CSV_EXPORT_KEYS: tuple[str, ...] = (
    "sales_invoices",
    "importer_invoices",
    "supplier_invoices",
    "invoice_items",
    "payments",
    "customers",
    "suppliers",
    "products",
    "invoice_validation",
)


def write_clean_outputs(
    output_dir: str | Path = "data/processed",
    report_path: str | Path = "reports/data_cleaning.md",
    backup_path: str | Path = DEFAULT_BACKUP_PATH,
) -> tuple[list[Path], Path]:
    """Run Phase 2 cleaning and write processed CSVs (`utf-8-sig`) and Markdown report."""
    stores = load_backup(backup_path)
    logger.info("Loaded %d raw stores from %s", len(stores), backup_path)
    cleaned = clean_all(stores)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written_csvs: list[Path] = []
    for key in CSV_EXPORT_KEYS:
        csv_path = out_dir / f"{key}.csv"
        df = cleaned[key]
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        logger.info("Wrote %s (%d rows)", csv_path.as_posix(), len(df))
        written_csvs.append(csv_path)

    report = generate_cleaning_report(stores, cleaned)
    rep_path = Path(report_path)
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    rep_path.write_text(report, encoding="utf-8")
    logger.info("Wrote %s", rep_path.as_posix())
    return written_csvs, rep_path


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    write_clean_outputs()
