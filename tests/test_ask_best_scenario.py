"""
Ask the Data - "best-performing scenario, and which cities stay loss-making under it" (27 Dec).

Compares every scenario result (the ten Decision simulator presets via simulator.simulate, plus the Ask the Data
closure / transfer simulations), ranks by projected four-week network CM, reads city CM from the same simulation, and
never falls back to historical city profitability. Expected values are recomputed from the simulator, never typed in.
"""
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import simulator as S  # noqa: E402

Q = "What is the best-performing scenario financially, and which cities would still be loss-making under it?"
INP, COMPS = E.D.engine_inputs(), E.D.components()
SIM = {n: S.simulate(INP, COMPS, S.preset(n)).set_index("city") for n in S.PRESETS}
P = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")
BEST_STD = max(SIM, key=lambda n: SIM[n].contribution_margin.sum())


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


@pytest.mark.parametrize("q", [Q, "Which scenario gives the highest projected contribution margin?", "What is the best financial scenario?",
                               "Which cities remain loss-making under the best scenario?", "Rank all scenarios by contribution margin"])
def test_routes_to_scenario_comparison_not_history(q):
    a = E.ask(q)
    assert a.audit["query id"] == "best_scenario" and a.kind == "simulation"
    assert "since launch" not in head(a) and "data/public/orders_daily.csv; data/public/store_nights.csv" != a.audit["source"]


def test_ranking_is_by_projected_network_cm_and_covers_every_scenario():
    lg, base = E.scenario_league()
    assert list(lg.cm) == sorted(lg.cm, reverse=True)
    std = lg[lg.source == "Decision simulator preset"]
    assert len(std) == len(S.PRESETS)
    for _, r in std.iterrows():
        name = f"{r.id}. {r.scenario}"
        assert abs(r.cm - SIM[name].contribution_margin.sum()) < 1e-6 and abs(r.cm - P.loc[name].night_cm_4wk) < 0.01
    assert (lg.source == "Ask the Data closure / transfer simulation").sum() == 3
    assert abs(base - P.loc[[i for i in P.index if i.startswith("0.")][0]].night_cm_4wk) < 0.01


def test_best_simulator_scenario_city_breakdown():
    a = E.ask(Q)
    r = a.audit["result"]
    sim = SIM[BEST_STD]
    assert r["best_simulator"] == BEST_STD.split(". ", 1)[1]
    assert abs(r["best_simulator_cm"] - sim.contribution_margin.sum()) < 0.01
    for c in E.D.CITIES:
        assert abs(r["best_simulator_cities"][c] - sim.loc[c, "contribution_margin"]) < 0.01
        assert abs(r["best_simulator_cities"][c] - P.loc[BEST_STD][f"cm_{c}"]) < 0.01
    assert abs(sum(r["best_simulator_cities"].values()) - r["best_simulator_cm"]) < 0.01


def test_negative_and_positive_cities():
    a = E.ask(Q)
    r = a.audit["result"]
    sim = SIM[BEST_STD]
    assert set(r["best_simulator_loss_making"]) == set(sim.index[sim.contribution_margin < 0])
    assert set(r["best_simulator_profitable"]) == set(sim.index[sim.contribution_margin > 0])
    h = head(a)
    for c in r["best_simulator_loss_making"]:
        assert f"{c} ({E.inr(sim.loc[c, 'contribution_margin'], 0)})" in h.split("profitable:")[0]
    t2 = {row[0]: row for row in a.table2[:-1]}
    for c in E.D.CITIES:
        assert t2[c][2] == ("loss-making" if sim.loc[c, "contribution_margin"] < 0 else "profitable")


def test_unverified_scenarios_are_not_recommended():
    a = E.ask(Q)
    r = a.audit["result"]
    lg, _ = E.scenario_league()
    ok = lg[lg.capacity_ok]
    assert r["verified_alternative"] == ok.iloc[0].scenario and abs(r["verified_cm"] - ok.iloc[0].cm) < 0.01
    h = head(a)
    if not r["best_simulator_capacity_ok"]:
        assert "Not an operational recommendation" in h and "Best capacity-verified alternative" in h
    if not r["best_capacity_ok"]:
        assert "UNCONSTRAINED" in h
    rows = {row[1]: row for row in a.table}
    for _, x in lg.iterrows():
        assert (rows[x.scenario][5] == "OK") == bool(x.capacity_ok)
    notes = " ".join(a.notes)
    assert all(x.scenario + ": " + x.assumptions in notes for _, x in lg.iterrows())
    assert "every closed store's order moves (UNCONSTRAINED)" in notes


def test_capacity_flag_matches_simulator():
    lg, _ = E.scenario_league()
    for _, r in lg[lg.source == "Decision simulator preset"].iterrows():
        sim = SIM[f"{r.id}. {r.scenario}"]
        assert sorted(r.over) == sorted(sim.index[sim.beyond_observed])


def test_paused_cities_are_neither_profitable_nor_loss_making():
    a = E.ask(Q)
    lg, _ = E.scenario_league()
    alt = lg[lg.capacity_ok].iloc[0]
    paused = [c for c in E.D.CITIES if not alt.open[c]]
    h = head(a)
    if paused:
        assert "paused (₹0): " + ", ".join(paused) in h


def test_historical_city_question_still_historical():
    assert E.ask("Which cities are losing money?").audit["query id"] == "city_ranking"
