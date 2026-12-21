"""
Zippto Night Owl - Stage 9 checks on the dashboard.

Run from the project root:
    python -m pytest tests -v

1. The dashboard's data layer must reproduce numbers already verified in Stages 4-8.
2. Every page must render without an error (Streamlit's built-in AppTest runs the app
   without a browser).
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dashboard"))
import data as d  # noqa: E402

APP = ROOT / "dashboard" / "app.py"


@pytest.fixture(scope="module")
def con():
    c = d.connect()
    yield c
    c.close()


def test_headline_numbers_equal_the_verified_ones(con):
    k = d.kpis(con, d.params(d.CITIES, 9, 16))
    assert k["night_orders"] == 29_343                                   # Stage 5 Q3
    assert round(k["night_cm_per_order"], 2) == -24.36                   # Stage 4 (refund-adjusted)
    assert round(k["night_cm_per_order_literal"], 2) == -21.52           # Stage 5 Q6 (literal formula)
    assert round(k["day_cm_per_order"], 2) == 94.88                      # Stage 4
    assert round(k["night_cm_total"]) == -714_893                        # Stage 4
    assert (k["store_nights"], k["store_nights_losing"]) == (896, 795)  # Stage 4
    assert round(k["night_share_of_orders"] * 100, 2) == 16.89           # Stage 5 Q3


def test_city_filter_reproduces_question_7(con):
    k = d.kpis(con, d.params(["Hyderabad"], 9, 16))
    q7 = pd.read_csv(ROOT / "reports" / "stage4" / "city_slot.csv")
    hyd = q7[(q7["city"] == "Hyderabad") & (q7["slot"] == "night")]["cm_per_order"].iloc[0]
    assert k["night_cm_per_order"] == pytest.approx(hyd)


def test_city_filters_add_up_to_the_total(con):
    total = d.kpis(con, d.params(d.CITIES, 9, 16))["night_cm_total"]
    parts = sum(d.kpis(con, d.params([c], 9, 16))["night_cm_total"] for c in d.CITIES)
    assert parts == pytest.approx(total)


def test_break_even_matches_stage_4(con):
    live = d.break_even(con, d.params(d.CITIES, 9, 16)).set_index("city").sort_index()
    s4 = pd.read_csv(ROOT / "reports" / "stage4" / "break_even.csv").set_index("city").sort_index()
    assert live["break_even_orders_per_store_night"].values == pytest.approx(
        s4["break_even_orders_per_store_night"].values)


def test_experiment_headline_matches_question_12():
    e = d.experiment_headline()
    assert round(e["lift"] * 100, 2) == 14.85
    assert round(e["net_night_margin_change"]) == -268_664


def test_pre_launch_weeks_have_no_night_orders(con):
    assert d.kpis(con, d.params(d.CITIES, 1, 8))["night_orders"] == 0


def test_indian_number_format():
    assert d.inr(-714893.05) == "−₹7,14,893"
    assert d.indian(32123772) == "3,21,23,772"


def test_every_page_renders_without_errors():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    assert not at.exception
    for page in at.sidebar.radio(key="page").options:
        at.sidebar.radio(key="page").set_value(page).run()
        assert not at.exception, f"{page}: {at.exception[0].message}"
