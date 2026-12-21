"""
Zippto Night Owl - Stage 6 checks on the experiment analysis.

Run from the project root, after src/experiment_analysis.py:
    python -m pytest tests -v
"""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "stage6"


@pytest.fixture(scope="session")
def users():
    return pd.read_csv(OUT / "experiment_users.csv")


def effect(metric):
    e = pd.read_csv(OUT / "effects.csv").set_index("metric")
    return e.loc[metric]


def test_every_assigned_user_is_analysed(users):
    assert len(users) == 42_000 and users["customer_id"].is_unique
    n = users["experiment_group"].value_counts()
    assert n["free_delivery"] == 21_098 and n["control"] == 20_902


def test_user_table_reconciles_to_the_official_answers(users):
    q3 = pd.read_csv(ROOT / "reports" / "stage5" / "q03.csv")
    assert users["post_night_orders"].sum() == q3["night_orders"].iloc[0]
    q12 = pd.read_csv(ROOT / "reports" / "stage5" / "q12.csv").set_index("experiment_group")
    e = effect("Night orders per assigned user")
    assert e["free_delivery"] == pytest.approx(q12.loc["free_delivery", "night_orders_per_user"])
    assert e["control"] == pytest.approx(q12.loc["control", "night_orders_per_user"])


def test_zero_order_users_are_kept(users):
    assert (users["post_night_orders"] == 0).sum() > 30_000  # most assigned users never order at night


def test_randomisation_is_balanced_in_practice():
    b = pd.read_csv(OUT / "balance.csv")
    srm = b[b["check"].str.startswith("Group sizes")].iloc[0]
    assert srm["p_value"] > 0.05, "sample-ratio mismatch"
    assert (b["smd"].dropna().abs() < 0.1).all(), "a pre-launch covariate is materially imbalanced"


def test_adjusted_effects_stay_inside_the_simple_confidence_interval():
    adj = pd.read_csv(OUT / "adjusted_effects.csv").set_index("metric")
    e = effect("Night orders per assigned user")
    a = adj.loc["Night orders per assigned user", "adjusted_difference"]
    assert e["diff_ci_low"] <= a <= e["diff_ci_high"]


def test_confidence_intervals_contain_the_estimate():
    e = pd.read_csv(OUT / "effects.csv")
    assert ((e["diff_ci_low"] <= e["difference"]) & (e["difference"] <= e["diff_ci_high"])).all()


def test_weekly_effect_adds_up_to_the_total(users):
    w = pd.read_csv(OUT / "weekly_effect.csv")
    assert list(w["week"]) == list(range(9, 17))
    e = effect("Night orders per assigned user")
    assert w["free_delivery_per_user"].sum() == pytest.approx(e["free_delivery"])
    assert w["control_per_user"].sum() == pytest.approx(e["control"])


def test_margin_bridge_adds_up():
    v = pd.read_csv(OUT / "offer_economics.csv").set_index("item")["value"]
    volume = v["Volume effect per assigned user (Rs)"]
    price = v["Price effect per assigned user (Rs)"]
    assert volume + price == pytest.approx(v["Net change in night variable margin per assigned user (Rs)"])
    assert v["Fees given up on free-delivery night orders, 8 weeks (Rs)"] == pytest.approx(
        25 * effect("Night orders per assigned user")["free_delivery"] * 21_098)


def test_no_percentage_lift_on_negative_baselines():
    e = pd.read_csv(OUT / "effects.csv")
    neg = e["control"] <= 0
    assert e.loc[neg, "relative_lift"].isna().all()


def test_charts_exist():
    for n in ["01_effects_forest", "02_weekly_lift", "03_margin_bridge"]:
        f = OUT / "charts" / f"{n}.png"
        assert f.exists() and f.stat().st_size > 10_000, n
