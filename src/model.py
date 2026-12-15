"""Phase 4 star-schema warehouse builder and SQLite loader."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from src.clean import _is_explicit_true, normalize_arabic, parse_dates

AMOUNT_ONLY_KEY = "AMOUNT-ONLY"
MANUAL_PREFIX = "MANUAL-"
UNKNOWN_STORE_KEY = "UNKNOWN"
UNKNOWN_STORE_NAME = "Unassigned"

WAREHOUSE_TABLES: tuple[str, ...] = (
    "Dim_Date",
    "Dim_Product",
    "Dim_Customer",
    "Dim_Store",
    "Dim_Supplier",
    "Fact_Sales",
    "Fact_Sales_Invoice",
    "Fact_Purchases",
)

WAREHOUSE_VIEWS: dict[str, str] = {
    "sales_daily": """
        SELECT
            d.date_key,
            d.date,
            d.weekday,
            COUNT(f.sales_key) AS line_count,
            COALESCE(SUM(f.quantity), 0.0) AS total_quantity,
            COALESCE(SUM(f.sales_amount), 0.0) AS gross_sales
        FROM Dim_Date AS d
        LEFT JOIN Fact_Sales AS f ON f.date_key = d.date_key
        GROUP BY d.date_key, d.date, d.weekday
        ORDER BY d.date
    """.strip(),
    "sales_by_branch": """
        SELECT
            f.store_key,
            COALESCE(s.store_name, 'Unassigned') AS store_name,
            COUNT(f.sales_key) AS line_count,
            COALESCE(SUM(f.quantity), 0.0) AS total_quantity,
            COALESCE(SUM(f.sales_amount), 0.0) AS gross_sales
        FROM Fact_Sales AS f
        LEFT JOIN Dim_Store AS s ON f.store_key = s.store_key
        GROUP BY f.store_key, COALESCE(s.store_name, 'Unassigned')
        ORDER BY gross_sales DESC
    """.strip(),
    "sales_by_product": """
        SELECT
            p.product_key,
            p.product_name,
            p.source,
            p.catalog_match,
            COUNT(f.sales_key) AS line_count,
            COALESCE(SUM(f.quantity), 0.0) AS total_quantity,
            COALESCE(SUM(f.sales_amount), 0.0) AS gross_sales
        FROM Fact_Sales AS f
        JOIN Dim_Product AS p ON f.product_key = p.product_key
        GROUP BY p.product_key, p.product_name, p.source, p.catalog_match
        ORDER BY gross_sales DESC
    """.strip(),
    "purchases_by_supplier": """
        SELECT
            s.supplier_key,
            s.supplier_name,
            s.type AS supplier_type,
            COUNT(*) AS line_count,
            COALESCE(SUM(f.quantity), 0.0) AS total_quantity,
            COALESCE(SUM(f.amount), 0.0) AS total_amount
        FROM Fact_Purchases AS f
        JOIN Dim_Supplier AS s ON f.supplier_key = s.supplier_key
        GROUP BY s.supplier_key, s.supplier_name, s.type
        ORDER BY total_amount DESC
    """.strip(),
}


def _non_empty_str_or_none(value: object) -> str | None:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    text = str(value).strip()
    return text if text else None


def _to_date_key(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce")
    return dt.dt.strftime("%Y%m%d").astype(int)


def _safe_float(value: object) -> float:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return 0.0
    return float(value)  # type: ignore[arg-type]


def build_dim_date(
    sales_invoices: pd.DataFrame,
    importer_invoices: pd.DataFrame,
    supplier_purchases: pd.DataFrame,
) -> pd.DataFrame:
    """Build contiguous daily Dim_Date covering all sales and purchase dates."""
    sp_parsed = parse_dates(supplier_purchases, ("invoiceDate",))
    date_series = [
        pd.to_datetime(df["invoiceDate"], errors="coerce").dropna()
        for df in (sales_invoices, importer_invoices, sp_parsed)
        if not df.empty and "invoiceDate" in df.columns
    ]
    non_empty = [s for s in date_series if not s.empty]
    columns = ["date_key", "date", "day", "week", "month", "quarter", "year", "weekday"]
    if not non_empty:
        return pd.DataFrame(columns=columns)

    min_date = min(s.min() for s in non_empty).normalize()
    max_date = max(s.max() for s in non_empty).normalize()
    dates = pd.date_range(min_date, max_date, freq="D")

    return pd.DataFrame(
        {
            "date_key": dates.strftime("%Y%m%d").astype(int),
            "date": dates.strftime("%Y-%m-%d"),
            "day": dates.day.astype(int),
            "week": dates.isocalendar().week.astype(int).to_numpy(),
            "month": dates.month.astype(int),
            "quarter": dates.quarter.astype(int),
            "year": dates.year.astype(int),
            "weekday": dates.day_name(),
        },
        columns=columns,
    )


def build_dim_store(branches: pd.DataFrame) -> pd.DataFrame:
    """Build Dim_Store from branches plus a synthetic UNKNOWN row for unassigned sales."""
    columns = ["store_key", "store_name", "address"]
    unknown_row = pd.DataFrame(
        [{"store_key": UNKNOWN_STORE_KEY, "store_name": UNKNOWN_STORE_NAME, "address": None}],
        columns=columns,
    )
    if branches.empty:
        return unknown_row
    real_stores = pd.DataFrame(
        {
            "store_key": branches["id"].astype(str),
            "store_name": branches["name"].fillna("").astype(str).str.strip(),
            "address": branches["address"].fillna("").astype(str).str.strip(),
        },
        columns=columns,
    )
    return pd.concat([real_stores, unknown_row], ignore_index=True)


def build_dim_customer(customers: pd.DataFrame, dim_store: pd.DataFrame) -> pd.DataFrame:
    """Build Dim_Customer without a segment column (RFM segmentation is Phase 6)."""
    columns = ["customer_key", "customer_name", "phone", "branch"]
    if customers.empty:
        return pd.DataFrame(columns=columns)

    store_names = (
        dict(zip(dim_store["store_key"], dim_store["store_name"]))
        if not dim_store.empty
        else {}
    )
    branches_col = [
        store_names.get(key, key) if (key := _non_empty_str_or_none(val)) is not None else None
        for val in customers.get("branchId", pd.Series(dtype=object))
    ]
    return pd.DataFrame(
        {
            "customer_key": customers["id"].astype(str),
            "customer_name": customers["name"].fillna("").astype(str),
            "phone": customers["phone"].fillna("").astype(str),
            "branch": branches_col,
        },
        columns=columns,
    ).reset_index(drop=True)


def build_dim_supplier(suppliers: pd.DataFrame) -> pd.DataFrame:
    """Build Dim_Supplier from cleaned suppliers."""
    columns = ["supplier_key", "supplier_name", "phone", "type"]
    if suppliers.empty:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(
        {
            "supplier_key": suppliers["id"].astype(str),
            "supplier_name": suppliers["name"].fillna("").astype(str),
            "phone": suppliers["phone"].fillna("").astype(str),
            "type": suppliers["type"].fillna("").astype(str),
        },
        columns=columns,
    ).reset_index(drop=True)


def build_dim_product(
    products: pd.DataFrame,
    sales_invoices: pd.DataFrame,
    importer_invoices: pd.DataFrame,
    invoice_items: pd.DataFrame,
) -> pd.DataFrame:
    """Build Dim_Product with catalog rows, manual item-name rows, and AMOUNT-ONLY."""
    columns = [
        "product_key",
        "product_name",
        "source",
        "sku",
        "cost_price",
        "sale_price",
        "catalog_match",
    ]
    rows: list[dict[str, object]] = []

    catalog_names: set[str] = set()
    if not products.empty:
        for rec in products.to_dict(orient="records"):
            norm_name = normalize_arabic(rec.get("name"))
            if norm_name:
                catalog_names.add(norm_name)
            rows.append(
                {
                    "product_key": str(rec["id"]),
                    "product_name": norm_name,
                    "source": "catalog",
                    "sku": _non_empty_str_or_none(rec.get("sku")),
                    "cost_price": _safe_float(rec.get("costPrice")),
                    "sale_price": _safe_float(rec.get("salePrice")),
                    "catalog_match": True,
                }
            )

    active_inv_ids = set()
    if not sales_invoices.empty:
        active_inv_ids.update(sales_invoices["id"].astype(str))
    if not importer_invoices.empty:
        active_inv_ids.update(importer_invoices["id"].astype(str))

    manual_names: set[str] = set()
    if not invoice_items.empty and active_inv_ids:
        relevant_items = invoice_items.loc[invoice_items["invoice_id"].astype(str).isin(active_inv_ids)]
        for raw_name in relevant_items["name_clean"].tolist():
            norm_name = normalize_arabic(raw_name)
            if norm_name:
                manual_names.add(norm_name)

    for norm_name in sorted(manual_names):
        rows.append(
            {
                "product_key": f"{MANUAL_PREFIX}{norm_name}",
                "product_name": norm_name,
                "source": "manual",
                "sku": None,
                "cost_price": None,
                "sale_price": None,
                "catalog_match": norm_name in catalog_names,
            }
        )

    rows.append(
        {
            "product_key": AMOUNT_ONLY_KEY,
            "product_name": AMOUNT_ONLY_KEY,
            "source": "amount_only",
            "sku": None,
            "cost_price": None,
            "sale_price": None,
            "catalog_match": False,
        }
    )

    return pd.DataFrame(rows, columns=columns)


def build_fact_sales(
    sales_invoices: pd.DataFrame,
    invoice_items: pd.DataFrame,
) -> pd.DataFrame:
    """Build Fact_Sales at invoice-line grain plus synthetic rows for amountOnly invoices."""
    columns = [
        "sales_key",
        "invoice_key",
        "date_key",
        "product_key",
        "customer_key",
        "store_key",
        "quantity",
        "unit_price",
        "sales_amount",
    ]
    if sales_invoices.empty:
        return pd.DataFrame(columns=columns)

    inv = sales_invoices.copy()
    inv["_is_amount_only"] = inv.get("amountOnly", pd.Series(False, index=inv.index)).map(_is_explicit_true)
    inv["_date_key"] = _to_date_key(inv["invoiceDate"])
    inv["_store_key"] = inv.get("branchId", pd.Series(None, index=inv.index)).map(
        lambda val: _non_empty_str_or_none(val) or UNKNOWN_STORE_KEY
    )
    inv_meta = inv.set_index("id")[["_date_key", "customerId", "_store_key", "_is_amount_only", "total"]]

    frames: list[pd.DataFrame] = []

    normal_ids = set(inv.loc[~inv["_is_amount_only"], "id"].astype(str))
    if not invoice_items.empty and normal_ids:
        line_items = invoice_items.loc[invoice_items["invoice_id"].astype(str).isin(normal_ids)].copy()
        if not line_items.empty:
            line_items["_line_no"] = line_items.groupby("invoice_id", sort=False).cumcount() + 1
            joined = line_items.join(inv_meta, on="invoice_id", how="inner")
            frames.append(
                pd.DataFrame(
                    {
                        "sales_key": joined["invoice_id"].astype(str) + "#" + joined["_line_no"].astype(str),
                        "invoice_key": joined["invoice_id"].astype(str),
                        "date_key": joined["_date_key"].astype(int),
                        "product_key": MANUAL_PREFIX + joined["name_clean"].map(normalize_arabic),
                        "customer_key": joined["customerId"].astype(str),
                        "store_key": joined["_store_key"],
                        "quantity": joined["qty"].astype(float),
                        "unit_price": joined["unitPrice"].astype(float),
                        "sales_amount": joined["lineTotal"].astype(float),
                    },
                    columns=columns,
                )
            )

    amount_only_inv = inv.loc[inv["_is_amount_only"]]
    if not amount_only_inv.empty:
        frames.append(
            pd.DataFrame(
                {
                    "sales_key": amount_only_inv["id"].astype(str) + f"#{AMOUNT_ONLY_KEY}",
                    "invoice_key": amount_only_inv["id"].astype(str),
                    "date_key": amount_only_inv["_date_key"].astype(int),
                    "product_key": AMOUNT_ONLY_KEY,
                    "customer_key": amount_only_inv["customerId"].astype(str),
                    "store_key": amount_only_inv["_store_key"],
                    "quantity": np.nan,
                    "unit_price": np.nan,
                    "sales_amount": amount_only_inv["total"].astype(float),
                },
                columns=columns,
            )
        )

    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)


def build_fact_sales_invoice(
    sales_invoices: pd.DataFrame,
    invoice_items: pd.DataFrame,
) -> pd.DataFrame:
    """Build Fact_Sales_Invoice at invoice grain from non-cancelled customer sales invoices."""
    columns = [
        "invoice_key",
        "invoice_number",
        "date_key",
        "customer_key",
        "store_key",
        "subtotal",
        "discount",
        "shipping_cost",
        "total",
        "line_count",
        "amount_only",
    ]
    if sales_invoices.empty:
        return pd.DataFrame(columns=columns)

    inv = sales_invoices.copy()
    inv_ids = inv["id"].astype(str)
    if not invoice_items.empty and "invoice_id" in invoice_items.columns:
        counts = invoice_items.groupby(invoice_items["invoice_id"].astype(str)).size()
        line_counts = inv_ids.map(counts).fillna(0).astype(int)
    else:
        line_counts = pd.Series(0, index=inv.index, dtype=int)

    amount_only_series = inv.get("amountOnly", pd.Series(False, index=inv.index)).map(_is_explicit_true).astype(bool)
    store_series = inv.get("branchId", pd.Series(None, index=inv.index)).map(
        lambda val: _non_empty_str_or_none(val) or UNKNOWN_STORE_KEY
    )

    return pd.DataFrame(
        {
            "invoice_key": inv_ids,
            "invoice_number": inv.get("number", pd.Series("", index=inv.index)).fillna("").astype(str),
            "date_key": _to_date_key(inv["invoiceDate"]),
            "customer_key": inv["customerId"].astype(str),
            "store_key": store_series,
            "subtotal": inv["subtotal"].map(_safe_float).astype(float),
            "discount": inv["discount"].map(_safe_float).astype(float),
            "shipping_cost": inv.get("shippingCost", pd.Series(0.0, index=inv.index)).map(_safe_float).astype(float),
            "total": inv["total"].map(_safe_float).astype(float),
            "line_count": line_counts,
            "amount_only": amount_only_series,
        },
        columns=columns,
    ).reset_index(drop=True)


def build_fact_purchases(
    supplier_purchases: pd.DataFrame,
    importer_invoices: pd.DataFrame,
    invoice_items: pd.DataFrame,
) -> pd.DataFrame:
    """Build Fact_Purchases from supplierPurchases (productId) and importer invoices (manual)."""
    columns = [
        "date_key",
        "product_key",
        "supplier_key",
        "quantity",
        "unit_cost",
        "amount",
        "source",
    ]
    rows: list[dict[str, object]] = []

    if not supplier_purchases.empty:
        sp = parse_dates(supplier_purchases, ("invoiceDate",))
        sp["_date_key"] = _to_date_key(sp["invoiceDate"])
        for rec in sp.to_dict(orient="records"):
            items = rec.get("items")
            if not isinstance(items, list):
                continue
            date_key = int(rec["_date_key"])
            supplier_key = str(rec["supplierId"])
            for item in items:
                if not isinstance(item, dict):
                    continue
                rows.append(
                    {
                        "date_key": date_key,
                        "product_key": str(item["productId"]),
                        "supplier_key": supplier_key,
                        "quantity": _safe_float(item.get("qty")),
                        "unit_cost": _safe_float(item.get("unitCost")),
                        "amount": _safe_float(item.get("lineTotal")),
                        "source": "supplier_purchase",
                    }
                )

    if not importer_invoices.empty and not invoice_items.empty:
        imp = importer_invoices.copy()
        imp["_date_key"] = _to_date_key(imp["invoiceDate"])
        supplier_series = imp.get("supplierId", pd.Series("", index=imp.index)).fillna("").astype(str)
        fallback_series = imp.get("customerId", pd.Series("", index=imp.index)).fillna("").astype(str)
        imp["_supplier_key"] = supplier_series.where(supplier_series.str.strip() != "", fallback_series)
        imp_meta = imp.set_index("id")[["_date_key", "_supplier_key"]]

        imp_items = invoice_items.loc[invoice_items["invoice_id"].astype(str).isin(set(imp["id"].astype(str)))].copy()
        if not imp_items.empty:
            joined = imp_items.join(imp_meta, on="invoice_id", how="inner")
            for rec in joined.to_dict(orient="records"):
                rows.append(
                    {
                        "date_key": int(rec["_date_key"]),
                        "product_key": f"{MANUAL_PREFIX}{normalize_arabic(rec.get('name_clean'))}",
                        "supplier_key": str(rec["_supplier_key"]),
                        "quantity": _safe_float(rec.get("qty")),
                        "unit_cost": _safe_float(rec.get("unitPrice")),
                        "amount": _safe_float(rec.get("lineTotal")),
                        "source": "importer_invoice",
                    }
                )

    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


def build_star_schema(
    stores: dict[str, pd.DataFrame],
    cleaned: dict[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    """Build all Phase 4 dimension and fact tables from raw stores and Phase 2 cleaned data."""
    sales_invoices = cleaned.get("sales_invoices", pd.DataFrame())
    importer_invoices = cleaned.get("importer_invoices", pd.DataFrame())
    invoice_items = cleaned.get("invoice_items", pd.DataFrame())
    customers = cleaned.get("customers", pd.DataFrame())
    suppliers = cleaned.get("suppliers", pd.DataFrame())
    products = cleaned.get("products", pd.DataFrame())
    branches = stores.get("branches", pd.DataFrame())
    supplier_purchases = stores.get("supplierPurchases", pd.DataFrame())

    dim_date = build_dim_date(sales_invoices, importer_invoices, supplier_purchases)
    dim_store = build_dim_store(branches)
    dim_customer = build_dim_customer(customers, dim_store)
    dim_supplier = build_dim_supplier(suppliers)
    dim_product = build_dim_product(products, sales_invoices, importer_invoices, invoice_items)
    fact_sales = build_fact_sales(sales_invoices, invoice_items)
    fact_sales_invoice = build_fact_sales_invoice(sales_invoices, invoice_items)
    fact_purchases = build_fact_purchases(supplier_purchases, importer_invoices, invoice_items)

    return {
        "Dim_Date": dim_date,
        "Dim_Product": dim_product,
        "Dim_Customer": dim_customer,
        "Dim_Store": dim_store,
        "Dim_Supplier": dim_supplier,
        "Fact_Sales": fact_sales,
        "Fact_Sales_Invoice": fact_sales_invoice,
        "Fact_Purchases": fact_purchases,
    }


# Indexes on the join and filter keys the API uses (date, customer, store, product, supplier).
WAREHOUSE_INDEXES: dict[str, tuple[str, str]] = {
    "ix_fsi_date": ("Fact_Sales_Invoice", "date_key"),
    "ix_fsi_customer": ("Fact_Sales_Invoice", "customer_key"),
    "ix_fsi_store": ("Fact_Sales_Invoice", "store_key"),
    "ix_fs_date": ("Fact_Sales", "date_key"),
    "ix_fs_invoice": ("Fact_Sales", "invoice_key"),
    "ix_fs_product": ("Fact_Sales", "product_key"),
    "ix_fp_date": ("Fact_Purchases", "date_key"),
    "ix_fp_supplier": ("Fact_Purchases", "supplier_key"),
}


def _existing_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table_name})")}


def load_star_schema_sqlite(
    tables: dict[str, pd.DataFrame],
    db_path: str | Path,
) -> None:
    """Persist star-schema tables (idempotently via replace) and SQL views into SQLite."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    text_phone_dtypes = {"phone": "TEXT"}
    conn = sqlite3.connect(target)
    try:
        for table_name in WAREHOUSE_TABLES:
            df = tables[table_name]
            dtype_map = text_phone_dtypes if table_name in {"Dim_Customer", "Dim_Supplier"} else None
            df.to_sql(table_name, conn, if_exists="replace", index=False, dtype=dtype_map)

        for view_name, view_sql in WAREHOUSE_VIEWS.items():
            conn.execute(f"DROP VIEW IF EXISTS {view_name}")
            conn.execute(f"CREATE VIEW {view_name} AS {view_sql}")
        for index_name, (table_name, columns) in WAREHOUSE_INDEXES.items():
            if columns in _existing_columns(conn, table_name):
                conn.execute(f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} ({columns})")
        conn.commit()
    finally:
        conn.close()
