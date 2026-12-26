"""
Ask the Data - store-level order-growth simulation (store_growth_sim, 27 Dec).

"If every store increases its night orders by 10%, which stores would become profitable, and what would the total improvement
in night contribution margin be?" Everything is recomputed here from the published store-night file (and the private model
where present). The expected answer is never typed in.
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

DB = ROOT / "data" / "model" / "night_owl.duckdb"
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
SN = SN[SN.week.between(9, 16)]
Q = ("If every store increases its night orders by 10%, which stores would become profitable, and what would the total "
     "improvement in night contribution margin be?")


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def expected(growth=0.10):
    """Independent pandas version of the simulation, store by store and from the store-night records."""
    g = SN.groupby(["store_id", "city"]).agg(nights=("orders", "size"), orders=("orders", "sum"), cm=("contribution_margin", "sum"),
                                             cost=("store_night_cost", "sum"), refund=("refund_margin_loss", "sum")).reset_index()
    g["m"] = (g.cm + g.cost) / g.orders                          # refund-adjusted margin before the fixed cost
    g["cur"] = g.orders / g.nights
    g["sim"] = g.cur * (1 + growth)
    g["fixed"] = g.cost / g.nights
    g["cur_cm"] = g.cur * g.m - g.fixed
    g["sim_cm"] = g.sim * g.m - g.fixed
    g["be"] = g.fixed / g.m
    rec = SN.assign(sim_cm=SN.orders * (1 + growth) * ((SN.contribution_margin + SN.store_night_cost) / SN.orders) - SN.store_night_cost)
    return g.set_index("store_id"), rec


def test_routes_to_the_simulation_not_the_historical_table():
    a = E.ask(Q)
    assert a.query.intent == "store_growth_sim" and a.kind == "simulation"
    assert a.audit["query id"] == "store_growth_sim" and a.audit["filters"]["order growth (simulated)"] == "+10%"
    assert a.audit["function"].startswith("STORE_GROWTH_SQL") and "STORE_RANKING_SQL" not in a.audit["function"]
    assert a.audit["validation"].startswith("tests/test_store_growth_sim.py")
    assert "* (1 + 0.1)" in a.audit["sql"] and "from store_nights" in a.audit["sql"]          # the growth runs inside the query
    assert a.audit["sql"] != E.store_break_even_table()[1]
    assert a.header == ["Store", "City", "Current orders/night", "Simulated orders/night", "Break-even orders", "Current CM/store-night",
                        "Simulated CM/store-night", "Incremental CM/store-night", "Newly profitable?"]
    assert len(a.table) == 16


def test_exactly_ten_percent_more_orders():
    d, _ = E.store_growth_sim(0.10)
    assert np.allclose(d.sim_orders_per_night, d.cur_orders_per_night * 1.10)


def test_fixed_cost_stays_2300():
    d, _ = E.store_growth_sim(0.10)
    assert np.allclose(d.fixed_cost_per_night, 2300.0) and (SN.store_night_cost == 2300).all()


def test_margin_per_order_unchanged_and_refund_counted_once():
    d, _ = E.store_growth_sim(0.10)
    e, _ = expected()
    m = d.set_index("store_id").margin_per_order
    assert np.allclose(m, e.loc[m.index, "m"])
    # the stored CM already subtracts 22% of refunds: NR - rider - packaging - store cost - refund loss = CM
    assert np.allclose(SN.net_revenue - SN.rider_cost - SN.packaging_cost - SN.store_night_cost - SN.refund_margin_loss,
                       SN.contribution_margin)
    official = (e.cm + e.cost + e.refund) / e.orders                 # refund added back = official margin, NOT used
    assert (m < official.loc[m.index]).all()
    assert np.allclose(m, ((SN.net_revenue - SN.rider_cost - SN.packaging_cost - SN.refund_margin_loss).groupby(SN.store_id).sum()
                           / SN.groupby("store_id").orders.sum()).loc[m.index])


def test_incremental_cm_is_extra_orders_times_margin():
    d, _ = E.store_growth_sim(0.10)
    extra = d.sim_orders_per_night - d.cur_orders_per_night
    assert np.allclose(d.inc_cm_per_night, extra * d.margin_per_order)
    assert np.allclose(d.inc_cm_total, 0.10 * d.orders * d.margin_per_order)


def test_network_totals_reconcile():
    d, _ = E.store_growth_sim(0.10)
    e, rec = expected()
    assert np.isclose(d.cur_cm_total.sum(), SN.contribution_margin.sum())                # current = store-night records
    assert np.isclose(d.sim_cm_total.sum(), rec.sim_cm.sum())                            # simulated = store-night records
    assert np.allclose(d.set_index("store_id").cur_cm_total, e.cm.loc[d.store_id])
    # per-store averages x nights = per-store totals
    assert np.allclose(d.cur_cm_per_night * d.store_nights, d.cur_cm_total)
    assert np.allclose(d.sim_cm_per_night * d.store_nights, d.sim_cm_total)
    a = E.ask(Q)
    r = a.audit["result"]
    assert np.isclose(r["incremental"], round(rec.sim_cm.sum() - SN.contribution_margin.sum(), 2))
    assert np.isclose(r["incremental"], r["simulated_cm"] - r["current_cm"], atol=0.01)
    # benchmark from the brief: about ₹1.35 lakh over 56 nights (10% of the network margin before store cost)
    assert 1.30e5 < r["incremental"] < 1.40e5


def test_break_even_status():
    d, _ = E.store_growth_sim(0.10)
    e, _ = expected()
    x = d.set_index("store_id")
    assert ((x.sim_cm_per_night > 0) == (x.sim_orders_per_night > e.loc[x.index, "be"])).all()
    assert ((x.cur_cm_per_night > 0) == (x.cur_orders_per_night > e.loc[x.index, "be"])).all()
    newly = sorted(e.index[(e.sim_cm > 0) & (e.cur_cm <= 0)])
    a = E.ask(Q)
    assert sorted(a.audit["result"]["newly_profitable"]) == newly
    assert a.audit["result"]["profitable_before"] == int((e.cur_cm > 0).sum())
    assert a.audit["result"]["profitable_after"] == int((e.sim_cm > 0).sum())
    rows = {r[0]: r for r in a.table}
    for s_ in e.index:
        assert (rows[s_][8] == "Yes") == (s_ in newly)
    for s_ in newly:
        assert s_ in head(a)


def test_other_growth_rates_scale():
    d0, _ = E.store_growth_sim(0.0)
    d2, _ = E.store_growth_sim(0.20)
    assert np.allclose(d0.sim_cm_total, d0.cur_cm_total)
    e2, _ = expected(0.20)
    assert np.isclose(d2.sim_cm_total.sum() - d2.cur_cm_total.sum(), 0.20 * (e2.cm + e2.cost).sum())


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_agrees_with_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select store_id, count(*) n, sum(contribution_margin + store_night_cost) m
                       from fact_orders where is_night and week between 9 and 16 group by 1""").df().set_index("store_id")
    s = con.execute("""select store_id, count(*) nights, sum(store_night_cost) cost from fact_store_nights
                       where week between 9 and 16 group by 1""").df().set_index("store_id")
    con.close()
    d, _ = E.store_growth_sim(0.10)
    x = d.set_index("store_id")
    sim = o.n * 1.10 / s.nights * (o.m / o.n) - s.cost / s.nights
    assert np.allclose(x.sim_cm_per_night, sim.loc[x.index])
    assert np.isclose((0.10 * o.m).sum(), d.inc_cm_total.sum())
