"""
Ask the Data / simulator - a fee other than ₹25 for the previously free-delivery group only (27 Dec).

"What would happen if we charged previously free night-delivery customers ₹15 instead of ₹25?" must change only the free
group's fee (₹0 → ₹15). The control group keeps paying ₹25 with unchanged orders. ₹25 is measured; any other fee uses
the straight-line interpolation, labelled as an assumption. Nothing is typed in: values come from the simulator, the
Stage 10 presets and the engine inputs.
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

Q = "What would happen if we charged previously free night-delivery customers ₹15 instead of ₹25?"
PRESETS = pd.read_csv(ROOT / "reports" / "stage10" / "preset_scenarios.csv").set_index("scenario")
P1 = PRESETS.loc[[i for i in PRESETS.index if i.startswith("1.")][0]]
INPUTS, COMPS = E.D.engine_inputs(), E.D.components()


def sim(inputs=INPUTS, **kw):
    return S.simulate(inputs, COMPS, S.Scenario(lift="late", **kw)).set_index("city")


@pytest.mark.parametrize("fee", [0.0, 5.0, 15.0, 20.0, 25.0])
def test_control_group_fee_and_orders_unchanged(fee):
    # with only the control group present, changing the free group's fee must change nothing at all
    only_control = INPUTS.copy()
    only_control["free_share"] = 0.0
    now = sim(only_control)
    new = sim(only_control, offer="free_group", fee=fee)
    for col in ("orders", "net_revenue", "rider_cost", "packaging_cost", "refund_loss", "contribution_margin"):
        assert np.allclose(now[col], new[col]), col
    if fee < 25:                       # the everyone-pays version does change the control group: the two scopes differ
        assert not np.allclose(now.contribution_margin, sim(only_control, offer="uniform", fee=fee).contribution_margin)


@pytest.mark.parametrize("fee", [0.0, 15.0, 25.0])
def test_free_group_fee_revenue_is_fee_times_its_orders(fee):
    now, new = sim(), sim(offer="free_group", fee=fee)
    free_now = INPUTS.forecast_orders_4wk * INPUTS.free_share
    free_new = free_now + (free_now / (1 + INPUTS.lift_late) - free_now) * fee / 25
    goods = COMPS.set_index(["city", "experiment_group"]).net_revenue_per_order
    for c in INPUTS.index:
        nr_free_now = free_now[c] * goods[(c, "free_delivery")]
        nr_free_new = free_new[c] * (goods[(c, "free_delivery")] + fee)
        assert abs((new.loc[c, "net_revenue"] - now.loc[c, "net_revenue"]) - (nr_free_new - nr_free_now)) < 1e-6


def test_at_25_matches_the_measured_benchmark():
    b = sim(offer="free_group", fee=25.0)
    assert abs(b.contribution_margin.sum() - P1.night_cm_4wk) < 1e-6
    assert np.allclose(b.contribution_margin, sim(offer="uniform", fee=25.0).contribution_margin)


def test_answer_scope_and_numbers():
    a = E.ask(Q)
    r = a.audit["result"]
    exp = sim(offer="free_group", fee=15.0)
    base = sim()
    assert a.audit["query id"] == "fee_other" and "offer='free_group'" in a.audit["function"]
    assert a.audit["filters"]["control group fee"] == "₹25 (unchanged)"
    assert abs(r["cm_fee"] - exp.contribution_margin.sum()) < 0.01 and abs(r["cm_current"] - base.contribution_margin.sum()) < 0.01
    assert abs(r["cm_fee25_free_group"] - P1.night_cm_4wk) < 0.01
    assert abs(r["orders_fee"] - exp.orders.sum()) < 0.01
    for c in E.D.CITIES:
        assert abs(r["by_city"][c] - exp.loc[c, "contribution_margin"]) < 0.01
    assert abs(sum(r["by_city"].values()) - r["cm_fee"]) < 0.05
    assert r["cm_current"] < r["cm_fee"] < r["cm_fee25_free_group"]


def test_answer_labels_measured_and_assumed():
    a = E.ask(Q)
    h = re.sub(r"<[^>]+>", "", a.headline)
    assert "keep paying ₹25" in h and "not a measured result" in h
    labels = [r[0] for r in a.table2]
    assert any("MEASURED" in x for x in labels) and any("ASSUMPTION" in x for x in labels)
    ctrl = [r for r in a.table2 if r[0].startswith("Control")][0]
    assert "unchanged" in ctrl[1] and "unchanged" in ctrl[2]


def test_everyone_scope_only_when_asked():
    a = E.ask("What if everyone, including customers already paying, pays ₹15?")
    assert "offer='uniform'" in a.audit["function"] and a.audit["filters"]["control group fee"] == "₹15"
