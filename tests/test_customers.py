"""
Zippto Night Owl - Stage 7 checks on the customer analysis.

Run from the project root, after src/customer_analysis.py:
    python -m pytest tests -v
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "stage7"
MODEL = ROOT / "data" / "model"


@pytest.fixture(scope="session")
def cust():
    return pd.read_csv(OUT / "customer_table.csv")


@pytest.fixture(scope="session")
def orders():
    return pd.read_csv(MODEL / "fact_orders.csv")


def test_every_customer_is_in_the_table_once(cust):
    assert len(cust) == 42_000 and cust["customer_id"].is_unique


def test_night_counts_match_the_official_answers(cust):
    q3 = pd.read_csv(ROOT / "reports" / "stage5" / "q03.csv")
    q8 = pd.read_csv(ROOT / "reports" / "stage5" / "q08.csv")
    assert cust["night_orders"].sum() == q3["night_orders"].iloc[0]
    assert (cust["night_orders"] > 0).sum() == q8["night_customers"].iloc[0]
    # Q8 "repeat customers" = occasional + regular segments
    assert cust["segment"].isin(["2 occasional", "3 regular"]).sum() == q8["repeat_customers"].iloc[0]


def test_segment_rule_is_applied_exactly(cust):
    n = cust["night_orders"]
    expected = np.select([n == 0, n == 1, n <= 3], ["0 never-night", "1 one-time", "2 occasional"], "3 regular")
    assert (cust["segment"] == expected).all()


def test_margins_reconcile_to_the_order_table(cust, orders):
    post = orders[orders["is_since_launch"]]
    night, day = post[post["is_night"]], post[~post["is_night"]]
    assert cust["night_cm"].sum() == pytest.approx(night["contribution_margin"].sum(), abs=0.01)
    assert cust["post_day_cm"].sum() == pytest.approx(day["contribution_margin"].sum(), abs=0.01)
    pre_day = orders[~orders["is_since_launch"] & ~orders["is_night"]]
    assert cust["pre_day_cm"].sum() == pytest.approx(pre_day["contribution_margin"].sum(), abs=0.01)


def test_segments_partition_customers_and_orders(cust):
    seg = pd.read_csv(OUT / "segments.csv")
    assert seg["customers"].sum() == 42_000
    assert seg["night_orders"].sum() == cust["night_orders"].sum()
    assert seg["share_of_night_orders"].sum() == pytest.approx(1)
    assert seg["share_of_night_customers"].sum() == pytest.approx(1)  # never-night row is blank


def test_cohorts_are_complete_and_never_look_past_week_16():
    coh = pd.read_csv(OUT / "cohort_retention.csv")
    assert (coh.loc[coh["weeks_since_first"] == 0, "active_share"] == 1).all()
    assert (coh["cohort_week"] + coh["weeks_since_first"] <= 16).all()
    assert coh.groupby("cohort_week")["cohort_size"].first().sum() == 8_968


def test_repeat_windows_only_use_fully_observed_customers():
    rep = pd.read_csv(OUT / "repeat_windows.csv")
    assert (rep["repeated"] <= rep["eligible"]).all()
    assert rep.loc[rep["window_days"] == 28, "eligible"].iloc[0] < rep.loc[rep["window_days"] == 14, "eligible"].iloc[0]
    assert rep["repeat_rate"].between(0, 1).all()


def test_weekly_day_orders_cover_every_day_order(orders):
    wk = pd.read_csv(OUT / "weekly_day_orders.csv")
    assert wk["day_orders"].sum() == (~orders["is_night"]).sum()
    assert sorted(wk["week"].unique()) == list(range(1, 17))


def test_difference_in_differences_is_computed_correctly(cust):
    s = pd.read_csv(OUT / "spillover_tests.csv").set_index("test")
    row = s.loc["Change in day orders per week, post minus pre (DiD)"]
    chg = (cust["post_day_orders"] - cust["pre_day_orders"]) / 8
    night = cust["night_orders"] > 0
    assert row["difference"] == pytest.approx(chg[night].mean() - chg[~night].mean())
    assert (s["ci_low"] <= s["difference"]).all() and (s["difference"] <= s["ci_high"]).all()


def test_segment_mix_shares_add_up_within_each_group():
    mix = pd.read_csv(OUT / "segment_mix_by_group.csv")
    assert mix["free_delivery"].sum() == pytest.approx(1)
    assert mix["control"].sum() == pytest.approx(1)
