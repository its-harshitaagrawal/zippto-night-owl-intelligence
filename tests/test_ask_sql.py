"""
Ask the Data - semantic layer, SQL planner, what-ifs and the question bank.

1. Every catalogue metric, in several scopes, equals an independent SQL query on the PRIVATE model
   (skipped where data/model is absent, e.g. a public clone).
2. The approved benchmark figures come out of the planner (recalculated, never hardcoded in the engine).
3. SQL safety: read-only, schema-checked, no private table reachable, literals whitelisted.
4. What-if levers match the simulator run by hand.
5. The question bank (tests/ask_bank.py): every question is answered correctly, asks, or declines as expected,
   and every planner answer equals an independent pandas calculation on the published CSVs.
"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "dashboard"), str(ROOT / "tests")]

import ask_bank as B  # noqa: E402
import ask_engine as E  # noqa: E402
import ask_sql as SQ  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
private = pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")

ORDER_SQL = {  # written from fact_orders' own columns, independently of the catalogue
    "orders": "count(*)", "gmv": "sum(gmv)", "net_gmv": "sum(net_gmv)", "net_revenue": "sum(net_revenue)", "discount": "sum(discount)",
    "delivery_fee": "sum(delivery_fee)", "refund_amount": "sum(refund_amount)", "refund_loss": "sum(refund_margin_loss)",
    "refund_rate": "sum(refund_amount) / sum(gmv)", "refunded_share": "avg(case when has_refund then 1.0 else 0 end)",
    "refunded_orders": "sum(case when has_refund then 1 else 0 end)", "discount_per_order": "avg(discount)",
    "fee_per_order": "avg(delivery_fee)", "aov": "avg(gmv)", "cm_per_order": "avg(contribution_margin)", "cm_official_per_order": "avg(cm_before_refunds)",
    "cm_total": "sum(contribution_margin)", "margin_before_store": "avg(contribution_margin + store_night_cost)",
    "rider_per_order": "avg(rider_cost)", "rider_total": "sum(rider_cost)", "store_cost_per_order": "avg(store_night_cost)",
    "packaging_per_order": "avg(packaging_cost)", "on_time_rate": "avg(case when is_on_time then 1.0 else 0 end)",
    "within_10": "avg(case when delivered_minutes <= 10 then 1.0 else 0 end)", "delivery_minutes": "avg(delivered_minutes)",
    "night_share": "avg(case when is_night then 1.0 else 0 end)",
}
SN_SQL = {
    "orders_per_store_night": "avg(n)", "break_even": "2300 / (sum(m) / sum(n))", "losing_share": "avg(case when cm < 0 then 1.0 else 0 end)",
    "store_nights": "count(*)", "cm_per_store_night": "avg(cm)",
}
SCOPES = [  # (label, planner filters, private WHERE)
    ("since launch", {}, "week between 9 and 16"),
    ("night", {"slot": "night"}, "week between 9 and 16 and is_night"),
    ("day", {"slot": "day"}, "week between 9 and 16 and not is_night"),
    ("Mumbai night wk13-16", {"slot": "night", "city": ["Mumbai"], "week": (13, 16)}, "week between 13 and 16 and is_night and city = 'Mumbai'"),
    ("control night", {"slot": "night", "group": "control"}, "week between 9 and 16 and is_night and experiment_group = 'control'"),
]


def _planner(metric, filters, dim=None):
    p = SQ.Plan(metrics=[metric], dim=dim, filters=dict(filters))
    SQ._choose_table(p)
    if p.dropped:
        return None, p
    return SQ.run(SQ.to_sql(p)), p


@pytest.fixture(scope="module")
def con():
    import duckdb
    c = duckdb.connect(str(DB), read_only=True)
    yield c
    c.close()


@private
@pytest.mark.parametrize("metric", sorted(ORDER_SQL))
@pytest.mark.parametrize("scope", SCOPES, ids=[s[0] for s in SCOPES])
def test_metric_matches_private_model(con, metric, scope):
    label, filt, where = scope
    if metric == "night_share" and "slot" in filt:
        pytest.skip("night share within one slot is trivially 0 or 1")
    df, p = _planner(metric, filt)
    if df is None:
        pytest.skip(f"{metric} cannot be split by {p.dropped}: covered by the 'cannot be split' tests")
    if p.table == "delivery_times" and "week" in filt:
        pytest.skip("delivery-time benchmark is since launch only")
    got = float(df[metric].iloc[0])
    want = con.execute(f"select {ORDER_SQL[metric]} from fact_orders where {where}").fetchall()[0][0]
    assert np.isclose(got, want, rtol=1e-9, atol=1e-6), (metric, label, got, want)


SN_PRIVATE = """
with n as (select store_id, ist_date, count(*) n, sum(contribution_margin) cm, sum(contribution_margin + store_night_cost) m
           from fact_orders where is_night group by 1, 2)
select {expr} from fact_store_nights s join n on n.store_id = s.store_id and n.ist_date = s.night_date where {where}
"""


@private
@pytest.mark.parametrize("metric", sorted(SN_SQL))
@pytest.mark.parametrize("where,filt", [("true", {}), ("s.city = 'Hyderabad'", {"city": ["Hyderabad"]}), ("s.week between 13 and 16", {"week": (13, 16)})])
def test_store_night_metric_matches_private_model(con, metric, where, filt):
    df, p = _planner(metric, filt)
    got = float(df[metric].iloc[0])
    want = con.execute(SN_PRIVATE.format(expr=SN_SQL[metric], where=where)).fetchall()[0][0]
    assert np.isclose(got, want, rtol=1e-9), (metric, got, want)


@private
def test_grouped_by_city_and_hour_match_private_model(con):
    df, _ = _planner("cm_per_order", {"slot": "night"}, "city")
    want = dict(con.execute("select city, avg(contribution_margin) from fact_orders where is_night and week >= 9 group by 1").fetchall())
    assert all(np.isclose(r.cm_per_order, want[r.city]) for r in df.itertuples())
    df, _ = _planner("rider_per_order", {}, "hour")
    want = dict(con.execute("select ist_hour, avg(rider_cost) from fact_orders where week >= 9 group by 1").fetchall())
    assert len(df) == len(want) and all(np.isclose(r.rider_per_order, want[r.hour]) for r in df.itertuples())


@private
def test_store_night_join_does_not_double_count(con):
    n_join = con.execute(SN_PRIVATE.format(expr="count(*)", where="true")).fetchall()[0][0]
    assert n_join == 896 == len(SQ.connection().execute("select * from store_nights").fetchall())


# ---------------------------------------------------------------- 2. benchmarks recalculated by the planner
def _val(metric, filt, dim=None):
    return float(_planner(metric, filt, dim)[0][metric].iloc[0])


def test_benchmarks_recalculated():
    assert round(_val("cm_per_order", {"slot": "night"}), 2) == -24.36
    assert round(_val("cm_official_per_order", {"slot": "night"}), 2) == -21.52
    assert round(_val("cm_per_order", {"slot": "day"}), 2) == 94.88
    assert round(_val("cm_total", {"slot": "night"}) / 1e5, 2) == -7.15
    assert round(_val("losing_share", {}) * 896) == 795 and _val("store_nights", {}) == 896
    assert round(_val("orders_per_store_night", {}), 1) == 32.7
    assert round(_val("break_even", {}), 1) == 50.1
    be = _planner("break_even", {}, "city")[0]["break_even"]
    assert round(be.min()) == 49 and round(be.max()) == 51          # "49–51" when rounded (48.8 to 51.3 exactly)
    assert SQ.STORE_COST == 2300


# ---------------------------------------------------------------- 3. SQL safety
@pytest.mark.parametrize("sql", ["drop table orders_daily", "select 1; drop table x", "delete from orders_daily",
                                 "insert into orders_daily values (1)", "update store_nights set orders = 0",
                                 "select * from fact_orders", "attach 'data/model/night_owl.duckdb' as p",
                                 "select * from read_csv('data/raw/orders.csv')", "copy orders_daily to 'x.csv'", "pragma version"])
def test_unsafe_sql_is_rejected(sql):
    with pytest.raises(Exception):
        SQ.run(sql)


def test_literals_are_whitelisted():
    p = SQ.Plan(metrics=["orders"], filters={"city": ["Mumbai' or 1=1 --"]}, table="orders_daily")
    with pytest.raises(ValueError):
        SQ.to_sql(p)


def test_only_published_tables_are_registered():
    names = {r[0] for r in SQ.connection().execute("show tables").fetchall()}
    assert names == {"orders_daily", "orders_hourly", "store_nights", "delivery_times", "experiment_groups"}
    cols = {c for t in SQ.schema().values() for c in t}
    assert not cols & {"order_id", "customer_id", "rider_id", "raw_row_id"}


def test_injection_through_the_question_never_reaches_sql():
    a = E.ask("Show orders by city'; drop table orders_daily; --")
    assert "drop" not in a.audit.get("sql", "").lower()
    assert len(SQ.run("select * from orders_daily")) > 0


def test_generated_sql_is_shown_and_read_only():
    a = E.ask("Show refund rate by city at night")
    sql = a.audit["sql"]
    assert sql.lower().startswith("select") and "from orders_daily" in sql and "slot = 'night'" in sql
    assert SQ.validate(sql)


def test_division_by_zero_is_safe():
    a = E.ask("AOV at night in week 3")
    assert a.kind == "observed" and ("No rows" in a.headline or "n/a" in a.headline or "There are no" in a.headline)


# ---------------------------------------------------------------- 4. what-ifs
def test_rider_cost_lever_matches_simulator():
    import data as D
    import simulator as S
    comps = D.components().copy()
    comps["rider_per_order"] *= 1.10
    want = S.simulate(D.engine_inputs(), comps, S.Scenario()).contribution_margin.sum()
    a = E.ask("What if rider costs go up 10%?")
    assert a.kind == "simulation" and a.audit["result"] == round(float(want), 2)
    base = S.simulate(D.engine_inputs(), D.components(), S.Scenario()).contribution_margin.sum()
    assert round(base) == -381421                     # the approved Stage 8/10 baseline


@pytest.mark.parametrize("text,lever", [("What if demand increases by 20%?", dict(demand_change=0.2)),
                                        ("What if orders fall 15%?", dict(demand_change=-0.15)),
                                        ("What if the store cost increases by 10%?", dict(store_cost_per_night=2530.0))])
def test_demand_and_cost_levers(text, lever):
    import data as D
    import simulator as S
    want = S.simulate(D.engine_inputs(), D.components(), S.Scenario(**lever)).contribution_margin.sum()
    assert E.ask(text).audit["result"] == round(float(want), 2)


def test_only_one_city():
    import data as D
    import simulator as S
    sc = S.Scenario(stores={c: (4 if c == "Bengaluru" else 0) for c in D.CITIES})
    want = S.simulate(D.engine_inputs(), D.components(), sc).contribution_margin.sum()
    a = E.ask("What if we run night delivery only in Bengaluru?")
    assert a.audit["result"] == round(float(want), 2) and "assumptions" in " ".join(a.notes)


# ---------------------------------------------------------------- 5. the question bank
ENTRIES = B.all_entries()


@pytest.mark.parametrize("cat,questions,exp", ENTRIES, ids=[f"{c}:{q[-1][:40]}" for c, q, e in ENTRIES])
def test_question_bank(cat, questions, exp):
    status, detail, a = B.run_entry(questions, exp)
    assert status in ("correct", "clarification", "unsupported"), (status, detail)


def test_bank_is_large_and_covers_every_domain():
    cats = {c for c, _, _ in ENTRIES}
    assert len(ENTRIES) >= 150
    assert {"overview", "night_vs_day", "store", "city", "customer", "operations", "refunds", "experiment", "whatif", "advanced",
            "synonyms", "multi_filter", "followup", "unsupported", "ambiguous", "invalid", "empty"} <= cats
