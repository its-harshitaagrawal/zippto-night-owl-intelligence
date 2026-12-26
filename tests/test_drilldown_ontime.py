"""
Zippto Night Owl - checks on the on-time note and benchmark (Step 2D) and the
city -> store -> store-night drill-down (Step 2B).

Run from the project root:
    python -m pytest tests/test_drilldown_ontime.py -v
These need only data/public/ and reports/, so they also run on a public clone.
"""
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path[:0] = [str(DASH)]
logging.getLogger("streamlit").setLevel(logging.ERROR)
import data as D  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

BENCH = pd.read_csv(ROOT / "reports" / "ontime" / "on_time_benchmark.csv")


def _page(fn, state=None):
    src = f"import sys; sys.path[:0] = [{str(DASH)!r}]\nimport theme, views_a_d as v\ntheme.inject_css()\nv.{fn}()\n"
    at = AppTest.from_string(src, default_timeout=120)
    for k, val in (state or {}).items():
        at.session_state[k] = val
    return at.run()


def _html(at):
    return " ".join(h.proto.body for h in at.get("html"))


# ------------------------------------------------------------------ 2D on-time
def test_benchmark_on_time_counts_equal_the_public_data():
    d = D.daily()          # since launch
    pub = d.groupby(["city", "slot", "experiment_group"])[["orders", "on_time_orders"]].sum()
    b = BENCH.set_index(["city", "slot", "experiment_group"]).sort_index()
    assert np.array_equal(b.orders.values, pub.loc[b.index, "orders"].values)
    assert np.array_equal(b.on_time_orders.values, pub.loc[b.index, "on_time_orders"].values)


def test_day_within_10_equals_day_on_time_and_promises_are_15_and_10():
    day, night = BENCH[BENCH.slot == "day"], BENCH[BENCH.slot == "night"]
    assert (day.within_10_orders == day.on_time_orders).all()        # day promise is 10 minutes
    assert (night.within_10_orders <= night.on_time_orders).all()
    assert set(day.promise_min) == {10} and set(night.promise_min) == {15}
    assert BENCH.orders.min() >= 10


def test_night_vs_day_shows_the_promise_note_and_a_separate_benchmark():
    at = _page("night_vs_day")
    assert not at.exception
    h = _html(at)
    assert "Night orders have a 15-minute delivery promise; day orders have a 10-minute delivery promise." in h
    assert "Common 10-minute benchmark" in " ".join(m.value for m in at.markdown)
    assert "not the approved on-time rate" in h
    b = D.on_time_benchmark()
    assert f"{b.loc['night', 'within_10_rate'] * 100:.1f}%" in h
    mum = _html(_page("night_vs_day", {"f_cities": ["Mumbai"]}))
    bm = D.on_time_benchmark(cities=["Mumbai"])
    assert f"{bm.loc['night', 'within_10_rate'] * 100:.1f}%" in mum


# ------------------------------------------------------------------ 2B drill-down
def test_store_night_parts_add_up_to_cm():
    sn = D.store_nights()
    parts = sn.net_revenue - sn.rider_cost - sn.packaging_cost - sn.refund_margin_loss - sn.store_night_cost
    assert np.allclose(parts, sn.contribution_margin, atol=1e-6)


def test_drill_down_renders_and_follows_the_choices():
    at = _page("store_nights")
    assert not at.exception
    assert "Drill down: city → store → night" in " ".join(m.value for m in at.markdown)
    at.selectbox(key="dd_city").select("Hyderabad").run()
    stores = at.selectbox(key="dd_store").options
    assert stores and all("SHYD" in s for s in stores)
    at.selectbox(key="dd_store").select_index(1).run()
    at.selectbox(key="dd_night").select_index(0).run()
    assert not at.exception
    h = _html(at)
    assert "Hyderabad stores" in h


def test_drill_down_respects_the_city_filter():
    at = _page("store_nights", {"f_cities": ["Mumbai"]})
    assert not at.exception and at.selectbox(key="dd_city").options == ["Mumbai"]
