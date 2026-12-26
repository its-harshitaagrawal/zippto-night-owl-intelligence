"""
Ask the Data - the three ₹25 fee variants must reach different calculations and give distinct, consistent results
(27 Dec verification). Fee only and fee + extra demand % use fee_scenario (the extra % is a parameter of the same
function); fee + a cost lever uses the general simulator what-if with the fee switched on. Nothing is typed in: every
expected figure comes from simulator.simulate or the Stage 10 presets.
"""
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import simulator as S  # noqa: E402

PRESETS = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")
P1 = PRESETS.loc[[i for i in PRESETS.index if i.startswith("1.")][0]]
Q1 = "What happens if we charge every previously free night-delivery customer ₹25?"
Q2 = "What if we charge ₹25 and night orders fall by an additional 5%?"
Q3 = "What if we charge ₹25 and rider costs fall by 10%, with no demand reduction?"


def sim(**kw):
    comps = E.D.components().copy()
    r = kw.pop("rider", 0.0)
    comps["rider_per_order"] = comps["rider_per_order"] * (1 + r)
    return S.simulate(E.D.engine_inputs(), comps, S.Scenario(**kw)).set_index("city")


BASE = sim().contribution_margin.sum()


def test_three_variants_route_to_their_functions():
    a1, a2, a3 = E.ask(Q1), E.ask(Q2), E.ask(Q3)
    assert a1.audit["query id"] == a2.audit["query id"] == "fee_impact"
    assert a1.audit["filters"]["extra demand change"] == "none" and a2.audit["filters"]["extra demand change"] == -0.05
    assert a3.audit["query id"] == "whatif" and "rider cost per order −10%" in a3.audit["filters"]["levers"]
    assert any("₹25 fee" in x for x in a3.audit["filters"]["levers"])


def test_variant_results_are_distinct_and_match_the_simulator():
    r1 = E.ask(Q1).audit["result"]["total_change"]
    r2 = E.ask(Q2).audit["result"]["total_change"]
    r3 = E.ask(Q3).audit["result"] - BASE
    assert abs(r1 - P1.change_vs_nothing_changes) < 1
    assert abs(r2 - (sim(offer="uniform", fee=25, demand_change=-0.05).contribution_margin.sum() - BASE)) < 1
    assert abs(r3 - (sim(offer="uniform", fee=25, rider=-0.10).contribution_margin.sum() - BASE)) < 1
    assert r2 < r1 < r3


def test_fee_plus_rider_split_adds_up():
    a = E.ask(Q3)
    vals = [float(re.sub(r"<[^>]+>|₹|,|\+", "", r[1]).replace("−", "-")) for r in a.table2]
    assert abs(vals[0] + vals[1] + vals[2] - vals[3]) <= 1
    assert abs(vals[0] - round(P1.change_vs_nothing_changes)) <= 1
    rider_only = sim(rider=-0.10).contribution_margin.sum() - BASE
    assert abs(vals[1] - round(rider_only)) <= 1 and vals[2] < 0      # the fee loses orders, so less rider saving


def test_city_rows_sum_to_network_unrounded():
    for kw in ({"offer": "uniform", "fee": 25}, {"offer": "uniform", "fee": 25, "demand_change": -0.05},
               {"offer": "uniform", "fee": 25, "rider": -0.10}):
        d = sim(**kw)
        assert abs(d.contribution_margin.sum() - d.contribution_margin.values.sum()) < 1e-9


def test_mumbai_only_audit():
    a = E.ask("What if we charge ₹25 in Mumbai only?")
    r = a.audit["result"]
    assert "Mumbai only" in a.audit["filters"]["cities"]
    assert abs(r["named_cities_change"] - r["by_city"]["Mumbai"]) < 0.01
    assert abs(r["network_cm_named_cities_only"] - (BASE + r["by_city"]["Mumbai"])) < 1


def test_full_transfer_request_shows_unconstrained_value():
    a = E.ask("What happens if we charge ₹25, close the least viable stores and transfer 100% of their orders?")
    h = re.sub(r"<[^>]+>", "", a.headline)
    full = E.combined_scenario(E.closure_candidates()[0], 1.0).cm_c.sum()
    assert "UNCONSTRAINED and NOT VERIFIED" in h and E.inr(full) in h
