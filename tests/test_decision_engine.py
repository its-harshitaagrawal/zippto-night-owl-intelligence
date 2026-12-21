"""
Zippto Night Owl - Stage 10 checks on the decision engine.

Run from the project root, after src/decision_engine.py:
    python -m pytest tests -v
"""
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import decision_engine as eng  # noqa: E402


@pytest.fixture(scope="module")
def inp():
    return eng.load_inputs()


@pytest.fixture(scope="module")
def con():
    c = duckdb.connect(str(ROOT / "data" / "model" / "night_owl.duckdb"), read_only=True)
    yield c
    c.close()


def test_nothing_changes_reproduces_the_stage_8_loss(inp):
    base = eng.simulate(inp).set_index("city")
    assert np.allclose(base["night_cm_4wk"], inp["stage8_expected_cm_4wk"], atol=0.01)
    assert np.allclose(base["orders_4wk"], inp["forecast_orders_4wk"])


def test_fee_lever_follows_the_measured_fee_and_lift(inp):
    base, stop, allfree = (eng.simulate(inp, offer=o).set_index("city") for o in ("current", "none", "all"))
    assert (stop["orders_4wk"] < base["orders_4wk"]).all() and (allfree["orders_4wk"] > base["orders_4wk"]).all()
    assert (stop["margin_per_order_before_store_cost"] > base["margin_per_order_before_store_cost"]).all()
    r = inp.loc["Mumbai"]
    expected = r["forecast_orders_4wk"] * (r["free_share"] / (1 + r["lift_late"]) + 1 - r["free_share"])
    assert stop.loc["Mumbai", "orders_4wk"] == pytest.approx(expected)


def test_closing_stores_and_hours_behave_as_documented(inp):
    off = eng.simulate(inp, stores={c: 0 for c in eng.CITIES})
    assert (off["night_cm_4wk"] == 0).all() and (off["orders_4wk"] == 0).all()
    keep_all = eng.simulate(inp, stores={c: 3 for c in eng.CITIES}, store_retention=1.0)
    keep_none = eng.simulate(inp, stores={c: 3 for c in eng.CITIES}, store_retention=0.0)
    assert np.allclose(keep_all["orders_4wk"], inp["forecast_orders_4wk"].values)
    assert np.allclose(keep_none["orders_4wk"], inp["forecast_orders_4wk"].values * 3 / 4)
    early = eng.simulate(inp, close_hour=3).set_index("city")
    assert np.allclose(early["orders_4wk"], inp["forecast_orders_4wk"] * (1 - inp["hour_share_3"]))
    assert np.allclose(early["store_cost"], eng.simulate(inp).set_index("city")["store_cost"])  # cost sheet: flat


def test_untested_volumes_are_flagged(inp):
    assert eng.simulate(inp, stores={c: 2 for c in eng.CITIES})["busier_than_ever_observed"].all()
    assert not eng.simulate(inp)["busier_than_ever_observed"].any()


def test_recommendations_follow_the_rules(inp):
    rec = eng.recommend(inp).set_index("city")
    assert set(rec["recommendation"]) <= set(eng.RULES)
    for city, r in rec.iterrows():
        if r["recommendation"] == "EXIT CANDIDATE":
            assert r["share_of_break_even"] < 0.5 and pd.isna(r["fix_offer"])
        if r["recommendation"] == "OPTIMISE":
            assert r["share_of_break_even"] >= 0.75 or r["fix_night_cm_4wk"] >= 0


def test_hour_values_and_actions(con):
    h = eng.hour_actions(con)
    assert len(h) == 16 and h["night_orders"].sum() == 29_343
    assert (h["action_cost_fixed"] == "KEEP").all()          # cost sheet: closing an hour saves nothing
    assert np.allclose(h["value_cost_by_hours"], h["value_cost_fixed"] - 575)


def test_customer_value_adds_up():
    v = eng.customer_value()
    cust = pd.read_csv(ROOT / "reports" / "stage7" / "customer_table.csv")
    assert v["customers"].sum() == 8_968
    assert v["night_margin_before_store_cost"].sum() == pytest.approx(cust["night_var_margin"].sum())


def test_every_approved_question_runs_and_matches_verified_numbers(con):
    qs = eng.approved_questions()
    assert len(qs) == 10
    for key, (_, _, takes_city) in qs.items():
        assert len(eng.ask(con, key, "Mumbai" if takes_city else None)) > 0
    assert eng.ask(con, "night_by_city")["night_orders"].sum() == 29_343
    be = eng.ask(con, "break_even_by_city").set_index("city").sort_index()
    s4 = pd.read_csv(ROOT / "reports" / "stage4" / "break_even.csv").set_index("city").sort_index()
    assert np.allclose(be["break_even_orders_per_store_night"], s4["break_even_orders_per_store_night"], atol=0.05)


def test_ask_night_owl_refuses_anything_unsafe(con, tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        eng.ask(con, "night_by_hour", "Mumbai'; DROP TABLE fact_orders; --")
    bad = tmp_path / "bad.sql"
    bad.write_text("-- name: evil\n-- question: Delete everything?\nDELETE FROM fact_orders;\n", encoding="utf-8")
    monkeypatch.setattr(eng, "ASK_SQL", bad)
    with pytest.raises(ValueError):
        eng.approved_questions()
