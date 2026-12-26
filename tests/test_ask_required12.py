"""
Ask the Data - the 12 required questions (27 Dec audit).

For each question: the query id, the function, the data source, the stated assumptions, the result and the narrative.
Expected figures are recomputed from the published data or read from the verified stage outputs; none is typed in.
"""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import data as D  # noqa: E402

PRESETS = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")
P1 = PRESETS.loc[[i for i in PRESETS.index if i.startswith("1.")][0]]

QUESTIONS = {
    1: "Why is night delivery losing money even though individual orders make money?",
    2: "If every store increases its night orders by 10%, which stores become profitable?",
    3: "If we stop free night delivery and charge ₹25, how does contribution margin change in each city?",
    4: "What if the ₹25 fee reduces night orders by 5%?",
    5: "What happens if we combine the ₹25 fee with closing the least viable stores?",
    6: "What happens if we transfer orders from closed stores to nearby stores?",
    7: "Which stores are closest to break-even?",
    8: "How many orders does each store need to break even?",
    9: "Which city has the worst night contribution margin?",
    10: "Was free night delivery financially worthwhile?",
    11: "How much did the free-delivery experiment improve order frequency?",
    12: "What is the projected four-week network contribution margin under the selected scenario?",
}
EXPECT = {  # n: (query id, kind)
    1: ("why_night_loses", "observed"), 2: ("store_growth_sim", "simulation"), 3: ("fee_impact", "simulation"),
    4: ("fee_impact", "simulation"), 5: ("combined_scenario", "simulation"), 6: ("combined_scenario", "simulation"),
    7: ("store_break_even", "observed"), 8: ("store_break_even", "observed"), 9: ("worst_city", "observed"),
    10: ("experiment_breakeven", "observed"), 11: ("experiment_lift", "observed"), 12: ("simulator_selection", "clarify"),
}


@pytest.fixture(scope="module")
def answers():
    return {n: E.ask(q) for n, q in QUESTIONS.items()}


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


@pytest.mark.parametrize("n", list(QUESTIONS))
def test_route_function_source(answers, n):
    a = answers[n]
    qid, kind = EXPECT[n]
    assert a.audit["query id"] == qid, (n, a.audit["query id"])
    assert a.kind == kind
    assert a.audit["function"] and a.audit["source"] and a.audit["validation"]
    assert head(a).strip()


def test_q1_density_story(answers):
    h = head(answers[1])
    n = D.totals(D.daily(slots=("night",)))
    assert "₹2,300" in h and "too few orders" in h
    assert E._money(float(n.contribution_margin.iloc[0] / n.orders.iloc[0])) in h


def test_q2_newly_profitable_match_simulation(answers):
    d = E.store_growth_sim(0.10)[0] if isinstance(E.store_growth_sim(0.10), tuple) else E.store_growth_sim(0.10)
    new = list(d[d.newly].store_id)
    h = head(answers[2])
    for s in new:
        assert s in h
    assert "Simulation" in h


def test_q3_reproduces_benchmark(answers):
    r = answers[3].audit["result"]
    assert r["reproduces_benchmark"] and abs(r["total_change"] - P1.change_vs_nothing_changes) < 1
    assert set(r["by_city"]) == set(D.CITIES)


def test_q4_extra_demand_lowers_improvement(answers):
    a = answers[4]
    assert a.audit["filters"]["extra demand change"] == -0.05
    assert a.audit["result"]["total_change"] < P1.change_vs_nothing_changes
    assert "fee revenue" in head(a)


def test_q5_combined_has_three_scenarios_and_benchmark(answers):
    a = answers[5]
    h = head(a)
    assert "A current operation" in h and "B ₹25 fee only" in h and "C the fee plus closing" in h
    assert E.inr(P1.change_vs_nothing_changes, 0, sign=True) in h and "UNVERIFIED" in h


def test_q6_transfer_flags_missing_capacity_data(answers):
    a = answers[6]
    assert a.audit["filters"]["fee"] == "none"
    assert "no store locations, distances or capacity" in head(a)
    assert any("ASSUMPTIONS NOT IN THE DATA" in n for n in a.notes)


def test_q7_q8_consistent_break_even(answers):
    st = E.store_break_even_table()[0]
    closest = st.sort_values(["gap", "store_id"]).store_id.iloc[0]
    for n in (7, 8):
        assert answers[n].audit["result"]["closest_by_gap"][0] == closest
    assert len(answers[8].table) == len(st) == 16


def test_q9_both_measures(answers):
    n = D.totals(D.daily(slots=("night",)), by="city")
    per = (n.contribution_margin / n.orders)
    h = head(answers[9])
    assert per.idxmin() in h and n.contribution_margin.idxmin() in h


def test_q10_not_worthwhile(answers):
    h = head(answers[10])
    assert h.startswith("No.")
    assert E.inr(D.offer_value("Net change, whole free-delivery group, 8 weeks (Rs)")) in h


def test_q11_frequency_lead_has_no_yes(answers):
    h = head(answers[11])
    e = D.effect("Night orders per assigned user")
    assert not h.startswith("Yes") and E.pct(e["relative_lift"], 1) in h


def test_q12_without_a_selection_says_so(answers):
    a = answers[12]                    # no Decision simulator selection outside the app: say so, never default to a scenario
    assert "No scenario is currently selected" in head(a) and "₹" not in head(a)
