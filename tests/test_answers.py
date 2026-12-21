"""
Zippto Night Owl - Stage 5 checks on the 12 official answers.

Run from the project root, after src/answer_questions.py:
    python -m pytest tests -v
"""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "stage5"


def q(n):
    return pd.read_csv(OUT / f"q{n:02d}.csv")


def test_every_answer_matches_between_sql_and_python():
    chk = pd.read_csv(OUT / "sql_vs_python.csv")
    assert chk["question"].nunique() == 12
    assert chk["match"].all(), chk[~chk["match"]].to_string()


def test_answer_table_has_all_12_questions():
    t = pd.read_csv(OUT / "answer_table.csv", encoding="utf-8-sig")
    assert list(t["question"]) == [f"q{n:02d}" for n in range(1, 13)]
    assert t["answer"].notna().all() and t["sql_matches_python"].all()


def test_counts_agree_with_the_cleaning_stage():
    assert q(1).iloc[0, 0] == 316_981
    assert q(10).iloc[0, 0] == 3_702
    assert q(11)["utc_rows"].iloc[0] == 102_224


def test_since_launch_questions_use_the_same_order_base():
    total = q(3)["all_orders"].iloc[0]
    assert q(4)["orders"].sum() == total
    assert q(5)["orders"].sum() == total
    assert q(6)["orders"].sum() == total
    assert q(3)["night_orders"].iloc[0] == q(7)["night_orders"].sum()


def test_net_gmv_is_gmv_minus_refunds_and_ranked():
    t = q(2)
    assert (t["net_gmv"] - (t["gmv"] - t["refunds"])).abs().max() < 0.01
    assert t["net_gmv"].is_monotonic_decreasing


def test_q7_city_is_the_minimum():
    t = q(7)
    assert t.iloc[0]["cm_per_night_order_official"] == t["cm_per_night_order_official"].min()


def test_repeat_rate_bounds():
    t = q(8).iloc[0]
    assert 0 < t["repeat_customers"] <= t["night_customers"]
    assert t["repeat_rate_pct"] == pytest.approx(100 * t["repeat_customers"] / t["night_customers"])


def test_experiment_uses_all_assigned_users():
    t = q(12).set_index("experiment_group")
    assert t.loc["free_delivery", "assigned_users"] == 21_098
    assert t.loc["control", "assigned_users"] == 20_902
    assert t["night_orders"].sum() == q(3)["night_orders"].iloc[0]
    lift = t.loc["free_delivery", "night_orders_per_user"] / t.loc["control", "night_orders_per_user"] - 1
    assert t.loc["free_delivery", "lift_vs_control_pct"] == pytest.approx(100 * lift)
