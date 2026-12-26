"""
Ask the Data - refund impact (night vs day) and store-level break-even (26 Dec).

Both are recomputed here from the published files and from the private model; rankings are never hardcoded.
"""
import math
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
DAILY = pd.read_csv(ROOT / "data" / "public" / "orders_daily.csv")
DAILY = DAILY[DAILY.week.between(9, 16)]
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
SN = SN[SN.week.between(9, 16)]
RQ = "Are night-time refunds higher than daytime refunds, and how much do they actually reduce contribution margin?"


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def slot_tot():
    g = DAILY.groupby("slot")[["orders", "gmv", "refund_amount", "refund_margin_loss", "cm_before_refunds", "contribution_margin"]].sum()
    g["rate"] = g.refund_amount / g.gmv
    g["off"] = g.cm_before_refunds / g.orders
    g["adj"] = g.contribution_margin / g.orders
    g["imp"] = -g.refund_margin_loss / g.orders
    return g


# ---------------------------------------------------------------- refunds
def test_refund_table_matches_independent_calculation():
    a = E.ask(RQ)
    g = slot_tot()
    assert a.query.intent == "refund_impact"
    t = {r[0].split(" ·")[0]: r[1:] for r in a.table}
    for i, s in enumerate(("night", "day")):
        assert t["Refund rate (refunded ÷ GMV)"][i] == E.pct(g.loc[s, "rate"], 2)
        assert t["Official CM per order (before refund adjustment)"][i] == E.inr(g.loc[s, "off"], 2)
        assert t["Refund-adjusted CM per order"][i] == E.inr(g.loc[s, "adj"], 2)
        assert t["Refund impact per order (22% of refunds)"][i] == E.inr(g.loc[s, "imp"], 2)
        assert t["Total refund-related CM impact"][i] == E.inr(-g.loc[s, "refund_margin_loss"])
        assert np.isclose(g.loc[s, "adj"] - g.loc[s, "off"], g.loc[s, "imp"])                 # impact = adjusted - official
        assert np.isclose(g.loc[s, "refund_margin_loss"], 0.22 * g.loc[s, "refund_amount"], rtol=1e-6)   # approved 22%


def test_night_benchmarks_and_explanation():
    a = E.ask(RQ)
    g = slot_tot()
    assert E.inr(g.loc["night", "off"], 2) == "−₹21.52" and E.inr(g.loc["night", "adj"], 2) == "−₹24.36"
    assert E.inr(g.loc["night", "imp"], 2) == "−₹2.84"
    h = head(a)
    share = (g.loc["night", "imp"] - g.loc["day", "imp"]) / (g.loc["night", "adj"] - g.loc["day", "adj"])
    assert np.isclose(a.audit["result"]["refund_share_of_gap"], round(share, 6))
    assert ("does not mean a larger total impact" in h) == (g.loc["night", "refund_margin_loss"] < g.loc["day", "refund_margin_loss"])
    assert h.startswith("Yes, night refunds are higher") == (g.loc["night", "rate"] > g.loc["day", "rate"])


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_refunds_agree_with_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select slot, count(*) n, sum(refund_amount) r, sum(gmv) g, avg(cm_before_refunds) off, avg(contribution_margin) adj,
                              sum(refund_margin_loss) loss from fact_orders where week between 9 and 16 group by 1""").df().set_index("slot")
    con.close()
    g = slot_tot()
    for s in ("night", "day"):
        assert o.loc[s, "n"] == g.loc[s, "orders"] and np.isclose(o.loc[s, "r"] / o.loc[s, "g"], g.loc[s, "rate"])
        assert np.isclose(o.loc[s, "off"], g.loc[s, "off"]) and np.isclose(o.loc[s, "adj"], g.loc[s, "adj"])
        assert np.isclose(o.loc[s, "loss"], g.loc[s, "refund_margin_loss"], atol=0.05)


# ---------------------------------------------------------------- store break-even
def be_table():
    g = SN.groupby(["store_id", "city"]).agg(orders=("orders", "sum"), nights=("orders", "size"), cm=("contribution_margin", "sum"),
                                             cost=("store_night_cost", "sum")).reset_index()
    g["m"] = (g.cm + g.cost) / g.orders                                  # margin per order before the fixed cost
    g["avg"] = g.orders / g.nights
    g["be"] = 2300 / g.m
    g["achieved"] = g.avg / g.be
    return g.sort_values(["achieved", "store_id"], ascending=[False, True]).reset_index(drop=True)


PHRASES = ["How many night orders would each store need to break even, and which stores are closest to reaching that target?",
           "How many orders does each store need to break even?", "Which stores are closest to break-even?",
           "Which stores are furthest from break-even?", "How many additional orders does SGUR00 need?",
           "What percentage of break-even is each store achieving?", "Can any store break even at its current order volume?"]
GROWTH_Q = "Which stores can become profitable with a 10% increase in orders?"


@pytest.mark.parametrize("text", PHRASES)
def test_break_even_questions_get_the_break_even_analysis(text):
    a = E.ask(text)
    assert a.query.intent == "store_break_even" and len(a.table) == 16
    assert a.header == ["Rank by order gap", "Rank by % achieved", "Store", "City", "Actual orders/night", "Break-even orders/night",
                        "Order gap", "Break-even achieved", "Margin/order before store cost"]


def test_ranking_and_values_from_the_data():
    a = E.ask(PHRASES[0])
    g = be_table()                                                        # sorted by share achieved
    g["gap"] = g.be - g.avg
    by_gap = g.sort_values(["gap", "store_id"]).reset_index(drop=True)
    assert len(a.table) == 16 and [r[2] for r in a.table] == list(by_gap.store_id)      # table sorted by the exact gap, ascending
    gaps = [float(r[6]) for r in a.table]
    assert gaps == sorted(gaps) and gaps[0] == min(gaps) and gaps[-1] == max(gaps)
    assert [r[0] for r in a.table] == list(range(1, 17))                                # rank by gap = row order
    pct_rank = {s_: i + 1 for i, s_ in enumerate(g.store_id)}
    assert all(r[1] == pct_rank[r[2]] for r in a.table)                                 # rank by % achieved, separate
    res = a.audit["result"]
    assert res["closest_by_gap"] == list(by_gap.store_id[:3]) and res["furthest_by_gap"] == list(by_gap.store_id[::-1][:3])
    assert res["closest_by_pct"] == list(g.store_id[:3]) and res["furthest_by_pct"] == list(g.store_id[::-1][:3])
    assert np.isclose(res["combined_gap"], round(by_gap.gap.sum(), 4))                  # from unrounded values
    for r, (_, x) in zip(a.table, by_gap.iterrows()):
        assert r[4] == f"{x.avg:.1f}" and r[5] == f"{x.be:.2f} (→ {math.ceil(x.be)})" and r[7] == E.pct(x.achieved, 1)
        assert r[6] == f"{x.gap:+.2f}"
        assert np.isclose(res["break_even"][x.store_id], round(x.be, 4))
    h = head(a)
    for s_ in by_gap.store_id[:3]:
        assert s_ in h.split("By share of break-even achieved")[0].split("furthest")[0]
    assert (g.m > 0).all()                                                # so break-even exists for every store
    assert "₹2,300 fixed cost ÷ margin per order before that cost" in head(a)
    assert all(2300 == c for c in (SN.store_night_cost.unique()))          # the fixed cost sheet value is used


def test_not_the_worst_store_ranking():
    a = E.ask(PHRASES[0])
    loss_rank = list(SN.groupby("store_id").contribution_margin.sum().sort_values().index[:3])
    assert [r[2] for r in a.table[:3]] != loss_rank and "largest total night contribution losses" not in head(a)


def test_single_store_and_simulation_and_current_volume():
    g = be_table().set_index("store_id")
    h = head(E.ask(PHRASES[4]))
    x = g.loc["SGUR00"]
    assert h.startswith("SGUR00 (Gurugram) averages") and f"{math.ceil(x.be)} whole orders" in h
    assert f"about {math.ceil(x.be - x.avg)} more orders a night" in h
    s = E.ask(GROWTH_Q)
    ok = [i for i, r in g.iterrows() if r.avg * 1.1 >= r.be]
    assert s.kind == "simulation" and s.query.intent == "store_growth_sim" and len(s.table) == 16
    assert (f"{len(ok)} store" in head(s)) if ok else ("no store would become profitable" in head(s))
    c = head(E.ask(PHRASES[6]))
    assert c.startswith("No: no store is at break-even") == bool((g.achieved < 1).all())


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_break_even_agrees_with_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select store_id, count(*) n, sum(contribution_margin + store_night_cost) m, count(distinct ist_date) nights
                       from fact_orders where is_night and week between 9 and 16 group by 1""").df().set_index("store_id")
    con.close()
    g = be_table().set_index("store_id")
    assert np.allclose(o.m.loc[g.index] / o.n.loc[g.index], g.m) and np.allclose(o.n.loc[g.index] / 56, g.avg)
