"""Tests for Phase 8 forecasting (hand-built fixture + measured facts on the real warehouse)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from src.analytics.forecast import (
    daily_sales_series,
    evaluate_model,
    get_restock_plan,
    get_sales_forecast,
    get_weekday_pattern,
)
from src.api.db import DEFAULT_DB_PATH, open_readonly_connection


def _fixture_conn(sales: dict[str, float]) -> sqlite3.Connection:
    """In-memory warehouse with one invoice per given day; Dim_Date spans a wider range on purpose."""
    days = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(60)]
    conn = sqlite3.connect(":memory:")
    pd.DataFrame({"date_key": [int(d.replace("-", "")) for d in days], "date": days}).to_sql(
        "Dim_Date", conn, index=False
    )
    pd.DataFrame(
        [
            {"invoice_key": f"INV-{i}", "date_key": int(d.replace("-", "")), "customer_key": "C", "total": t}
            for i, (d, t) in enumerate(sales.items())
        ]
    ).to_sql("Fact_Sales_Invoice", conn, index=False)
    return conn


@pytest.fixture()
def declining_conn() -> Iterator[sqlite3.Connection]:
    """10 days 2026-01-05..2026-01-14 falling 1000 -> 100, with 2026-01-08 missing (a zero day)."""
    sales = {(date(2026, 1, 5) + timedelta(days=i)).isoformat(): 1000.0 - 100.0 * i for i in range(10)}
    del sales["2026-01-08"]
    conn = _fixture_conn(sales)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def warehouse() -> Iterator[sqlite3.Connection]:
    conn = open_readonly_connection(DEFAULT_DB_PATH)
    yield conn
    conn.close()


# ---------------------------------------------------------------- fixture: mechanics


def test_series_fills_missing_days_with_zero_and_uses_sales_range(declining_conn: sqlite3.Connection) -> None:
    s = daily_sales_series(declining_conn)
    assert len(s) == 10  # the sales range, not the 60-day Dim_Date
    assert s["date"].iloc[0] == pd.Timestamp("2026-01-05")
    assert s.loc[s["date"] == pd.Timestamp("2026-01-08"), "revenue"].item() == 0.0
    assert s["ma7"].isna().sum() == 6


@pytest.mark.parametrize("days", [1, 7, 14, 30])
def test_forecast_returns_requested_days_and_no_negative_values(
    declining_conn: sqlite3.Connection, days: int
) -> None:
    r = get_sales_forecast(declining_conn, days=days)
    assert len(r["forecast"]) == days
    assert all(p["predicted_revenue"] >= 0.0 for p in r["forecast"])
    assert r["forecast"][0]["date"] == "2026-01-15"


def test_declining_trend_is_clamped_at_zero(declining_conn: sqlite3.Connection) -> None:
    r = get_sales_forecast(declining_conn, days=14)
    assert r["trend"]["slope_per_day"] < 0
    assert any(p["clamped_at_zero"] for p in r["forecast"])
    assert r["forecast"][-1]["predicted_revenue"] == 0.0


def test_forecast_rejects_non_positive_days(declining_conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError):
        get_sales_forecast(declining_conn, days=0)


def test_evaluate_model_fits_only_on_data_before_the_holdout() -> None:
    # A perfect line for 63 days then a jump: a fit on the first 63 days must predict the line exactly,
    # so the MAE equals the size of the jump. Fitting on all 70 days would give a different MAE.
    y = np.concatenate([np.arange(63, dtype=float) * 10.0, np.arange(63, 70, dtype=float) * 10.0 + 500.0])
    ev = evaluate_model(y, holdout=7)
    assert ev["train_days"] == 63
    assert ev["mae"] == pytest.approx(500.0, abs=0.01)


# ---------------------------------------------------------------- real warehouse: measured facts


def test_real_series_covers_all_70_days_with_26_active(warehouse: sqlite3.Connection) -> None:
    r = get_sales_forecast(warehouse, days=14)
    assert len(r["history"]) == 70
    assert (r["history_start"], r["history_end"]) == ("2026-10-02", "2026-12-10")
    assert sum(1 for p in r["history"] if p["revenue"] == 0.0) == 44
    assert sum(p["revenue"] for p in r["history"]) == pytest.approx(266482.00, abs=0.01)
    q = r["model_quality"]
    assert q["reliable"] is False
    assert q["active_days"] == 26
    assert q["mean_daily_revenue_all_days"] == pytest.approx(3806.89, abs=0.01)
    assert q["mean_daily_revenue_active_days"] == pytest.approx(10249.31, abs=0.01)
    assert "cannot support" in q["statement"]


def test_real_forecast_has_14_non_negative_days_and_holdout_mae(warehouse: sqlite3.Connection) -> None:
    r = get_sales_forecast(warehouse, days=14)
    assert len(r["forecast"]) == 14
    assert all(p["predicted_revenue"] >= 0.0 for p in r["forecast"])
    ev = r["model_quality"]["evaluation"]
    assert ev["holdout_days"] == 7 and ev["train_days"] == 63
    assert ev["mae"] is not None and ev["mae"] > 0
    assert r["model_quality"]["mae_last_7_days"] == ev["mae"]
    assert 0.0 <= r["trend"]["r2"] <= 1.0


def test_real_weekday_means_match_measured_figures(warehouse: sqlite3.Connection) -> None:
    r = get_weekday_pattern(warehouse)
    means = {w["weekday"]: w["mean_revenue_all_days"] for w in r["weekdays"]}
    expected = {
        "Monday": 5180.50, "Thursday": 4574.50, "Sunday": 4044.00, "Wednesday": 4069.70,
        "Tuesday": 3463.00, "Friday": 3114.00, "Saturday": 2202.50,
    }
    for wd, val in expected.items():
        assert means[wd] == pytest.approx(val, abs=0.01)
    assert all(w["days_in_range"] == 10 for w in r["weekdays"])
    assert r["equal_weekday_counts"] is True
    assert (r["highest_weekday"], r["lowest_weekday"]) == ("Monday", "Saturday")


def test_real_restock_covers_only_11_products_and_flags_unset_low_stock(warehouse: sqlite3.Connection) -> None:
    r = get_restock_plan(warehouse, cover_days=14)
    assert r["catalog_products"] == 181
    assert r["products_with_balance"] == 181
    assert r["products_with_demand_estimate"] == 11
    assert r["total_on_hand_qty"] == pytest.approx(9094.7, abs=0.01)
    assert len(r["zero_stock_product_ids"]) == 4
    assert r["low_stock_threshold_configured"] is False
    assert any("11 of 181" in c for c in r["caveats"])
    assert any("lowStock" in c for c in r["caveats"])
    assert sum(p["sales_lines"] for p in r["products"]) == 72


def test_restock_need_scales_with_cover_days(warehouse: sqlite3.Connection) -> None:
    short = {p["product_id"]: p for p in get_restock_plan(warehouse, cover_days=14)["products"]}
    long = {p["product_id"]: p for p in get_restock_plan(warehouse, cover_days=365)["products"]}
    for pid, p in short.items():
        assert long[pid]["required_units"] == pytest.approx(p["required_units"] * 365 / 14, abs=0.05)
    assert get_restock_plan(warehouse, cover_days=365)["products_needing_reorder"] >= 1
    with pytest.raises(ValueError):
        get_restock_plan(warehouse, cover_days=0)


def test_single_day_forecast_has_null_r2_not_nan() -> None:
    conn = _fixture_conn({"2026-01-05": 500.0})
    try:
        r = get_sales_forecast(conn, days=3)
    finally:
        conn.close()
    assert r["trend"]["r2"] is None
    assert len(r["forecast"]) == 3


# ---------------------------------------------------------------- audit fixes: backtest and weekday reliability


def test_backtest_ranks_trend_against_simple_baselines() -> None:
    from src.analytics.forecast import backtest

    days = pd.date_range("2026-01-01", periods=60, freq="D")
    rising = pd.DataFrame({"date": days, "revenue": np.arange(60, dtype=float) * 10.0})
    bt = backtest(rising, horizon=7, min_train=28)
    # A clean straight line: the trend must win, and the projection is usable.
    assert bt["best_method"] == "linear_trend" and bt["trend_beats_baselines"] is True
    assert bt["origins"] == 60 - 28 - 7 + 1


def test_real_forecast_is_not_usable_and_weekdays_not_reliable(warehouse: sqlite3.Connection) -> None:
    from src.analytics.forecast import get_sales_forecast, get_weekday_pattern

    mq = get_sales_forecast(warehouse, days=7)["model_quality"]
    # Measured: the trend line had the worst rolling error of the 5 methods, so no projection is offered.
    assert mq["projection_usable"] is False
    assert mq["backtest"]["trend_rank"] == mq["backtest"]["methods_compared"] == 5
    assert mq["backtest"]["origins"] == 36
    wd = get_weekday_pattern(warehouse)
    assert wd["reliable"] is False and wd["min_active_days_per_weekday"] == 2
