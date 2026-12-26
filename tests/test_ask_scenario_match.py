"""
Ask the Data - a question naming one approved scenario is answered directly from reports/stage10/preset_scenarios.csv
(27 Dec). Clarification only when the wording names genuinely different scenarios. Stopping free delivery and stopping
night delivery stay distinct. Every figure is read from the scenario file, never typed in.
"""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402

P = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv")


def preset(prefix):
    return P[P.scenario.str.startswith(prefix)].iloc[0]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


STOP_FREE = [
    "What is the projected four-week network contribution margin under the stop-free-delivery scenario?",
    "What is the projected four-week network contribution margin under the stop free delivery scenario?",
    "What is the projected four-week CM if we end free delivery?",
    "What is the projected four-week network CM if we remove free delivery?",
    "What is the projected 4-week contribution margin if everyone pays ₹25?",
    "Under the end-free-delivery scenario, what is the projected 4-week network CM?",
]
STOP_NIGHT = [
    "What is the projected four-week network CM under the stop night delivery scenario?",
    "What is the projected four-week CM if we stop night delivery entirely?",
    "What is the projected four-week CM under the stop-night-delivery scenario?",
]


@pytest.mark.parametrize("q", STOP_FREE)
def test_stop_free_delivery_answered_directly(q):
    a = E.ask(q)
    p1, p0 = preset("1."), preset("0.")
    assert a.query.intent == "scenario" and a.kind == "simulation"
    h = head(a)
    assert p1.scenario.split(". ", 1)[1] in h
    assert E.inr(p1.night_cm_4wk, 0) in h and E.inr(p1.change_vs_nothing_changes, 0, sign=True) in h
    assert E.inr(p0.night_cm_4wk, 0) in h and "23 Nov – 20 Dec 2026" in h
    assert "Which" not in h


@pytest.mark.parametrize("q", STOP_NIGHT)
def test_stop_night_delivery_is_a_different_scenario(q):
    a = E.ask(q)
    p8 = preset("8.")
    assert a.query.intent == "scenario"
    h = head(a)
    assert p8.scenario.split(". ", 1)[1] in h and E.inr(p8.night_cm_4wk, 0) in h
    assert preset("1.").scenario.split(". ", 1)[1] not in h


def test_two_different_scenarios_ask_which():
    a = E.ask("What is the projected four-week CM under the scenario where we stop free delivery or stop night delivery?")
    assert a.kind == "clarify" and "matches 2 different scenarios" in head(a)
    assert len(a.table) == 3                 # nothing changing + the two matched scenarios


def test_each_scenario_lists_all():
    a = E.ask("What is the projected four-week network contribution margin under each scenario?")
    assert a.query.intent == "scenario_compare" and len(a.table) == len(P) + 1


def test_combined_plan_not_ambiguous():
    a = E.ask("What is the projected four-week CM under the combined plan: stop free delivery and pause Gurugram and Hyderabad?")
    assert a.query.intent == "scenario" and E.inr(preset("9.").night_cm_4wk, 0) in head(a)


def test_fee_impact_question_unchanged():
    assert E.parse("What happens if we stop free delivery?").intent == "fee_impact"
    assert E.parse("If we stop free night delivery and charge ₹25, how does contribution margin change in each city?").intent == "fee_impact"
