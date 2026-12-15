"""Phase 8 sales forecasting and demand planning over the SQLite warehouse.

The sales history is 70 calendar days (2026-10-02..2026-12-10) with sales on only 26 of them, and
most volume in the final week. Everything here is deliberately simple (a linear trend on the day
index) and every response carries a `model_quality` block saying the projection is not reliable.

Regression basis: ALL calendar days in the sales range, with explicit 0.0 for days without sales.
A daily forecast predicts calendar days, so the zero days are real observations; dropping them would
inflate the level ~2.7x (10,249.31 vs 3,806.89 per day) and hide that 63% of days had no sales.
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score

from src.analytics.kpis import _get_raw_store

MA_WINDOW_DAYS = 7
EVAL_HOLDOUT_DAYS = 7
DEFAULT_FORECAST_DAYS = 14
DEFAULT_COVER_DAYS = 14
WEEKDAY_ORDER: tuple[str, ...] = (
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
)

FORECAST_BASIS = (
    "all_calendar_days: linear regression of daily revenue on the day index over every day from the first "
    "to the last sales date, with 0.0 for days without sales. Zero days are NOT dropped."
)


def daily_sales_series(conn: sqlite3.Connection) -> pd.DataFrame:
    """T8.1: Continuous daily revenue/orders from Fact_Sales_Invoice, 0.0 on days without sales.

    The range is the first..last sales invoice date (not Dim_Date, which also spans purchase dates).
    """
    raw = pd.read_sql_query(
        """
        SELECT d.date AS date, COUNT(*) AS orders, SUM(i.total) AS revenue
        FROM Fact_Sales_Invoice AS i
        JOIN Dim_Date AS d ON i.date_key = d.date_key
        GROUP BY d.date
        """,
        conn,
    )
    if raw.empty:
        return pd.DataFrame(columns=["date", "weekday", "orders", "revenue", "ma7"])
    raw["date"] = pd.to_datetime(raw["date"])
    idx = pd.date_range(raw["date"].min(), raw["date"].max(), freq="D")
    s = raw.set_index("date").reindex(idx)
    out = pd.DataFrame(
        {
            "date": idx,
            "weekday": idx.day_name(),
            "orders": s["orders"].fillna(0).astype(int).to_numpy(),
            "revenue": s["revenue"].fillna(0.0).astype(float).to_numpy(),
        }
    )
    out["ma7"] = out["revenue"].rolling(MA_WINDOW_DAYS, min_periods=MA_WINDOW_DAYS).mean()
    return out


def _fit_trend(y: np.ndarray) -> tuple[LinearRegression, float, float]:
    """Fit revenue ~ day_index; return the model, slope per day and in-sample R²."""
    x = np.arange(len(y)).reshape(-1, 1)
    model = LinearRegression().fit(x, y)
    r2 = float(r2_score(y, model.predict(x))) if len(y) > 1 else float("nan")
    return model, float(model.coef_[0]), r2


def _predict(model: LinearRegression, start: int, n: int) -> np.ndarray:
    """Predict day indices start..start+n-1, clamped at 0 (negative sales are impossible)."""
    raw = model.predict(np.arange(start, start + n).reshape(-1, 1))
    return np.clip(raw, 0.0, None)


def evaluate_model(y: np.ndarray, holdout: int = EVAL_HOLDOUT_DAYS) -> dict[str, Any]:
    """T8.5: Fit on all but the last `holdout` days, then MAE on those held-out actuals.

    Also reports a naive baseline (predict the training mean every day) so the MAE has a reference.
    """
    if len(y) <= holdout + 1:
        return {"holdout_days": holdout, "train_days": None, "mae": None, "baseline_mae": None,
                "holdout_actual_total": None, "holdout_predicted_total": None}
    train, test = y[:-holdout], y[-holdout:]
    model, _, _ = _fit_trend(train)
    pred = _predict(model, len(train), holdout)
    baseline = np.full(holdout, float(train.mean()))
    return {
        "holdout_days": holdout,
        "train_days": int(len(train)),
        "mae": round(float(mean_absolute_error(test, pred)), 2),
        "baseline_mae": round(float(mean_absolute_error(test, baseline)), 2),
        "holdout_actual_total": round(float(test.sum()), 2),
        "holdout_predicted_total": round(float(pred.sum()), 2),
    }


BACKTEST_MIN_TRAIN_DAYS = 28
WEEKDAY_MIN_ACTIVE_DAYS = 8


def backtest(series: pd.DataFrame, horizon: int = EVAL_HOLDOUT_DAYS,
             min_train: int = BACKTEST_MIN_TRAIN_DAYS) -> dict[str, Any]:
    """Rolling-origin backtest: from every day after `min_train`, forecast the next `horizon` days using only the
    days before it, for the linear trend and four simple baselines. Time order is kept (no random split).

    The trend projection is only worth showing when it beats every baseline on mean absolute error.
    """
    y = series["revenue"].to_numpy(dtype=float)
    wd = series["date"].dt.day_of_week.to_numpy() if len(series) else np.array([], dtype=int)
    origins = list(range(min_train, len(y) - horizon + 1))
    if not origins:
        return {"horizon_days": horizon, "origins": 0, "mae": {}, "best_method": None,
                "trend_rank": None, "trend_beats_baselines": False,
                "note": f"Needs at least {min_train + horizon} days of history."}

    def trend(train: np.ndarray, start: int) -> np.ndarray:
        m, _, _ = _fit_trend(train)
        return _predict(m, start, horizon)

    def same_weekday(train: np.ndarray, start: int) -> np.ndarray:
        out = []
        for k in range(horizon):
            vals = train[wd[: len(train)] == wd[start + k]]
            out.append(float(vals.mean()) if len(vals) else 0.0)
        return np.array(out)

    methods: dict[str, Callable[[np.ndarray, int], np.ndarray]] = {
        "linear_trend": trend,
        "historical_mean": lambda tr, s: np.full(horizon, float(tr.mean())),
        "moving_average_7": lambda tr, s: np.full(horizon, float(tr[-7:].mean())),
        "same_weekday_mean": same_weekday,
        "last_value": lambda tr, s: np.full(horizon, float(tr[-1])),
    }
    errors: dict[str, list[float]] = {k: [] for k in methods}
    for o in origins:
        train, test = y[:o], y[o:o + horizon]
        for name, fn in methods.items():
            errors[name].extend(np.abs(test - fn(train, o)).tolist())
    mae = {k: round(float(np.mean(v)), 2) for k, v in errors.items()}
    ranked = sorted(mae, key=lambda k: mae[k])
    baseline_best = min(v for k, v in mae.items() if k != "linear_trend")
    return {
        "horizon_days": horizon,
        "origins": len(origins),
        "first_origin": series["date"].iloc[origins[0]].date().isoformat(),
        "last_origin": series["date"].iloc[origins[-1]].date().isoformat(),
        "mae": mae,
        "best_method": ranked[0],
        "trend_rank": ranked.index("linear_trend") + 1,
        "methods_compared": len(ranked),
        "trend_beats_baselines": mae["linear_trend"] < baseline_best,
        "note": "Mean absolute error of daily revenue over every forecast origin (expanding window).",
    }


def _model_quality(series: pd.DataFrame, r2: float | None, evaluation: dict[str, Any]) -> dict[str, Any]:
    y = series["revenue"].to_numpy()
    active = int((y > 0).sum())
    n = int(len(y))
    weeks = round(n / 7, 1)
    bt = backtest(series)
    return {
        "reliable": False,
        "projection_usable": bool(bt["trend_beats_baselines"]),
        "backtest": bt,
        "basis": FORECAST_BASIS,
        "history_days": n,
        "active_days": active,
        "zero_days": n - active,
        "zero_day_share_pct": round((n - active) / n * 100.0, 1) if n else None,
        "mean_daily_revenue_all_days": round(float(y.mean()), 2) if n else None,
        "mean_daily_revenue_active_days": round(float(y[y > 0].mean()), 2) if active else None,
        "r2": round(r2, 4) if r2 is not None and not math.isnan(r2) else None,
        "mae_last_7_days": evaluation["mae"],
        "baseline_mae_last_7_days": evaluation["baseline_mae"],
        "evaluation": evaluation,
        "statement": (
            f"Not a dependable projection. {active} active days over {weeks:g} weeks ({n - active} of {n} days "
            "have zero sales), with most volume in a short onboarding burst in the final week, cannot support "
            "a reliable 14-day forecast. The straight-line trend is driven by that late burst; treat the "
            "numbers as an illustration of the method, not a plan."
            + (
                f" In a backtest over {bt['origins']} forecasts the trend ranked {bt['trend_rank']} of "
                f"{bt['methods_compared']} methods (best: {bt['best_method']}), so its projected total should not "
                "be used."
                if bt["origins"] and not bt["trend_beats_baselines"] else ""
            )
        ),
    }


def get_sales_forecast(conn: sqlite3.Connection, days: int = DEFAULT_FORECAST_DAYS) -> dict[str, Any]:
    """T8.1/T8.2/T8.5: Daily history + 7-day MA, linear trend projection and model quality."""
    if days < 1:
        raise ValueError("days must be at least 1")
    series = daily_sales_series(conn)
    if series.empty:
        return {
            "days": days, "history_start": None, "history_end": None, "history": [],
            "trend": None, "forecast": [], "forecast_total": None,
            "model_quality": None, "caveats": ["No sales invoices in the warehouse; nothing to forecast."],
        }

    y = series["revenue"].to_numpy(dtype=float)
    model, slope, r2 = _fit_trend(y)
    raw_pred = model.predict(np.arange(len(y), len(y) + days).reshape(-1, 1))
    pred = np.clip(raw_pred, 0.0, None)
    last = series["date"].iloc[-1]
    future = pd.date_range(last + pd.Timedelta(days=1), periods=days, freq="D")

    history = [
        {
            "date": r["date"].date().isoformat(),
            "weekday": r["weekday"],
            "orders": int(r["orders"]),
            "revenue": round(float(r["revenue"]), 2),
            "ma7": round(float(r["ma7"]), 2) if pd.notna(r["ma7"]) else None,
        }
        for r in series.to_dict(orient="records")
    ]
    forecast = [
        {
            "date": d.date().isoformat(),
            "weekday": d.day_name(),
            "predicted_revenue": round(float(p), 2),
            "clamped_at_zero": bool(rp < 0),
        }
        for d, p, rp in zip(future, pred, raw_pred)
    ]
    return {
        "days": days,
        "history_start": history[0]["date"],
        "history_end": history[-1]["date"],
        "history": history,
        "trend": {
            "slope_per_day": round(slope, 2),
            "intercept": round(float(model.intercept_), 2),
            "r2": round(r2, 4) if not math.isnan(r2) else None,
        },
        "forecast": forecast,
        "forecast_total": round(float(pred.sum()), 2),
        "model_quality": _model_quality(series, r2, evaluate_model(y)),
        "caveats": [
            "ma7 is null for the first 6 days (a full 7-day window is required).",
            "Predictions are clamped at 0.0; clamped_at_zero marks any day where the raw trend was negative.",
            "Revenue is invoice total (after discount, incl. shipping) from the 171 non-cancelled customer sales "
            "invoices only. Importer invoices are excluded (see the open importer question in the executive summary).",
        ],
    }


def get_weekday_pattern(conn: sqlite3.Connection) -> dict[str, Any]:
    """T8.3: Mean and total revenue per weekday over all calendar days in the sales range."""
    series = daily_sales_series(conn)
    rows: list[dict[str, Any]] = []
    total = float(series["revenue"].sum()) if not series.empty else 0.0
    for wd in WEEKDAY_ORDER:
        g = series.loc[series["weekday"] == wd, "revenue"]
        active = g[g > 0]
        rows.append(
            {
                "weekday": wd,
                "days_in_range": int(len(g)),
                "active_days": int(len(active)),
                "total_revenue": round(float(g.sum()), 2),
                "mean_revenue_all_days": round(float(g.mean()), 2) if len(g) else None,
                "mean_revenue_active_days": round(float(active.mean()), 2) if len(active) else None,
                "max_day_revenue": round(float(g.max()), 2) if len(g) else None,
                "revenue_share_pct": round(float(g.sum()) / total * 100.0, 2) if total > 0 else None,
            }
        )
    ranked = sorted((r for r in rows if r["mean_revenue_all_days"] is not None),
                    key=lambda r: -r["mean_revenue_all_days"])
    counts = {r["days_in_range"] for r in rows}
    min_active = min((r["active_days"] for r in rows), default=0)
    return {
        "reliable": min_active >= WEEKDAY_MIN_ACTIVE_DAYS,
        "min_active_days_per_weekday": min_active,
        "history_start": series["date"].iloc[0].date().isoformat() if not series.empty else None,
        "history_end": series["date"].iloc[-1].date().isoformat() if not series.empty else None,
        "basis": "mean_revenue_all_days averages every calendar day of that weekday, including 0.0 days.",
        "equal_weekday_counts": len(counts) == 1,
        "highest_weekday": ranked[0]["weekday"] if ranked else None,
        "lowest_weekday": ranked[-1]["weekday"] if ranked else None,
        "weekdays": rows,
        "caveats": [
            "Each weekday occurs the same number of times in the range, so means are comparable.",
            "With ~10 observations per weekday and most days at zero, a single large day moves a weekday's mean "
            "by thousands (see max_day_revenue). This is not a stable seasonal pattern.",
            f"reliable is true only when every weekday has at least {WEEKDAY_MIN_ACTIVE_DAYS} days with sales "
            f"(here the fewest is {min_active}).",
        ],
    }


def _matched_product_sales(conn: sqlite3.Connection) -> pd.DataFrame:
    """Units sold per catalog product, via normalized manual item name == catalog product name."""
    return pd.read_sql_query(
        """
        SELECT
            c.product_key AS product_id,
            c.product_name AS product_name,
            c.sku AS sku,
            COUNT(f.sales_key) AS sales_lines,
            COALESCE(SUM(f.quantity), 0.0) AS units_sold,
            MIN(d.date) AS first_sale,
            MAX(d.date) AS last_sale
        FROM Fact_Sales AS f
        JOIN Dim_Product AS m ON f.product_key = m.product_key AND m.source = 'manual' AND m.catalog_match = 1
        JOIN Dim_Product AS c ON c.source = 'catalog' AND c.product_name = m.product_name
        JOIN Dim_Date AS d ON f.date_key = d.date_key
        GROUP BY c.product_key, c.product_name, c.sku
        """,
        conn,
    )


def _inventory_balances(backup_path: str | Path | None) -> pd.DataFrame | None:
    ib = _get_raw_store("inventoryBalances", None, backup_path)
    if ib is None:
        return None
    if ib.empty:
        return pd.DataFrame(columns=["product_id", "on_hand_qty"])
    qty = pd.to_numeric(ib["qty"], errors="coerce").fillna(0.0)
    return (
        pd.DataFrame({"product_id": ib["productId"].astype(str), "on_hand_qty": qty})
        .groupby("product_id", as_index=False)["on_hand_qty"].sum()
    )


def _movement_types(backup_path: str | Path | None) -> dict[str, int] | None:
    mv = _get_raw_store("inventoryMovements", None, backup_path)
    if mv is None or mv.empty or "type" not in mv.columns:
        return None
    return {str(k): int(v) for k, v in mv["type"].fillna("").astype(str).value_counts().items()}


def _low_stock_summary(backup_path: str | Path | None) -> dict[str, Any] | None:
    products = _get_raw_store("products", None, backup_path)
    if products is None or "lowStock" not in products.columns:
        return None
    low = pd.to_numeric(products["lowStock"], errors="coerce").fillna(0.0)
    return {"products": int(len(products)), "zero_or_missing": int((low <= 0).sum())}


def get_restock_plan(
    conn: sqlite3.Connection,
    cover_days: int = DEFAULT_COVER_DAYS,
    backup_path: str | Path | None = None,
) -> dict[str, Any]:
    """T8.4: Reorder need per product = average daily units sold x cover_days vs current on-hand qty.

    Only catalog products whose name matches a sales line can have a demand estimate (11 of 181).
    Average daily units = units sold / calendar days in the sales range (same all-days basis as the forecast).
    """
    if cover_days < 1:
        raise ValueError("cover_days must be at least 1")
    series = daily_sales_series(conn)
    history_days = int(len(series))
    catalog_total = int(conn.execute("SELECT COUNT(*) FROM Dim_Product WHERE source = 'catalog'").fetchone()[0])
    sales = _matched_product_sales(conn)
    balances = _inventory_balances(backup_path)
    low_stock = _low_stock_summary(backup_path)

    on_hand: dict[str, float] = (
        dict(zip(balances["product_id"], balances["on_hand_qty"])) if balances is not None else {}
    )
    rows: list[dict[str, Any]] = []
    for r in sales.to_dict(orient="records"):
        units = float(r["units_sold"])
        avg = units / history_days if history_days else 0.0
        required = avg * cover_days
        # Balances loaded but no row for this product: no stock was ever recorded, so treat it as 0.
        qty = on_hand.get(str(r["product_id"]), 0.0) if balances is not None else None
        rows.append(
            {
                "product_id": str(r["product_id"]),
                "product_name": str(r["product_name"]),
                "sku": r["sku"],
                "sales_lines": int(r["sales_lines"]),
                "units_sold": round(units, 2),
                "first_sale": str(r["first_sale"]),
                "last_sale": str(r["last_sale"]),
                "avg_daily_units": round(avg, 4),
                "required_units": round(required, 2),
                "on_hand_qty": round(float(qty), 2) if qty is not None else None,
                "days_of_cover": round(float(qty) / avg, 1) if qty is not None and avg > 0 else None,
                "shortfall_units": round(max(required - float(qty), 0.0), 2) if qty is not None else None,
                "reorder_needed": bool(qty < required) if qty is not None else None,
            }
        )
    rows.sort(key=lambda r: (not r["reorder_needed"], r["days_of_cover"] if r["days_of_cover"] is not None
                             else float("inf"), r["product_id"]))

    zero_stock = (
        sorted(balances.loc[balances["on_hand_qty"] <= 0, "product_id"].tolist()) if balances is not None else None
    )
    caveats = [
        f"Coverage: only {len(rows)} of {catalog_total} catalog products have any matched sales, so restock advice "
        "covers at most these products. Every invoice line is a manual entry with no productId; demand is "
        "attributed by normalized item name only (~12.7% of sales lines).",
        f"avg_daily_units = units sold / {history_days} calendar days in the sales range. Most sales happened in "
        "the final week, so this understates recent velocity and overstates days_of_cover.",
        "Products without a matched sale have NO demand estimate (not zero demand) and are not listed.",
    ]
    if low_stock is not None:
        caveats.append(
            f"The built-in lowStock threshold is 0 on {low_stock['zero_or_missing']} of {low_stock['products']} "
            "products, i.e. never configured. It is not used as a threshold; cover_days is used instead."
        )
    movement_types = _movement_types(backup_path)
    if movement_types is not None:
        listed = ", ".join(f"{k} {v}" for k, v in sorted(movement_types.items()))
        caveats.append(
            f"on_hand_qty is likely overstated: inventoryMovements ({listed}) holds no sale movements, so no sales "
            "invoice has ever reduced stock. Balances reflect purchases and adjustments only."
        )
    if balances is None:
        caveats.append("Raw backup unavailable: on_hand_qty, shortfall_units and reorder_needed are null.")

    return {
        "cover_days": cover_days,
        "history_days": history_days,
        "catalog_products": catalog_total,
        "products_with_balance": int(len(balances)) if balances is not None else None,
        "products_with_demand_estimate": len(rows),
        "coverage_pct": round(len(rows) / catalog_total * 100.0, 1) if catalog_total else None,
        "total_on_hand_qty": round(float(balances["on_hand_qty"].sum()), 2) if balances is not None else None,
        "zero_stock_product_ids": zero_stock,
        "low_stock_threshold_configured": (
            low_stock["zero_or_missing"] < low_stock["products"] if low_stock is not None else None
        ),
        "products_needing_reorder": sum(1 for r in rows if r["reorder_needed"]),
        "products": rows,
        "caveats": caveats,
    }
