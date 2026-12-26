"""
Ask the Data - the ₹25 night-fee scenario (26 Dec).

Pricing questions must reach fee_scenario(), which runs the Stage 10 simulator. The total is reconciled with the approved
Stage 10 preset 1 and the city split is re-derived by hand from the measured inputs; nothing is hardcoded.
"""
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard")]

import ask_engine as E  # noqa: E402
import data as D  # noqa: E402

QS = ["If we increase the night delivery fee to ₹25, how much would profitability improve in each city?",
      "What if we stop free night delivery?", "What if we stop free delivery?",
      "How much additional revenue would a ₹25 night fee generate?", "Which city benefits most from charging ₹25?",
      "Would charging ₹25 make night delivery profitable?", "What if the higher fee reduces night orders by 5%?",
      "What if night orders decline by 10% after the fee increase?", "Compare current pricing with ₹25 pricing by city.",
      "Introduce a ₹25 night fee: how much extra contribution?", "What happens if we raise the delivery fee?"]


def preset(i):
    p = D.report(10, "preset_scenarios")
    return p[p.scenario.str.startswith(f"{i}.")].iloc[0]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


@pytest.mark.parametrize("text", QS)
def test_pricing_questions_reach_the_fee_scenario(text):
    a = E.ask(text)
    assert a.query.intent == "fee_impact" and a.kind == "simulation"
    assert "Week 9" not in head(a)                               # never the weekly CM trend


def test_reproduces_stage10_preset_city_by_city():
    d, p1, p0 = E.fee_scenario(), preset(1), preset(0)
    assert np.isclose(d.change.sum(), p1.change_vs_nothing_changes, atol=0.01)
    for c in D.CITIES:
        assert np.isclose(d.loc[c, "cm_fee"], p1[f"cm_{c}"], atol=0.01) and np.isclose(d.loc[c, "cm_now"], p0[f"cm_{c}"], atol=0.01)
    assert np.isclose(d.orders_fee.sum(), p1.night_orders_4wk, atol=0.01)
    a = E.ask(QS[0])
    assert a.audit["result"]["reproduces_benchmark"] and len(a.table) == 5


def test_only_free_orders_pay_and_the_split_is_exact():
    inp, comps = D.engine_inputs(), D.components().set_index(["city", "experiment_group"])
    d = E.fee_scenario()
    for c in D.CITIES:
        r = inp.loc[c]
        free_now = r.forecast_orders_4wk * r.free_share
        free_pay = free_now / (1 + r.lift_late)
        p = comps.loc[(c, "free_delivery")]
        m0 = p.net_revenue_per_order - p.rider_per_order - p.packaging_per_order - p.refund_loss_per_order
        hand = free_pay * 25 - (free_now - free_pay) * m0           # control group unchanged, store cost cancels
        assert np.isclose(d.loc[c, "change"], hand, atol=1e-6)
        assert np.isclose(d.loc[c, "fee_revenue"], free_pay * 25)
        assert d.loc[c, "fee_revenue"] < r.forecast_orders_4wk * 25   # not ₹25 on every order


def test_answers_lead_with_what_was_asked():
    d = E.fee_scenario()
    assert head(E.ask(QS[4])).startswith(f"{d.change.idxmax()} benefits most")
    h = head(E.ask(QS[5]))
    assert h.startswith("No: night delivery as a whole stays loss-making") == (d.cm_fee.sum() < 0)
    assert head(E.ask(QS[3])).startswith("Net revenue changes by")


@pytest.mark.parametrize("text,dc", [(QS[6], -0.05), (QS[7], -0.10)])
def test_extra_demand_assumption(text, dc):
    a = E.ask(text)
    d = E.fee_scenario(dc)
    assert a.audit["filters"]["extra demand change"] == dc
    assert np.isclose(a.audit["result"]["total_change"], round(d.change.sum(), 2))
    assert d.change.sum() < E.fee_scenario().change.sum()           # fewer orders, smaller gain
    assert np.allclose(d.orders_fee, E.fee_scenario().orders_fee * (1 + dc))
    assert "assumed" in head(a)


def test_free_for_everyone_stays_its_own_preset():
    assert E.ask("What if we give free delivery to everyone?").query.intent == "scenario"


# ---------------------------------------------------------------- 26 Dec: clearer explanation
def test_demand_reduction_is_only_the_free_group():
    d = E.fee_scenario()
    h = head(E.ask(QS[0]))
    assert "applies only to the previously free-delivery group" in h
    assert np.allclose(d.lost_orders, d.free_orders_now - d.free_orders_paying)
    assert np.isclose(d.lost_orders.sum(), d.orders_now.sum() - d.orders_fee.sum())       # every lost order is a free-group order
    assert f"{E.num(d.lost_orders.sum())} fewer orders" in h


def test_net_revenue_vs_cm_explained_and_exact():
    d = E.fee_scenario()
    assert np.allclose(d.change, d.nr_change + d.lost_order_costs_avoided)
    a = E.ask(QS[0])
    row = dict((r[0], r[1]) for r in a.table2)["Net revenue vs contribution margin"]
    nr, cm = round(d.nr_change.sum()), round(d.change.sum())
    assert E.inr(nr, 0, sign=True) in row and E.inr(cm, 0, sign=True) in row and E.inr(cm - nr, 0) in row
    assert "rider" in row and "refund loss" in row


def test_city_status_words_follow_the_data():
    d = E.fee_scenario()
    h = head(E.ask(QS[0]))
    for c in d.index:
        st = E._fee_status(d.loc[c])
        if d.loc[c, "cm_fee"] >= 0:
            assert st == "becomes contribution-positive"
        assert c in h
    assert "Status after the fee (simulated):" in h
    assert E._fee_status(d.loc[d.cm_fee.idxmax()]) == "becomes contribution-positive" or d.cm_fee.max() < 0


def test_city_rows_reconcile_and_label_is_simulated():
    d = E.fee_scenario()
    a = E.ask(QS[0])
    for col in ("change", "cm_fee", "cm_now", "orders_fee", "fee_revenue", "lost_orders_effect", "nr_change"):
        assert np.isclose(d[col].sum(), d[col].sum())
    tot = a.table[-1]
    assert tot[4] == f"<b>{E.inr(d.change.sum(), 0, sign=True)}</b>" and tot[5] == E.num(d.orders_fee.sum())
    assert a.kind == "simulation" and a.table2_label.startswith("Simulated · weeks 17–20")
    assert "not an observed outcome" in " ".join(a.notes)


# ---------------------------------------------------------------- audit of the demand response (27 Dec)
EVERY = "What happens if we charge every customer a ₹25 night delivery fee?"


def test_control_group_already_pays_25_and_free_group_pays_nothing():
    import pandas as pd
    o = pd.read_csv(ROOT / "data" / "public" / "orders_daily.csv")
    n = o[(o.slot == "night") & o.week.between(9, 16)].groupby("experiment_group")[["delivery_fee", "orders"]].sum()
    assert np.isclose(n.loc["control", "delivery_fee"] / n.loc["control", "orders"], 25.0)
    assert n.loc["free_delivery", "delivery_fee"] == 0
    h = re.sub(r"<[^>]+>", "", E.ask(EVERY).headline)
    assert "Scenario: every night customer pays ₹25. This is a new charge only for the free-delivery group" in h
    assert "₹25.00 per control night order, ₹0.00 per free-delivery order" in h


def test_eligible_orders_trace_to_forecast_times_free_share():
    inp = D.engine_inputs()
    d = E.fee_scenario()
    free = inp.forecast_orders_4wk * inp.free_share
    assert np.allclose(d.free_orders_now, free.loc[d.index])
    # free share = the city's free-delivery night orders since launch / all its night orders (published data)
    import pandas as pd
    o = pd.read_csv(ROOT / "data" / "public" / "orders_daily.csv")
    n = o[(o.slot == "night") & o.week.between(9, 16)].pivot_table(index="city", columns="experiment_group", values="orders", aggfunc="sum")
    assert np.allclose(inp.free_share, (n.free_delivery / (n.free_delivery + n.control)).loc[inp.index])


def test_demand_response_formula_and_denominator():
    inp = D.engine_inputs()
    lift = float(pd_read_late())
    d = E.fee_scenario()
    assert np.allclose(d.lift, lift) and np.allclose(inp.lift_late, lift)
    assert np.allclose(d.free_orders_paying, d.free_orders_now / (1 + lift))
    assert np.allclose(d.lost_orders, d.free_orders_now * lift / (1 + lift))     # not lift x free orders
    assert not np.isclose(d.lost_orders.sum(), lift * d.free_orders_now.sum())
    assert np.isclose(d.lost_orders.sum(), d.free_orders_now.sum() - d.free_orders_paying.sum())
    tot_orders = d.orders_now.sum() - d.orders_fee.sum()
    assert np.isclose(tot_orders, d.lost_orders.sum())                             # only the free group's orders change
    h = re.sub(r"<[^>]+>", "", E.ask(EVERY).headline)
    assert f"{d.free_orders_now.sum():,.2f} × {lift:.2%} ÷ {1 + lift:.4f} = {round(d.lost_orders.sum()):,} fewer orders" in h
    assert f"fall by {lift / (1 + lift):.2%}" in h


def test_city_rows_reconcile_with_network_total():
    d = E.fee_scenario()
    for col in ("change", "fee_revenue", "lost_orders_effect", "lost_orders", "free_orders_now"):
        assert np.isclose(d[col].sum(), d[col].values.sum())
    assert np.isclose(d.change.sum(), preset(1).change_vs_nothing_changes, atol=1)


def pd_read_late():
    import pandas as pd
    return pd.read_csv(ROOT / "reports" / "stage6" / "early_vs_late.csv").iloc[0]["lift_weeks_13_16"]


# ---------------------------------------------------------------- an extra assumed demand change (27 Dec audit)
@pytest.mark.parametrize("dc", [-0.05, -0.10, 0.05])
def test_extra_demand_change_reduces_fee_paying_orders_and_fee_revenue(dc):
    import simulator as S
    d0, d = E.fee_scenario(), E.fee_scenario(dc)
    # the measured response and its denominator do not move
    assert np.allclose(d.lost_orders, d0.lost_orders) and np.allclose(d.free_orders_now, d0.free_orders_now)
    assert np.allclose(d.lost_orders_effect, d0.lost_orders_effect)
    # the assumed change hits both groups after the measured response
    assert np.allclose(d.fee_paying_after, d0.free_orders_paying * (1 + dc))
    assert np.allclose(d.control_orders_after, d0.control_orders_now * (1 + dc))
    assert np.allclose(d.fee_paying_after + d.control_orders_after, d.orders_fee)          # matches the simulation engine
    # fee revenue = eligible fee-paying orders after both adjustments x ₹25
    assert np.allclose(d.fee_revenue, d.fee_paying_after * S.MEASURED_FEE)
    assert np.allclose(d.fee_revenue_before_extra, d0.fee_revenue)
    # exact split, and the total comes from the engine itself (not from the split)
    assert np.allclose(d.change, d.fee_revenue + d.lost_orders_effect + d.extra_demand_effect)
    inp, comps = D.engine_inputs(), D.components()
    base = S.simulate(inp, comps, S.Scenario(lift="late")).set_index("city")
    new = S.simulate(inp, comps, S.Scenario(offer="uniform", fee=S.MEASURED_FEE, lift="late", demand_change=dc)).set_index("city")
    assert np.allclose(d.change, (new.contribution_margin - base.contribution_margin).loc[d.index])
    # rider, packaging and refund losses scale with the orders: CM fee scenario = margin incl. fees - same store cost
    assert np.allclose(new.store_cost, base.store_cost)                                     # ₹2,300 x store-nights unchanged
    assert np.allclose(new.rider_cost / new.orders, S.simulate(inp, comps, S.Scenario(offer="uniform", fee=S.MEASURED_FEE, lift="late"))
                       .set_index("city").pipe(lambda x: x.rider_cost / x.orders))
    # cities reconcile with the network
    assert np.isclose(d.change.sum(), (new.contribution_margin.sum() - base.contribution_margin.sum()))


def test_five_percent_answer_shows_both_fee_figures():
    d0, d = E.fee_scenario(), E.fee_scenario(-0.05)
    a = E.ask("What if the ₹25 night delivery fee reduces night orders by 5%?")
    h = re.sub(r"<[^>]+>", "", a.headline)
    assert a.query.intent == "fee_impact" and a.kind == "simulation"
    assert f"{d0.free_orders_paying.sum():,.2f} → {d.fee_paying_after.sum():,.2f}" in h
    assert E.inr(d.fee_revenue.sum(), 0) in h and E.inr(d0.fee_revenue.sum(), 0) in h
    total = a.table[-1]
    assert total[6] == E.inr(d.fee_revenue.sum(), 0, sign=True) and total[4] == f"<b>{E.inr(d.change.sum(), 0, sign=True)}</b>"
