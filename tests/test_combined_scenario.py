"""
Ask the Data - combined scenario: ₹25 fee + store closures + order transfers (combined_scenario, 27 Dec).

Scenario A = current operation, B = ₹25 fee only (the Stage 10 preset 1 benchmark, unchanged), C = B with stores closed and
part of their orders transferred. These tests check the arithmetic identities, the capacity limit, the closure-candidate
rule and that the fee-only result is untouched. Expected values are read from the Stage 10 outputs or recomputed here,
never typed in.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import simulator as S  # noqa: E402

Q = ("What happens if we combine the ₹25 night delivery fee with closing the least viable stores and transferring their "
     "orders to nearby stores?")
PRESETS = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
REC = pd.read_csv(ROOT / "reports" / "stage10" / "city_recommendations.csv").set_index("city").recommendation
NIGHTS = S.WEEKS * 7


def preset(prefix):
    return PRESETS.loc[[i for i in PRESETS.index if i.startswith(prefix)][0]]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


@pytest.fixture(scope="module")
def close():
    return E.closure_candidates()[0]


# ---------------------------------------------------------------- routing
def test_exact_question_routes_to_combined_not_fee_only():
    a = E.ask(Q)
    assert a.query.intent == "combined_scenario" and a.kind == "simulation"
    assert a.audit["query id"] == "combined_scenario" and "combined_scenario" in a.audit["function"]
    assert a.audit["filters"]["fee"].startswith("₹25") and a.audit["filters"]["closed"] != "none"


@pytest.mark.parametrize("q, intent", [
    ("What happens if we combine the ₹25 fee with closing the least viable stores?", "combined_scenario"),
    ("What happens if we transfer orders from closed stores to nearby stores?", "combined_scenario"),
    ("What if we charge ₹25 and close SGUR00 and SGUR01?", "combined_scenario"),
    ("What if we close the least viable stores?", "combined_scenario"),
    ("What if we charge ₹25 and rider costs fall 10%?", "whatif"),
    ("What if we charge ₹25 and rider costs fall?", "scenario_clarify"),
    ("What is the projected four-week network contribution margin under the stop free delivery scenario?", "scenario"),
    ("What is the projected four-week network contribution margin under the combined plan?", "scenario"),
    ("What if we charge a ₹15 night delivery fee?", "fee_other"),
    ("What if we charge a ₹40 night delivery fee?", "fee_other"),
    ("What is the projected four-week network contribution margin under the selected scenario?", "simulator_selection"),
    ("What is the projected four-week network contribution margin under each scenario?", "scenario_compare"),
    ("What if the ₹25 night delivery fee reduces night orders by 5%?", "fee_impact"),
    ("If we stop free night delivery and charge ₹25, how does contribution margin change in each city?", "fee_impact"),
])
def test_scenario_precedence(q, intent):
    assert E.parse(q).intent == intent


def test_fee_word_detection_needs_no_word_boundary_before_rupee():
    assert E.scenario_levers("combine the ₹25 fee with closing stores")["fee"]
    assert not E.scenario_levers("close the least viable stores")["fee"]


# ---------------------------------------------------------------- B is the unchanged fee-only benchmark
def test_scenario_b_is_the_fee_only_benchmark(close):
    d = E.combined_scenario(close, 0.5)
    p1, p0 = preset("1."), preset("0.")
    assert abs(d.cm_a.sum() - p0.night_cm_4wk) < 1e-6
    assert abs(d.cm_b.sum() - p1.night_cm_4wk) < 1e-6
    assert abs((d.cm_b - d.cm_a).sum() - p1.change_vs_nothing_changes) < 1e-6
    fee = E.fee_scenario()
    assert np.allclose(d.cm_b.values, fee.loc[d.index, "cm_fee"].values)


def test_fee_only_answer_is_unchanged():
    a = E.ask("If we stop free night delivery and charge ₹25, how does contribution margin change in each city?")
    assert a.audit["query id"] == "fee_impact" and a.audit["result"]["reproduces_benchmark"]
    assert abs(a.audit["result"]["total_change"] - preset("1.").change_vs_nothing_changes) < 1


def test_combined_answer_states_the_benchmark():
    a = E.ask(Q)
    assert E.inr(preset("1.").change_vs_nothing_changes, 0, sign=True) in head(a)
    net = a.table[-1]
    assert net[3] == E.inr(preset("1.").night_cm_4wk) and net[2] == E.inr(preset("0.").night_cm_4wk)


# ---------------------------------------------------------------- identities (no double counting)
@pytest.mark.parametrize("r", [0.0, 0.25, 0.5, 0.75, 1.0])
@pytest.mark.parametrize("fee", [True, False])
def test_identities(close, r, fee):
    d = E.combined_scenario(close, r, fee=fee)
    assert np.allclose(d.cm_c, d.cm_b + d.fixed_saved - d.margin_lost)
    assert np.allclose(d.moved + d.lost, d.orders_b * d.closed_share)
    assert np.allclose(d.orders_c, d.orders_b - d.lost)
    assert np.allclose(d.fixed_saved, d.closed * NIGHTS * E.D.STORE_NIGHT_COST)
    untouched = d[d.closed == 0]
    assert np.allclose(untouched.cm_c, untouched.cm_b) and (untouched.moved == 0).all()
    if r == 0:
        assert (d.moved == 0).all()
    if r == 1:
        assert np.allclose(d.lost, 0)


def test_cm_rises_with_transfer_share(close):
    vals = [E.combined_scenario(close, r).cm_c.sum() for r in (0, 0.25, 0.5, 0.75, 1)]
    assert all(b > a for a, b in zip(vals, vals[1:]))


def test_variable_cost_of_transferred_orders(close):
    d = E.combined_scenario(close, 1.0)
    for c in d.index[d.closed > 0]:
        sim = S.simulate(E.D.engine_inputs(), E.D.components(), S.Scenario(offer="uniform", fee=25, lift="late")).set_index("city").loc[c]
        v = (sim.rider_cost + sim.packaging_cost + sim.refund_loss) / sim.orders
        assert abs(d.loc[c, "var_cost_moved"] - d.loc[c, "moved"] * v) < 1e-6


# ---------------------------------------------------------------- independent cross-check against the Stage 10 simulator
def test_reproduces_stage10_store_presets_when_shares_are_equal():
    one = [sorted(SN[SN.city == c].store_id.unique())[0] for c in E.D.CITIES]
    with_fee = E.combined_scenario(one, 1.0, fee=True, equal_shares=True).cm_c.sum()
    no_fee = E.combined_scenario(one, 1.0, fee=False, equal_shares=True).cm_c.sum()
    assert abs(with_fee - preset("7.").night_cm_4wk) < 1e-6
    three = S.simulate(E.D.engine_inputs(), E.D.components(), S.Scenario(lift="late", stores={c: 3 for c in E.D.CITIES})).contribution_margin.sum()
    assert abs(no_fee - three) < 1e-6


# ---------------------------------------------------------------- capacity limit
@pytest.mark.parametrize("r", [0.25, 0.6, 1.0])
def test_capacity_limit_respected(close, r):
    d = E.combined_scenario(close, r, cap=True)
    busiest = SN.groupby("store_id").orders.max()
    for c, row in d.iterrows():
        assert row.r_used <= r + 1e-12 and row.r_used <= row.r_cap + 1e-12
        for store, per_night, bmax in row.capacity:
            assert per_night <= busiest[store] + 1e-6 and bmax == busiest[store]
    assert d.cm_c.sum() <= E.combined_scenario(close, r).cm_c.sum() + 1e-6


def test_unconstrained_full_transfer_is_flagged(close):
    d = E.combined_scenario(close, 1.0)
    assert any(len(x) for x in d.over_capacity)
    a = E.ask(Q)
    assert "UNVERIFIED" in head(a) and "UNCONSTRAINED" in " ".join(a.notes)


def test_requested_transfer_share_is_used_exactly():
    a = E.ask("What happens if we charge ₹25, close the least viable stores and transfer 60% of their orders?")
    exp = E.combined_scenario(E.closure_candidates()[0], 0.6)
    assert a.audit["result"]["transfer_share_requested"] == 0.6 and abs(a.audit["result"]["cm_c"] - exp.cm_c.sum()) < 0.01
    assert "60%, as you asked" in head(a) and "UNCONSTRAINED and NOT VERIFIED" in head(a)
    assert "60%" in [re.sub(r"<[^>]+>|UNVERIFIED", "", r[0]).strip() for r in a.table2]


# ---------------------------------------------------------------- closure candidates come from existing evidence
def test_closure_candidates_rule(close):
    exit_cities = [c for c in E.D.CITIES if REC[c] == "EXIT CANDIDATE"]
    s13 = SN[SN.week.between(13, 16)].groupby(["city", "store_id"]).orders.sum().reset_index()
    for c in E.D.CITIES:
        stores = s13[s13.city == c].sort_values(["orders", "store_id"], ascending=[False, True]).store_id.tolist()
        if c in exit_cities:
            assert stores[0] not in close and set(stores[1:]) <= set(close)
        else:
            assert not set(stores) & set(close)


def test_closure_candidates_are_lowest_by_break_even(close):
    be = E.store_break_even_table()[0].sort_values("achieved")
    assert set(close) <= set(be.store_id.head(8))


def test_named_stores_are_used():
    a = E.ask("What if we charge ₹25 and close SGUR00 and SGUR01?")
    assert a.audit["result"]["closed"] == ["SGUR00", "SGUR01"]


def test_no_fee_word_means_no_fee():
    a = E.ask("What happens if we transfer orders from closed stores to nearby stores?")
    assert a.audit["filters"]["fee"] == "none"
    assert a.audit["result"]["cm_b"] == a.audit["result"]["cm_a"]


def test_city_rows_add_to_network():
    a = E.ask(Q)
    d = E.combined_scenario(a.audit["result"]["closed"], 1.0, cap=True)
    assert abs(d.cm_c.sum() - a.audit["result"]["cm_c"]) < 0.01
    assert a.table[-1][4].replace("<b>", "").replace("</b>", "") == E.inr(d.cm_c.sum())


# ---------------------------------------------------------------- other fee levels
def test_lower_fee_uses_simulator_and_is_labelled_assumption():
    a = E.ask("What if we charge a ₹15 night delivery fee?")
    exp = S.simulate(E.D.engine_inputs(), E.D.components(), S.Scenario(offer="free_group", fee=15, lift="late")).contribution_margin.sum()
    base = preset("0.").night_cm_4wk
    assert abs(a.audit["result"]["change"] - round(exp - base, 2)) < 0.01 and "assumed" in head(a)


def test_fee_above_25_refused():
    a = E.ask("What if we charge a ₹40 night delivery fee?")
    assert a.kind == "unsupported" and "₹" not in re.sub(r"₹40|₹0|₹25", "", head(a))
