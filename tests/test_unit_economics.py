"""
Zippto Night Owl - Stage 4 checks: the unit-economics tables reconcile with the model.

Run from the project root, after src/unit_economics.py:
    python -m pytest tests -v
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data" / "model"
OUT = ROOT / "reports" / "stage4"


@pytest.fixture(scope="session")
def fo():
    df = pd.read_csv(MODEL / "fact_orders.csv")
    return df[df["is_since_launch"]]


def read(name):
    return pd.read_csv(OUT / f"{name}.csv")


def test_slot_totals_reconcile_to_model(fo):
    s = read("slot_economics")
    assert s["orders"].sum() == len(fo)
    assert s["contribution_margin"].sum() == pytest.approx(fo["contribution_margin"].sum())
    assert s["gmv"].sum() == pytest.approx(fo["gmv"].sum())


def test_slot_rows_add_up(fo):
    s = read("slot_economics")
    cm = s["net_revenue"] - s["rider_cost"] - s["packaging_cost"] - s["store_night_cost"] - s["refund_margin_loss"]
    assert np.allclose(cm, s["contribution_margin"])
    assert np.allclose(s["contribution_margin"] / s["orders"], s["cm_per_order"])


def test_waterfall_steps_add_up():
    w = read("per_order_waterfall")
    net = w["gmv"] + w["discount"] + w["cost_of_goods"] + w["delivery_fee"]
    assert np.allclose(net, w["net_revenue"])
    cm = w["net_revenue"] + w["rider_cost"] + w["packaging_cost"] + w["store_night_cost"] + w["refund_margin_loss"]
    assert np.allclose(cm, w["contribution_margin"])


def test_city_and_hour_tables_cover_all_orders(fo):
    assert read("city_slot")["orders"].sum() == len(fo)
    assert read("hour_economics")["orders"].sum() == len(fo)
    grid = read("city_hour_night")
    assert len(grid) == 16  # 4 cities x 4 night hours
    assert grid["orders"].sum() == fo["is_night"].sum()
    assert grid["contribution_margin"].sum() == pytest.approx(fo.loc[fo["is_night"], "contribution_margin"].sum())


def test_weekly_covers_all_16_weeks():
    w = read("weekly_all_weeks")
    assert sorted(w.loc[w["slot"] == "day", "week"]) == list(range(1, 17))
    assert sorted(w.loc[w["slot"] == "night", "week"]) == list(range(9, 17))  # night starts week 9


def test_store_night_pnl_uses_full_calendar_and_reconciles(fo):
    p = read("store_night_pnl")
    assert len(p) == 896
    assert not p.duplicated(["store_id", "night_date"]).any()
    # Sum over store-nights = night CM of all orders (store cost is inside both).
    assert p["contribution_margin"].sum() == pytest.approx(fo.loc[fo["is_night"], "contribution_margin"].sum())


def test_break_even_formula():
    b = read("break_even")
    assert np.allclose(b["break_even_orders_per_store_night"], 2300 / b["margin_per_order_before_store_cost"])
    assert len(b) == 4


def test_charts_exist():
    names = ["01_city_hour_heatmap", "02_waterfall_per_order", "03_weekly_cm_per_order",
             "04_city_night_cm", "05_store_night_distribution", "06_hourly_cm_per_order"]
    for n in names:
        f = OUT / "charts" / f"{n}.png"
        assert f.exists() and f.stat().st_size > 10_000, n
