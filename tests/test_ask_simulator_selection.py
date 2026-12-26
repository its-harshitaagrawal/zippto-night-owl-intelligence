"""
Ask the Data <-> Decision simulator: "under the selected scenario" uses the simulator's current selection (27 Dec).

The selection is read from the shared Streamlit session state at the moment the question is asked and run through the
same simulator.simulate as the simulator page. No selection -> say so and ask; an unknown selection -> refuse; never a
silent default. Expected figures come from simulator.simulate / the Stage 10 presets, never typed in.
"""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path[:0] = [str(DASH)]

import ask_engine as E  # noqa: E402
import simulator as S  # noqa: E402

Q = "What is the projected four-week network contribution margin under the selected scenario?"
NAMES = list(S.PRESETS)
P = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")


def ask_with(sim, text=Q):
    q = E.parse(text)
    q.sim = sim
    return E.answer(q)


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def test_routes_to_selection():
    for t in (Q, "What is the projected CM for the scenario I selected in the simulator?", "Under the current scenario, what is the network CM?"):
        assert E.parse(t).intent == "simulator_selection", t


def test_no_scenario_selected():
    a = ask_with(None)
    assert a.kind == "clarify" and "No scenario is currently selected" in head(a) and "₹" not in head(a)


@pytest.mark.parametrize("i", [1, 4, 9, 0])
def test_preset_selected(i):
    a = ask_with({"preset": NAMES[i], "state": {}})
    r = a.audit["result"]
    ref = P.loc[NAMES[i]]
    assert r["scenario_id"] == str(i)
    assert abs(r["cm"] - ref.night_cm_4wk) < 0.01 and abs(r["change"] - ref.change_vs_nothing_changes) < 0.01
    h = head(a)
    assert NAMES[i] in h and E.inr(ref.night_cm_4wk, 0) in h and "23 Nov – 20 Dec 2026" in h and "not an observed" in h
    city = [float(re.sub(r"<[^>]+>|₹|,", "", x[4]).replace("−", "-")) for x in a.table[:-1]]
    assert abs(sum(city) - ref.night_cm_4wk) <= 2                      # each city rounded to the rupee on its own


def test_invalid_selection():
    a = ask_with({"preset": "42. Not a scenario", "state": {}})
    assert a.kind == "unsupported" and "not available" in head(a) and "₹" not in head(a)
    assert "cm" not in (a.audit.get("result") or {})


def test_custom_selection_uses_the_page_builder():
    state = {"sim_offer": "uniform", "sim_fee": 15, "sim_lift": "late", "sim_ret": 0, "sim_close": 4, "sim_hshift": 0, "sim_cbh": False,
             "sim_nights": 7, "sim_nshift": 0, "sim_demand": 0, "sim_rider": 58.0, "sim_rider_on": False, "sim_pack": 7.0,
             "sim_pack_on": False, "sim_store_cost": 2300.0, **{f"sim_stores_{c}": 4 for c in S.CITIES}}
    a = ask_with({"preset": S.CUSTOM, "state": state})
    exp = S.simulate(E.D.engine_inputs(), E.D.components(), S.Scenario(offer="uniform", fee=15)).contribution_margin.sum()
    assert a.audit["result"]["scenario_id"] == "custom" and abs(a.audit["result"]["cm"] - exp) < 0.01


# ------------------------------------------------------------------ end to end: the two pages share one session
SRC = (f"import sys; sys.path[:0] = [{str(DASH)!r}]\nimport streamlit as st, theme, views_sim, views_ask\ntheme.inject_css()\n"
       "if st.session_state.get('_page') == 'sim':\n    views_sim.simulator()\nelse:\n    views_ask.ask()\n")


def _last_answer(at):
    return at.session_state["ask_history"][-1][1]


def test_end_to_end_no_selection_then_switch_1_to_9():
    at = AppTest.from_string(SRC, default_timeout=180).run()
    at.session_state["ask_pending"] = Q
    at.run()
    assert not at.exception and _last_answer(at).kind == "clarify"          # simulator never opened: nothing selected
    for i in (1, 9):
        at.session_state["_page"] = "sim"
        at.run()
        at.selectbox(key="sim_preset").set_value(NAMES[i]).run()
        assert at.session_state["keep_sim_preset"] == NAMES[i]
        at.session_state["_page"] = "ask"
        at.run()
        at.session_state["ask_pending"] = Q
        at.run()
        a = _last_answer(at)
        assert not at.exception and a.audit["result"]["scenario_id"] == str(i)
        assert abs(a.audit["result"]["cm"] - P.loc[NAMES[i]].night_cm_4wk) < 0.01


def test_scenario_wording_is_not_called_measured():
    a = E.ask("What is the projected four-week network contribution margin under the stop-free-delivery scenario?")
    h = head(a)
    assert "The effect is measured in the experiment" not in h
    assert ("The ₹25 demand response is informed by the measured experiment; the four-week contribution margin is a forecast "
            "simulation, not an observed financial result.") in h
