"""
Ask the Data - which stores a closure question closes (closure_selection, 27 Dec).

"Close the three worst-performing stores in each city" must close 3 stores in EACH city (12 in total), ranked within each
city by the approved store ranking (total refund-adjusted night CM since launch, worst first). "Close the six Stage 10
exit-candidate stores" must keep closing the Stage 10 set. One rule is never silently swapped for the other. Expected values
are recomputed here from the public store-night file and the simulator, never typed in.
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

SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
COST = float(SN.store_night_cost.iloc[0])
NIGHTS = S.WEEKS * 7
Q12 = ("If we close the three worst-performing stores in each city, how much fixed cost would we save, how many orders could "
       "we lose, and what would happen to total night contribution margin?")
Q6 = "What if we close the six Stage 10 exit-candidate stores?"


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def worst_per_city(n):
    s = SN[SN.week.between(9, 16)].groupby(["city", "store_id"], as_index=False).contribution_margin.sum()
    s = s.sort_values(["contribution_margin", "store_id"])
    return sorted(s.groupby("city").head(n).store_id)


@pytest.fixture(scope="module")
def a12():
    return E.ask(Q12)


@pytest.fixture(scope="module")
def a6():
    return E.ask(Q6)


def test_per_city_question_closes_twelve_three_per_city(a12):
    r = a12.audit["result"]
    assert a12.audit["query id"] == "combined_scenario" and r["closure_rule"] == "per_city"
    assert len(r["closed"]) == 12 and len(set(r["closed"])) == 12
    assert set(r["closed_by_city"].values()) == {3} and set(r["closed_by_city"]) == set(S.CITIES)
    by_city = SN.drop_duplicates("store_id").set_index("store_id").city
    assert by_city[r["closed"]].value_counts().to_dict() == {c: 3 for c in S.CITIES}


def test_per_city_selection_matches_the_approved_ranking(a12):
    assert a12.audit["result"]["closed"] == worst_per_city(3)


def test_stage10_question_closes_the_six_exit_candidates(a6):
    expected, _ = E.closure_candidates()
    r = a6.audit["result"]
    assert len(expected) == 6
    assert r["closure_rule"] == "stage10" and r["closed"] == expected
    assert "Stage 10 exit-candidate" in head(a6)


def test_no_silent_fallback_to_stage10(a12, a6):
    assert set(a12.audit["result"]["closed"]) != set(a6.audit["result"]["closed"])
    assert "not the Stage 10 exit-candidate plan" in head(a12)
    assert "12 closures" in head(a12)


def test_fixed_cost_saved_is_closed_stores_times_nights_times_cost(a12, a6):
    assert a12.audit["result"]["fixed_saved"] == pytest.approx(12 * NIGHTS * COST)
    assert a6.audit["result"]["fixed_saved"] == pytest.approx(6 * NIGHTS * COST)


def test_no_double_counting_of_moved_and_lost_orders(a12):
    r = a12.audit["result"]
    d = E.combined_scenario(r["closed"], 1.0, fee=False, cap=True)
    closed_orders = (d.moved + d.lost).sum()
    assert r["moved"] + r["lost"] == pytest.approx(closed_orders, abs=0.2)
    assert (d.moved >= 0).all() and (d.lost >= 0).all()
    # C = B + fixed cost saved - margin of the lost orders, city by city
    assert (d.cm_c - (d.cm_b + d.fixed_saved - d.margin_lost)).abs().max() < 0.01
    assert r["cm_c"] == pytest.approx(d.cm_c.sum(), abs=0.01)


def test_no_fee_unless_asked_so_b_equals_current(a12):
    r = a12.audit["result"]
    assert r["cm_b"] == pytest.approx(r["cm_a"])


def test_capacity_cap_is_the_default_and_receivers_are_flagged(a12):
    r = a12.audit["result"]
    d = E.combined_scenario(r["closed"], 1.0, fee=False, cap=True)
    assert r["over_capacity_capped"] == []
    assert "Capacity check" in head(a12)
    for c in d.capacity:
        for sid, busiest, proj in c:
            assert proj <= busiest + 1e-6
            assert sid in head(a12)
    # the uncapped 100% run must name the receiving stores that exceed their busiest night
    full = E.combined_scenario(r["closed"], 1.0, fee=False, cap=False)
    over = {x for c in full.over_capacity for x in c}
    kept = set(SN.store_id) - set(r["closed"])
    assert over and over <= kept
    a100 = E.ask(Q12.replace("?", " and transfer all their orders?"))
    assert "UNCONSTRAINED and NOT VERIFIED" in head(a100)
    assert all(x in head(a100) for x in over)


def test_unverified_transfer_and_no_feasibility_claim(a12):
    text = head(a12) + " ".join(a12.notes)
    assert "UNVERIFIED ASSUMPTION" in text
    assert "Not an operational feasibility check" in text


def test_other_per_city_wordings():
    for q, n in [("What if we close the worst three stores in every city?", 3),
                 ("What if we close the two weakest stores per city?", 2),
                 ("What if we close each city's two worst stores?", 2),
                 ("What if we shut the 3 lowest performing stores per city?", 3)]:
        r = E.ask(q).audit["result"]
        assert r["closure_rule"] == "per_city", q
        assert r["closed"] == worst_per_city(n), q


def test_unreadable_per_city_count_asks_instead_of_substituting():
    a = E.ask("What if we close the worst stores in each city?")
    assert a.kind == "clarify"
    assert "will not substitute the Stage 10" in a.headline


def test_network_count_ranks_across_all_cities():
    a = E.ask("What if we close the 3 worst stores?")
    s = SN[SN.week.between(9, 16)].groupby("store_id").contribution_margin.sum().sort_values()
    assert a.audit["result"]["closure_rule"] == "network"
    assert a.audit["result"]["closed"] == sorted(s.index[:3])


def test_existing_six_store_results_unchanged():
    zero = E.ask("What if we charge ₹25 and close the six least viable night stores, but transfer zero orders?").audit["result"]
    assert zero["closure_rule"] == "stage10" and zero["closed"] == E.closure_candidates()[0]
    assert zero["moved"] == 0
    assert zero["fixed_saved"] == pytest.approx(6 * NIGHTS * COST)


def test_sensitivity_rows_above_capacity_are_badged_unverified(a12):
    r = a12.audit["result"]
    plain = [re.sub(r"<[^>]+>", "", row[0]).strip() for row in a12.table2]
    for row, label in zip(a12.table2, plain):
        share = float(label.split("%")[0]) / 100
        over = {x for c in E.combined_scenario(r["closed"], share, fee=False, cap=False).over_capacity for x in c}
        assert ("UNVERIFIED" in label) == bool(over), label
        assert row[-1] == (", ".join(sorted(over)) or "none")
    assert plain[0] == "0%"
    assert all(x.endswith("UNVERIFIED") for x in plain[1:])
    note = [n for n in a12.notes if n.startswith("<b>UNVERIFIED rows")]
    assert len(note) == 1 and "hypothetical sensitivity scenarios, not validated operational capacity" in note[0]
    assert "busiest observed night" in note[0]
    assert a12.table2_label.startswith("Assumption sensitivity")
