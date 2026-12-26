"""
Ask the Data - explicit "no change" instructions override every default (27 Dec).

"What happens to night contribution margin if rider costs decrease by 10% across all four cities, with no delivery fee
change and no demand change?" must move only rider cost: no ₹25 fee, no fee demand response, projected orders exactly as
forecast. Expected figures come from simulator.simulate run directly with the same financial definitions.
"""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import simulator as S  # noqa: E402

EXACT = ("What happens to night contribution margin if rider costs decrease by 10% across all four cities, with no delivery "
         "fee change and no demand change?")
RIDER_ONLY = [
    EXACT,
    "What if rider costs fall 10% with no fee change?",
    "What if rider costs drop by 10% and the delivery fee stays the same?",
    "What if rider costs fall 10%, keeping the fee unchanged and demand constant?",
    "What if rider costs fall 10% without changing the fee?",
    "Don't charge a fee, what if rider costs fall 10%?",
    "What if rider costs fall 10% and demand stays the same, with free delivery unchanged?",
    "What if rider costs fall 10%?",
]


def simulate(rider=0.0, **kw):
    comps = E.D.components().copy()
    comps["rider_per_order"] = comps["rider_per_order"] * (1 + rider)
    return S.simulate(E.D.engine_inputs(), comps, S.Scenario(**kw)).set_index("city")


BASE = simulate()
EXPECTED = simulate(rider=-0.10)


def num(x):
    return float(re.sub(r"<[^>]+>|₹|,|\+", "", str(x)).replace("−", "-"))


@pytest.mark.parametrize("q", RIDER_ONLY)
def test_only_the_rider_lever_is_active(q):
    a = E.ask(q)
    assert a.audit["query id"] == "whatif"
    assert a.audit["filters"]["levers"] == ["rider cost per order −10%"]
    assert abs(a.audit["result"] - EXPECTED.contribution_margin.sum()) < 0.01


@pytest.mark.parametrize("q", RIDER_ONLY)
def test_orders_stay_at_the_baseline_forecast(q):
    a = E.ask(q)
    for row in a.table[:-1]:
        c = row[0]
        assert num(row[1]) == num(row[3]) == round(BASE.loc[c, "orders"])
    assert num(a.table[-1][1]) == num(a.table[-1][3]) == round(BASE.orders.sum())


def test_city_results_match_the_simulator_and_sum_to_network():
    a = E.ask(EXACT)
    for row in a.table[:-1]:
        c = row[0]
        assert num(row[2]) == round(BASE.loc[c, "contribution_margin"])
        assert num(row[4]) == round(EXPECTED.loc[c, "contribution_margin"])
    assert abs(EXPECTED.contribution_margin.sum() - sum(EXPECTED.contribution_margin.values)) < 1e-9
    assert num(a.table[-1][4]) == round(EXPECTED.contribution_margin.sum())
    assert num(a.table[-1][5]) == round(EXPECTED.contribution_margin.sum() - BASE.contribution_margin.sum())


def test_answer_states_what_was_kept_unchanged():
    a = E.ask(EXACT)
    assert "Kept unchanged, as you asked" in a.notes[0] and "no ₹25 fee" in a.notes[0]
    assert "₹25" not in re.sub(r"<[^>]+>", "", a.headline)


@pytest.mark.parametrize("t, excluded", [
    ("with no delivery fee change and no demand change", {"fee", "demand"}),
    ("the delivery fee stays the same", {"fee"}),
    ("without changing the fee", {"fee"}),
    ("don't charge a fee", {"fee"}),
    ("night orders do not fall", {"demand"}),
    ("keep the ₹25 fee and close stores", set()),
    ("charge a ₹25 fee", set()),
])
def test_negation_detection(t, excluded):
    assert E.strip_negations(E._norm(t))[1] == excluded


@pytest.mark.parametrize("q, intent", [
    ("What if we charge ₹25 and rider costs fall by 10%, with no demand reduction?", "whatif"),
    ("What if we keep the ₹25 fee and close the least viable stores?", "combined_scenario"),
    ("What if night orders do not fall and we charge a ₹25 fee?", "fee_impact"),
    ("What happens if we charge every previously free night-delivery customer ₹25?", "fee_impact"),
])
def test_requested_fee_still_applies(q, intent):
    assert E.parse(q).intent == intent
    assert E.scenario_levers(E._norm(q))["fee"]


def test_fee_plus_rider_differs_from_rider_only():
    both = E.ask("What if we charge ₹25 and rider costs fall by 10%, with no demand reduction?").audit["result"]
    only = E.ask(EXACT).audit["result"]
    assert abs(both - simulate(rider=-0.10, offer="uniform", fee=25).contribution_margin.sum()) < 0.01 and both != only
