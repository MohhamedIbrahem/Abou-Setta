"""Phase 5 KPI and sales analytics queries over the SQLite warehouse."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from src.extract import DEFAULT_BACKUP_PATH, load_backup
from src.model import AMOUNT_ONLY_KEY, UNKNOWN_STORE_KEY

VALID_TREND_FREQS: tuple[str, ...] = ("day", "week")

# Whole line names (after Arabic normalisation) that are lump sums, not products: "total", "sum", "discount",
# "shipping". Lines with these names are left out of item rankings and demand trends; their sales stay in revenue.
NON_PRODUCT_LINE_NAMES: frozenset[str] = frozenset({
    "\u0627\u0644\u0627\u062c\u0645\u0627\u0644\u064a", "\u0627\u062c\u0645\u0627\u0644\u064a",
    "\u0627\u0644\u0645\u062c\u0645\u0648\u0639", "\u0645\u062c\u0645\u0648\u0639",
    "\u062e\u0635\u0645", "\u0627\u0644\u062e\u0635\u0645",
    "\u0634\u062d\u0646", "\u0627\u0644\u0634\u062d\u0646",
    "\u0645\u0635\u0627\u0631\u064a\u0641 \u0634\u062d\u0646",
    "\u0645\u0635\u0627\u0631\u064a\u0641 \u0627\u0644\u0634\u062d\u0646",
    "total", "grand total", "subtotal", "sum", "discount", "shipping",
})


def non_product_keys(conn: sqlite3.Connection) -> set[str]:
    """Dim_Product keys whose name is a lump-sum label (see NON_PRODUCT_LINE_NAMES), not a product."""
    from src.clean import normalize_arabic

    rows = conn.execute("SELECT product_key, product_name FROM Dim_Product").fetchall()
    return {str(k) for k, n in rows if normalize_arabic(n).lower() in NON_PRODUCT_LINE_NAMES}


class BranchNotFoundError(LookupError):
    """Raised when a requested branch_id does not exist in Dim_Store."""


def _normalize_date(value: date | datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("Date string cannot be empty")
        return date.fromisoformat(text).isoformat()
    raise ValueError(f"Unsupported date value: {value!r}")


def _validate_filters(
    conn: sqlite3.Connection,
    start_date: date | datetime | str | None,
    end_date: date | datetime | str | None,
    branch_id: str | None,
) -> tuple[str | None, str | None, str | None]:
    start_str = _normalize_date(start_date)
    end_str = _normalize_date(end_date)
    if start_str is not None and end_str is not None and start_str > end_str:
        raise ValueError("start_date must not be after end_date")

    if branch_id is not None:
        row = conn.execute(
            "SELECT 1 FROM Dim_Store WHERE store_key = ? LIMIT 1",
            (branch_id,),
        ).fetchone()
        if row is None:
            raise BranchNotFoundError(f"Unknown branch_id: {branch_id}")

    return start_str, end_str, branch_id


def _build_where(
    date_alias: str,
    fact_alias: str,
    start_str: str | None,
    end_str: str | None,
    branch_id: str | None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if start_str is not None:
        clauses.append(f"{date_alias}.date >= ?")
        params.append(start_str)
    if end_str is not None:
        clauses.append(f"{date_alias}.date <= ?")
        params.append(end_str)
    if branch_id is not None:
        clauses.append(f"{fact_alias}.store_key = ?")
        params.append(branch_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def _iso_week_key(date_str: str) -> tuple[int, int, str]:
    iso = date.fromisoformat(date_str).isocalendar()
    return iso.year, iso.week, f"{iso.year}-W{iso.week:02d}"


@lru_cache(maxsize=2)
def _cached_backup_stores(resolved_path: str) -> dict[str, pd.DataFrame]:
    return load_backup(resolved_path)


def _get_raw_store(
    store_name: str,
    override_df: pd.DataFrame | None,
    backup_path: str | Path | None,
) -> pd.DataFrame | None:
    if override_df is not None:
        return override_df
    path = Path(backup_path) if backup_path is not None else DEFAULT_BACKUP_PATH
    if not path.exists():
        return None
    stores = _cached_backup_stores(str(path.resolve()))
    return stores.get(store_name, pd.DataFrame())


def _extract_date_series(df: pd.DataFrame, cols: tuple[str, ...]) -> pd.Series:
    for col in cols:
        if col in df.columns:
            parsed = pd.to_datetime(df[col], format="mixed", utc=True, errors="coerce")
            return parsed.dt.tz_localize(None).dt.strftime("%Y-%m-%d")
    return pd.Series(pd.NA, index=df.index, dtype="object")


def _filter_df_by_date(
    df: pd.DataFrame,
    date_cols: tuple[str, ...],
    start_str: str | None,
    end_str: str | None,
) -> pd.DataFrame:
    if df.empty or (start_str is None and end_str is None):
        return df
    dates = _extract_date_series(df, date_cols)
    mask = dates.notna()
    if start_str is not None:
        mask &= dates >= start_str
    if end_str is not None:
        mask &= dates <= end_str
    return df.loc[mask]


def _wow_windows(
    conn: sqlite3.Connection, start_str: str | None, end_str: str | None
) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """The last 7 days of the selection and the 7 days before them.

    The selection ends on end_date, or on the last sales date when that is earlier (or no end_date is given).
    Returns None when the previous 7 days fall before start_date, i.e. the selection is too short to compare.
    """
    last = conn.execute(
        "SELECT MAX(d.date) FROM Fact_Sales_Invoice AS i JOIN Dim_Date AS d ON i.date_key = d.date_key"
    ).fetchone()[0]
    if last is None:
        return None
    end = min(str(last), end_str) if end_str else str(last)
    end_d = date.fromisoformat(end)
    cur = ((end_d - timedelta(days=6)).isoformat(), end)
    prev = ((end_d - timedelta(days=13)).isoformat(), (end_d - timedelta(days=7)).isoformat())
    if start_str is not None and prev[0] < start_str:
        return None
    return cur, prev


def _compute_wow_growth(
    conn: sqlite3.Connection,
    start_str: str | None,
    end_str: str | None,
    branch_id: str | None,
) -> tuple[float | None, dict[str, Any] | None]:
    """Week-over-week growth: revenue in the last 7 days vs the 7 days before (calendar days, zeros included).

    One definition is used everywhere (KPI card, insights, assistant), so a partial ISO week or a gap of empty
    weeks can no longer be compared against a full week.
    """
    windows = _wow_windows(conn, start_str, end_str)
    if windows is None:
        return None, None

    def revenue(a: str, b: str) -> float:
        where_sql, params = _build_where("d", "i", a, b, branch_id)
        row = conn.execute(
            f"SELECT COALESCE(SUM(i.total), 0.0) FROM Fact_Sales_Invoice AS i "
            f"JOIN Dim_Date AS d ON i.date_key = d.date_key {where_sql}",
            params,
        ).fetchone()
        return float(row[0] or 0.0)

    (c0, c1), (p0, p1) = windows
    cur, prev = revenue(c0, c1), revenue(p0, p1)
    basis = {"current_window": [c0, c1], "previous_window": [p0, p1],
             "current_revenue": round(cur, 2), "previous_revenue": round(prev, 2)}
    if prev == 0.0:
        return None, basis
    return round(((cur - prev) / prev) * 100.0, 2), basis


def _load_customer_keys(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT customer_key FROM Dim_Customer").fetchall()
    return {str(r[0]).strip() for r in rows if r[0] is not None and str(r[0]).strip()}


def _compute_return_metrics(
    conn: sqlite3.Connection,
    revenue: float,
    returns_df: pd.DataFrame | None,
    start_str: str | None,
    end_str: str | None,
    branch_id: str | None,
) -> tuple[float | None, float | None]:
    if returns_df is None:
        return None, None
    if returns_df.empty:
        rate = None if (branch_id is not None or revenue <= 0.0) else 0.0
        return rate, 0.0

    filtered = _filter_df_by_date(returns_df, ("date", "createdAt"), start_str, end_str)
    if filtered.empty:
        rate = None if (branch_id is not None or revenue <= 0.0) else 0.0
        return rate, 0.0

    party_col = (
        filtered["partyType"].fillna("").astype(str).str.strip()
        if "partyType" in filtered.columns
        else pd.Series("", index=filtered.index)
    )
    cust_col = (
        filtered["customerId"].fillna("").astype(str).str.strip()
        if "customerId" in filtered.columns
        else pd.Series("", index=filtered.index)
    )
    values = pd.to_numeric(filtered["returnedValue"], errors="coerce").fillna(0.0)

    importer_mask = party_col == "importer"
    importer_refunds_excluded = round(float(values.loc[importer_mask].sum()), 2)

    if branch_id is not None or revenue <= 0.0:
        return None, importer_refunds_excluded

    customer_keys = _load_customer_keys(conn)
    customer_mask = (party_col == "customer") & cust_col.isin(customer_keys)
    if not customer_mask.any():
        return 0.0, importer_refunds_excluded

    returned_total = float(values.loc[customer_mask].sum())
    return round((returned_total / revenue) * 100.0, 4), importer_refunds_excluded


def _compute_net_after_expenses(
    revenue: float,
    expenses_df: pd.DataFrame | None,
    start_str: str | None,
    end_str: str | None,
    branch_id: str | None,
) -> float | None:
    if branch_id is not None or expenses_df is None:
        return None
    if expenses_df.empty:
        return round(revenue, 2)
    filtered = _filter_df_by_date(expenses_df, ("createdAt", "date"), start_str, end_str)
    expenses_total = float(pd.to_numeric(filtered["amount"], errors="coerce").fillna(0.0).sum())
    return round(revenue - expenses_total, 2)


def _build_kpi_caveats(branch_id: str | None, expenses_missing: bool, returns_missing: bool) -> list[str]:
    caveats = [
        "gross_profit is unavailable (null): no COGS exists because all invoice line items have costPrice=0 and no productId link. net_after_expenses is Revenue minus Expenses and is NOT gross profit.",
        "conversion_rate is unavailable (null): no store visit or web traffic data exists in the backup.",
        "The returns store holds a single record (1,100.00, partyType='importer' linked to an importer invoice and supplier ID), which is excluded from customer return_rate (reported separately in importer_refunds_excluded). return_rate=0.0 means no customer returns are recorded, not that returns were verified to be zero.",
        "27 of 171 sales invoices (105,895.00, ~40% of revenue) have an empty branchId and are grouped under 'Unassigned'.",
        "Product-level analytics cover only the ~12.7% of sales lines (72/566) whose normalized manual item names match the product catalog.",
        "Expenses have no business date (only createdAt) and no branchId, so date filtering on net_after_expenses is approximate and branch-level net_after_expenses is unavailable.",
        "Sales-rep attribution is unavailable (salesId is empty on 399 of 404 invoices), so /sales/top-reps is omitted.",
    ]
    if branch_id is not None:
        caveats.append(
            "Filtered by branch_id: net_after_expenses and return_rate are null because expenses and returns lack reliable branch attribution."
        )
    if expenses_missing:
        caveats.append("Raw expenses store unavailable; net_after_expenses is null.")
    if returns_missing:
        caveats.append("Raw returns store unavailable; return_rate and importer_refunds_excluded are null.")
    return caveats


def get_kpi_summary(
    conn: sqlite3.Connection,
    start_date: date | datetime | str | None = None,
    end_date: date | datetime | str | None = None,
    branch_id: str | None = None,
    expenses: pd.DataFrame | None = None,
    returns: pd.DataFrame | None = None,
    backup_path: str | Path | None = None,
) -> dict[str, Any]:
    """Compute core Phase 5 KPIs from Fact_Sales_Invoice plus expenses and returns."""
    start_str, end_str, validated_branch = _validate_filters(conn, start_date, end_date, branch_id)
    where_sql, params = _build_where("d", "i", start_str, end_str, validated_branch)

    row = conn.execute(
        f"""
        SELECT
            COUNT(*) AS orders,
            COALESCE(SUM(i.total), 0.0) AS revenue
        FROM Fact_Sales_Invoice AS i
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        {where_sql}
        """,
        params,
    ).fetchone()

    orders = int(row[0] or 0)
    revenue = round(float(row[1] or 0.0), 2)
    aov = round(revenue / orders, 2) if orders > 0 else None
    wow_growth, wow_basis = _compute_wow_growth(conn, start_str, end_str, validated_branch)

    expenses_df = _get_raw_store("expenses", expenses, backup_path)
    returns_df = _get_raw_store("returns", returns, backup_path)

    return_rate, importer_refunds_excluded = _compute_return_metrics(
        conn, revenue, returns_df, start_str, end_str, validated_branch
    )
    net_after_expenses = _compute_net_after_expenses(revenue, expenses_df, start_str, end_str, validated_branch)

    return {
        "start_date": start_str,
        "end_date": end_str,
        "branch_id": validated_branch,
        "revenue": revenue,
        "orders": orders,
        "aov": aov,
        "return_rate": return_rate,
        "importer_refunds_excluded": importer_refunds_excluded,
        "net_after_expenses": net_after_expenses,
        "wow_growth": wow_growth,
        "wow_basis": wow_basis,
        "gross_profit": None,
        "conversion_rate": None,
        "data_caveats": _build_kpi_caveats(
            validated_branch,
            expenses_missing=expenses_df is None,
            returns_missing=returns_df is None,
        ),
    }


def get_sales_trend(
    conn: sqlite3.Connection,
    freq: Literal["day", "week"] = "day",
    start_date: date | datetime | str | None = None,
    end_date: date | datetime | str | None = None,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """Return daily or ISO-weekly invoice-grain sales trend across Dim_Date."""
    if freq not in VALID_TREND_FREQS:
        raise ValueError(f"Invalid freq {freq!r}; expected one of {VALID_TREND_FREQS}")

    start_str, end_str, validated_branch = _validate_filters(conn, start_date, end_date, branch_id)

    join_conditions = ["i.date_key = d.date_key"]
    params: list[Any] = []
    if validated_branch is not None:
        join_conditions.append("i.store_key = ?")
        params.append(validated_branch)

    where_clauses: list[str] = []
    if start_str is not None:
        where_clauses.append("d.date >= ?")
        params.append(start_str)
    if end_str is not None:
        where_clauses.append("d.date <= ?")
        params.append(end_str)
    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    rows = conn.execute(
        f"""
        SELECT
            d.date AS date_str,
            COUNT(i.invoice_key) AS orders,
            COALESCE(SUM(i.total), 0.0) AS revenue
        FROM Dim_Date AS d
        LEFT JOIN Fact_Sales_Invoice AS i
            ON {' AND '.join(join_conditions)}
        {where_sql}
        GROUP BY d.date
        ORDER BY d.date ASC
        """,
        params,
    ).fetchall()

    if freq == "day":
        points = []
        for r in rows:
            day_orders = int(r[1] or 0)
            day_rev = round(float(r[2] or 0.0), 2)
            points.append(
                {
                    "period": str(r[0]),
                    "orders": day_orders,
                    "revenue": day_rev,
                    "aov": round(day_rev / day_orders, 2) if day_orders > 0 else None,
                }
            )
    else:
        buckets: dict[tuple[int, int, str], dict[str, Any]] = {}
        for r in rows:
            wk = _iso_week_key(str(r[0]))
            bucket = buckets.setdefault(wk, {"orders": 0, "revenue": 0.0})
            bucket["orders"] += int(r[1] or 0)
            bucket["revenue"] += float(r[2] or 0.0)
        points = []
        for wk in sorted(buckets.keys()):
            wk_orders = buckets[wk]["orders"]
            wk_rev = round(buckets[wk]["revenue"], 2)
            points.append(
                {
                    "period": wk[2],
                    "orders": wk_orders,
                    "revenue": wk_rev,
                    "aov": round(wk_rev / wk_orders, 2) if wk_orders > 0 else None,
                }
            )

    total_orders = sum(p["orders"] for p in points)
    total_revenue = round(sum(p["revenue"] for p in points), 2)
    return {
        "freq": freq,
        "start_date": start_str,
        "end_date": end_str,
        "branch_id": validated_branch,
        "total_orders": total_orders,
        "total_revenue": total_revenue,
        "points": points,
    }


def get_sales_by_branch(
    conn: sqlite3.Connection,
    start_date: date | datetime | str | None = None,
    end_date: date | datetime | str | None = None,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """Return invoice-grain sales broken down by branch, explicitly surfacing Unassigned."""
    start_str, end_str, validated_branch = _validate_filters(conn, start_date, end_date, branch_id)
    where_sql, params = _build_where("d", "i", start_str, end_str, validated_branch)

    rows = conn.execute(
        f"""
        SELECT
            i.store_key AS branch_id,
            COALESCE(s.store_name, ?) AS branch_name,
            COUNT(i.invoice_key) AS orders,
            COALESCE(SUM(i.total), 0.0) AS revenue
        FROM Fact_Sales_Invoice AS i
        LEFT JOIN Dim_Store AS s ON i.store_key = s.store_key
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        {where_sql}
        GROUP BY i.store_key, COALESCE(s.store_name, ?)
        ORDER BY revenue DESC, i.store_key ASC
        """,
        ["Unassigned", *params, "Unassigned"],
    ).fetchall()

    total_orders = sum(int(r[2] or 0) for r in rows)
    total_revenue = round(sum(float(r[3] or 0.0) for r in rows), 2)
    assigned_revenue = sum(float(r[3] or 0.0) for r in rows if str(r[0]) != UNKNOWN_STORE_KEY)

    branches: list[dict[str, Any]] = []
    unassigned_orders = 0
    unassigned_revenue = 0.0
    for r in rows:
        b_id = str(r[0])
        b_name = str(r[1])
        b_orders = int(r[2] or 0)
        b_rev = round(float(r[3] or 0.0), 2)
        is_unassigned = b_id == UNKNOWN_STORE_KEY
        if is_unassigned:
            unassigned_orders += b_orders
            unassigned_revenue = round(unassigned_revenue + b_rev, 2)
        branches.append(
            {
                "branch_id": b_id,
                "branch_name": b_name,
                "orders": b_orders,
                "revenue": b_rev,
                "aov": round(b_rev / b_orders, 2) if b_orders > 0 else None,
                "revenue_share_pct": round((b_rev / total_revenue) * 100.0, 2) if total_revenue > 0 else 0.0,
                "share_of_assigned_pct": (
                    round((b_rev / assigned_revenue) * 100.0, 2) if assigned_revenue > 0 and not is_unassigned else None
                ),
                "is_unassigned": is_unassigned,
            }
        )

    unassigned_share_pct = (
        round((unassigned_revenue / total_revenue) * 100.0, 2) if total_revenue > 0 else None
    )
    return {
        "start_date": start_str,
        "end_date": end_str,
        "branch_id": validated_branch,
        "total_orders": total_orders,
        "total_revenue": total_revenue,
        "unassigned_orders": unassigned_orders,
        "unassigned_revenue": unassigned_revenue,
        "unassigned_share_pct": unassigned_share_pct,
        "branches": branches,
        "caveat": (
            "Branch coverage is incomplete: invoices with an empty branchId are assigned to "
            "'UNKNOWN' ('Unassigned') rather than omitted (~40% of total revenue unfiltered). revenue_share_pct is "
            "the share of ALL revenue; share_of_assigned_pct is the share of revenue that has a branch."
        ),
    }


def get_top_products(
    conn: sqlite3.Connection,
    limit: int = 10,
    start_date: date | datetime | str | None = None,
    end_date: date | datetime | str | None = None,
    branch_id: str | None = None,
) -> dict[str, Any]:
    """Return top selling manual item names from Fact_Sales (excluding AMOUNT-ONLY)."""
    if limit < 1:
        raise ValueError("limit must be at least 1")

    start_str, end_str, validated_branch = _validate_filters(conn, start_date, end_date, branch_id)
    where_sql, params = _build_where("d", "f", start_str, end_str, validated_branch)
    filter_clause = f"{where_sql} AND" if where_sql else "WHERE"

    coverage_row = conn.execute(
        f"""
        SELECT
            SUM(CASE WHEN p.product_key != ? THEN 1 ELSE 0 END) AS item_lines,
            SUM(CASE WHEN p.product_key != ? AND p.catalog_match = 1 THEN 1 ELSE 0 END) AS matched_lines,
            COALESCE(SUM(CASE WHEN p.product_key = ? THEN f.sales_amount ELSE 0.0 END), 0.0) AS ao_sales
        FROM Fact_Sales AS f
        JOIN Dim_Product AS p ON f.product_key = p.product_key
        JOIN Dim_Date AS d ON f.date_key = d.date_key
        {where_sql}
        """,
        [AMOUNT_ONLY_KEY, AMOUNT_ONLY_KEY, AMOUNT_ONLY_KEY, *params],
    ).fetchone()

    excluded = sorted(non_product_keys(conn))
    excl_sql = f" AND p.product_key NOT IN ({','.join('?' * len(excluded))})" if excluded else ""
    excl_row = conn.execute(
        f"""
        SELECT COUNT(*), COALESCE(SUM(f.sales_amount), 0.0)
        FROM Fact_Sales AS f
        JOIN Dim_Product AS p ON f.product_key = p.product_key
        JOIN Dim_Date AS d ON f.date_key = d.date_key
        {filter_clause} p.product_key IN ({','.join('?' * len(excluded)) or "''"})
        """,
        [*params, *excluded],
    ).fetchone()

    item_lines = int(coverage_row[0] or 0)
    matched_lines = int(coverage_row[1] or 0)
    excluded_amount_only_sales = round(float(coverage_row[2] or 0.0), 2)
    catalog_coverage_pct = round((matched_lines / item_lines) * 100.0, 1) if item_lines > 0 else None

    rows = conn.execute(
        f"""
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
        JOIN Dim_Date AS d ON f.date_key = d.date_key
        {filter_clause} p.product_key != ?{excl_sql}
        GROUP BY p.product_key, p.product_name, p.source, p.catalog_match
        ORDER BY gross_sales DESC, line_count DESC, p.product_key ASC
        LIMIT ?
        """,
        [*params, AMOUNT_ONLY_KEY, *excluded, limit],
    ).fetchall()

    products = [
        {
            "product_key": str(r[0]),
            "product_name": str(r[1]),
            "source": str(r[2]),
            "catalog_match": bool(r[3]),
            "line_count": int(r[4] or 0),
            "total_quantity": round(float(r[5] or 0.0), 2),
            "gross_sales": round(float(r[6] or 0.0), 2),
        }
        for r in rows
    ]

    return {
        "limit": limit,
        "start_date": start_str,
        "end_date": end_str,
        "branch_id": validated_branch,
        "catalog_coverage_pct": catalog_coverage_pct,
        "excluded_amount_only_sales": excluded_amount_only_sales,
        "excluded_non_product_lines": int(excl_row[0] or 0),
        "excluded_non_product_sales": round(float(excl_row[1] or 0.0), 2),
        "products": products,
        "caveat": (
            "All invoice items are manual (MANUAL-*) with empty productId; normalized-name catalog matching "
            "covers only ~12.7% of sales lines unfiltered. Figures represent pre-discount line gross_sales "
            "and exclude amountOnly invoices lacking item breakdown. Lines whose whole name is a lump-sum label "
            "(e.g. 'total', 'discount', 'shipping') are not products and are excluded (excluded_non_product_*); "
            "their amounts are still part of revenue."
        ),
    }
