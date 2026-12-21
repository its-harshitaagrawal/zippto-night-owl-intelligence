"""
Zippto Night Owl - Stage 8 checks on the night demand forecast.

Run from the project root, after src/forecast_demand.py:
    python -m pytest tests -v
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "stage8"
sys.path.insert(0, str(ROOT / "src"))
import forecast_demand as fd  # noqa: E402


@pytest.fixture(scope="session")
def daily():
    return pd.read_csv(OUT / "daily_city_history.csv", parse_dates=["night_date"])


@pytest.fixture(scope="session")
def weekly():
    return pd.read_csv(OUT / "forecast_weekly.csv", parse_dates=["week_start"])


@pytest.fixture(scope="session")
def chosen():
    s = pd.read_csv(OUT / "backtest_summary.csv")
    return s.loc[s["chosen"], "method"].iloc[0]


def test_history_is_complete_and_matches_the_official_night_total(daily):
    assert len(daily) == 4 * 56
    q3 = pd.read_csv(ROOT / "reports" / "stage5" / "q03.csv")
    assert daily["night_orders"].sum() == q3["night_orders"].iloc[0]
    assert daily.groupby("city")["night_date"].agg(["min", "max"]).eq(
        [pd.Timestamp("2026-09-28"), pd.Timestamp("2026-11-22")]).all().all()


def test_chosen_method_has_the_lowest_backtest_error():
    s = pd.read_csv(OUT / "backtest_summary.csv")
    assert s.loc[s["chosen"], "mean_wape"].iloc[0] == s["mean_wape"].min()
    assert s["chosen"].sum() == 1


def test_backtest_never_sees_the_weeks_it_predicts(daily):
    """Recompute one backtest cell by hand from the first 28 nights only."""
    bt = pd.read_csv(OUT / "backtest_detail.csv")
    g = daily[daily["city"] == "Mumbai"].sort_values("night_date")
    y = g["night_orders"].to_numpy(dtype=float)
    fc = np.repeat(y[21:28].mean(), 28)                      # last 7 of the 28 training nights
    wape = np.abs(fc - y[28:56]).sum() / y[28:56].sum()
    row = bt[(bt["city"] == "Mumbai") & (bt["fold"].str.startswith("A")) & (bt["method"] == "Average of last 7 nights")]
    assert row["wape"].iloc[0] == pytest.approx(wape)


def test_exponential_smoothing_behaves_sensibly():
    alpha, level = fd.ses_fit(np.full(20, 50.0))
    assert level == pytest.approx(50.0)                     # flat history -> flat forecast
    alpha, level = fd.ses_fit(np.r_[np.full(10, 20.0), np.full(10, 60.0)])
    assert alpha >= 0.9 and level == pytest.approx(60.0, abs=1)  # a lasting jump -> follow it quickly


def test_forecast_covers_four_cities_and_weeks_17_to_20(weekly):
    assert len(weekly) == 16
    assert sorted(weekly["week"].unique()) == [17, 18, 19, 20]
    assert (weekly["week_start"].dt.day_name() == "Monday").all()
    assert weekly["week_start"].min() == pd.Timestamp("2026-11-23")


def test_ranges_contain_the_forecast(weekly):
    assert (weekly["low_95"] < weekly["forecast_orders"]).all()
    assert (weekly["forecast_orders"] < weekly["high_95"]).all()
    assert (weekly["low_95"] > 0).all()


def test_chosen_method_forecast_can_be_recomputed(daily, weekly, chosen):
    for city, g in daily.groupby("city"):
        y = g.sort_values("night_date")["night_orders"].to_numpy(dtype=float)
        fc, _ = fd.METHODS[chosen](y, 28, g["day_of_week"].to_numpy(),
                                   pd.date_range("2026-11-23", periods=28).day_name().to_numpy())
        got = weekly[weekly["city"] == city].sort_values("week")["forecast_orders"].to_numpy()
        assert got == pytest.approx(fc.reshape(-1, 7).sum(axis=1))


def test_totals_and_per_store_night_figures_add_up(weekly):
    tot = pd.read_csv(OUT / "forecast_4wk_totals.csv").set_index("city")
    w = weekly.groupby("city")["forecast_orders"].sum()
    assert np.allclose(tot.loc[w.index, "forecast_orders_4wk"], w)
    assert np.allclose(weekly["orders_per_store_night"], weekly["forecast_orders"] / 28)
    cm = tot["forecast_orders_4wk"] * tot["margin_per_order_before_store_cost"] - 2300 * 28 * 4
    assert np.allclose(tot["expected_night_cm_4wk"], cm)


def test_stopping_free_delivery_never_increases_the_forecast(weekly):
    assert (weekly["forecast_orders_if_free_delivery_stopped"] <= weekly["forecast_orders"]).all()
