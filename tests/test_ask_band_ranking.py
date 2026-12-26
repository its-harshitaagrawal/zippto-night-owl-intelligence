"""
Ask the Data - hour-band rankings use the measure the question asks for (26 Dec).

Winners are recomputed in pandas from the published hourly file, reconciled with the query planner and the private model.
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
import ask_sql as SQ  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
H = pd.read_csv(ROOT / "data" / "public" / "orders_hourly.csv")
H = H[H.week.between(9, 16)]
LABEL = {k: v for k, v in E.BAND_LABEL.items()}


def bands():
    h = H.assign(band=pd.cut(H.hour, [0, 2, 4, 11, 17, 24], right=False,
                             labels=[LABEL[k] for k in ("00-02", "02-04", "04-11", "11-17", "17-24")]))
    g = h.groupby("band", observed=True).agg(orders=("orders", "sum"), cm_total=("contribution_margin", "sum"),
                                             net_revenue=("net_revenue", "sum"), gmv=("gmv", "sum"))
    g["cm_per_order"] = g.cm_total / g.orders
    g["aov"] = g.gmv / g.orders
    return g


CASES = [  # question, measures in order, lowest first?
    ("Which operating hour band generates the highest total contribution, and which generates the highest contribution per order?",
     ["cm_total", "cm_per_order"], False),
    ("Which hour band has the most orders?", ["orders"], False),
    ("Which hour band has the highest total contribution?", ["cm_total"], False),
    ("Which hour band has the highest contribution per order?", ["cm_per_order"], False),
    ("Which hour band has the worst contribution per order?", ["cm_per_order"], True),
    ("Which hour band generates the largest total loss?", ["cm_total"], True),
    ("Which hour band is best for profitability?", ["cm_total", "cm_per_order"], False),
    ("Which hour band has the highest revenue?", ["net_revenue"], False),
    ("Which hour band has the highest average order value?", ["aov"], False),
]


@pytest.mark.parametrize("text,measures,low", CASES)
def test_each_question_ranks_by_its_own_measure(text, measures, low):
    a = E.ask(text)
    g = bands()
    assert a.query.intent == "band_ranking" and a.kind == "observed"
    assert a.audit["result"]["metrics"] == measures
    for m in measures:
        exp = g[m].idxmin() if low else g[m].idxmax()
        assert a.audit["result"]["winners"][m] == exp, (text, m)
        assert exp in re.sub(r"<[^>]+>", "", a.headline)
    if measures != ["orders"]:
        assert not re.sub(r"<[^>]+>", "", a.headline).lower().startswith("highest delivered orders")


def test_the_two_winners_of_the_main_question():
    a = E.ask(CASES[0][0])
    g = bands()
    w = a.audit["result"]["winners"]
    assert w["cm_total"] == g.cm_total.idxmax() and w["cm_per_order"] == g.cm_per_order.idxmax() and w["cm_total"] != w["cm_per_order"]
    assert a.header[:4] == ["Hour band (IST)", "Delivered orders", "Total contribution margin", "Contribution margin per order"]
    assert len(a.table) == 5


def test_table_values_and_planner_agree():
    d = SQ.run(E.BAND_SQL.format(where="week between 9 and 16")).set_index("band")
    g = bands()
    for m in ("orders", "cm_total", "cm_per_order", "net_revenue", "aov"):
        assert np.allclose(d.loc[g.index, m].astype(float), g[m].astype(float)), m
    for m in ("orders", "cm_total", "cm_per_order", "net_revenue", "aov"):
        p = SQ.Plan(metrics=[m], dim="band")
        SQ._choose_table(p)
        r = SQ.run(SQ.to_sql(p))
        r = r.set_index(r.columns[0])[m]
        assert np.allclose(r.loc[g.index].astype(float), g[m].astype(float)), m


def test_largest_loss_is_worded_as_a_loss():
    h = re.sub(r"<[^>]+>", "", E.ask("Which hour band generates the largest total loss?").headline)
    assert h.startswith("Largest total loss: ")


def test_other_band_metrics_still_go_to_the_planner():
    assert E.ask("Which band has the highest refund rate?").query.intent == "generic_query"
    assert E.parse("Compare the hour bands").intent == "hour_band"


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_private_model_agrees():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select case when ist_hour < 2 then '00:00–02:00' when ist_hour < 4 then '02:00–04:00' when ist_hour < 11 then '04:00–11:00'
                                   when ist_hour < 17 then '11:00–17:00' else '17:00–24:00' end band,
                              count(*) n, sum(contribution_margin) cm, sum(net_revenue) nr, avg(gmv) aov
                       from fact_orders where week between 9 and 16 group by 1""").df().set_index("band")
    con.close()
    g = bands()
    assert np.allclose(o.n.loc[g.index], g.orders) and np.allclose(o.cm.loc[g.index], g.cm_total, atol=0.05)
    assert np.allclose(o.nr.loc[g.index], g.net_revenue, atol=0.05) and np.allclose(o.aov.loc[g.index], g.aov, atol=1e-4)
