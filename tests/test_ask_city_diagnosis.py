"""
Ask the Data - city-level night diagnosis, and distinct routes for city / store / store-night questions.

The diagnosis numbers come from CITY_DIAGNOSIS_SQL on the published store-night table; here they are reconciled with the
query planner, the verified Stage 4/5 city answer and independent SQL on the private model. No ranking is hardcoded.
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
Q_DIAG = "Which city has the worst night-time contribution margin, and what is causing it?"
ROUTES = [
    (Q_DIAG, "city_diagnosis"),
    ("Which city has the worst night contribution margin?", "worst_city"),
    ("Which city has the largest total night loss?", "worst_city"),
    ("Which individual store-night lost the most money?", "extreme_nights"),
    ("Which store has the worst average night contribution margin?", "store_ranking"),
    ("Which city has the lowest night order density?", "generic_query"),
    ("Which city has the highest allocated store cost per order?", "generic_query"),
]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def diag():
    return SQ.run(E.CITY_DIAGNOSIS_SQL.format(where="week between 9 and 16")).set_index("city")


@pytest.mark.parametrize("text,intent", ROUTES)
def test_each_question_has_its_own_route(text, intent):
    assert E.ask(text).query.intent == intent


def test_no_city_question_lands_on_a_single_store_night():
    for text, _ in ROUTES[:3] + ROUTES[5:]:
        assert E.ask(text).query.intent != "extreme_nights", text


def test_diagnosis_ranks_from_data_and_separates_total_loss():
    d = diag()
    a = E.ask(Q_DIAG)
    r = a.audit["result"]
    assert r["worst_per_order"] == d.cm_per_order.idxmin() and r["largest_total_loss"] == d.cm_total.idxmin()
    assert list(d.index) == list(d.sort_values("cm_per_order").index)
    h = head(a)
    assert h.startswith(f"Worst-performing city: {r['worst_per_order']}") and r["largest_total_loss"] in h
    assert a.audit["sql"].startswith("select city") and "from store_nights" in a.audit["sql"]


def test_diagnosis_matches_planner_and_stage5():
    d = diag()
    for metric in ("cm_per_order", "cm_official_per_order", "cm_total", "orders_per_store_night", "store_cost_per_order",
                   "rider_per_order", "losing_share"):
        p = SQ.Plan(metrics=[metric], dim="city", filters={"slot": "night"})
        SQ._choose_table(p)
        pl = SQ.run(SQ.to_sql(p)).set_index("city")[metric]
        assert np.allclose(pl.loc[d.index], d[metric]), metric
    s5 = pd.read_csv(ROOT / "reports" / "stage5" / "answer_table.csv")
    assert "Hyderabad" in " ".join(map(str, s5.values.ravel()))     # Stage 5 Q7 named Hyderabad (worst CM per night order)
    assert d.cm_per_order.idxmin() == "Hyderabad"


def test_gap_split_adds_up_exactly():
    a = E.ask(Q_DIAG)
    d, w = diag(), a.audit["result"]["worst_per_order"]
    o = d.drop(w)
    gap = d.loc[w, "cm_per_order"] - o.cm_total.sum() / o.night_orders.sum()
    assert np.isclose(a.audit["result"]["gap"], gap, atol=1e-4)
    assert a.audit["result"]["main_factor"].startswith("Allocated store cost")


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_private_model_agrees():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""select city, count(*) n, sum(contribution_margin) cm, avg(contribution_margin) cmpo, avg(cm_before_refunds) off,
                              avg(store_night_cost) sc, avg(rider_cost) rider, avg(refund_margin_loss) refund
                       from fact_orders where is_night and week between 9 and 16 group by 1""").df().set_index("city")
    sn = con.execute("""select s.city, avg(s.delivered_night_orders) dens,
                               sum(case when x.cm < 0 then 1 else 0 end) losing
                        from fact_store_nights s join (select store_id, ist_date, sum(contribution_margin) cm from fact_orders
                                                       where is_night group by 1, 2) x
                          on x.store_id = s.store_id and x.ist_date = s.night_date group by 1""").df().set_index("city")
    con.close()
    d = diag()
    assert np.allclose(d.night_orders, o.n.loc[d.index]) and np.allclose(d.cm_total, o.cm.loc[d.index])
    for a, b in [("cm_per_order", "cmpo"), ("cm_official_per_order", "off"), ("store_cost_per_order", "sc"), ("rider_per_order", "rider"),
                 ("refund_per_order", "refund")]:
        assert np.allclose(d[a], o[b].loc[d.index]), a
    assert np.allclose(d.orders_per_store_night, sn.dens.loc[d.index]) and np.allclose(d.losing_nights, sn.losing.loc[d.index])
