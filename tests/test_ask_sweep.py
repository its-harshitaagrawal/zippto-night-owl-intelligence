"""
Ask the Data - fixes from the 100-question sweep and the 30-question fresh round (27 Dec).

Each test asks a question in plain words and checks the route and the numbers. Numbers are recomputed here from the
published files (and, where present, from the private model); none of them is typed in by hand.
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
import data as D  # noqa: E402
import simulator as S  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
DAILY = pd.read_csv(ROOT / "data" / "public" / "orders_daily.csv")
DAILY = DAILY[DAILY.week.between(9, 16)]
SN = pd.read_csv(ROOT / "data" / "public" / "store_nights.csv")
SN = SN[SN.week.between(9, 16)]


def head(a):
    return re.sub(r"<[^>]+>", "", a.headline)


def money(v, dp=2):
    from theme import inr        # the app's own Indian-grouping formatter (₹3,95,846), so the test compares like with like
    return inr(v, dp)


# ---------------------------------------------------------------- city break-even (new query)
def city_be():
    g = SN.groupby("city").agg(orders=("orders", "sum"), nights=("orders", "size"), cm=("contribution_margin", "sum"),
                               cost=("store_night_cost", "sum"))
    g["m"] = (g.cm + g.cost) / g.orders
    g["avg"] = g.orders / g.nights
    g["be"] = (g.cost / g.nights) / g.m
    g["achieved"] = g.avg / g.be
    return g.sort_values("achieved", ascending=False)


@pytest.mark.parametrize("text", ["Which city is closest to break-even?", "Which cities are closest to break-even at night?",
                                  "How far is each city from break-even?"])
def test_city_break_even_routes_and_ranks(text):
    a = E.ask(text)
    g = city_be()
    assert a.query.intent == "city_break_even" and a.kind == "observed"
    assert [r[1] for r in a.table] == list(g.index)
    top, bot = g.index[0], g.index[-1]
    h = head(a)
    assert h.startswith(f"{top} is closest to break-even") and f"{g.loc[top, 'achieved']:.1%}" in h
    assert f"{bot} is furthest ({g.loc[bot, 'achieved']:.1%})" in h
    assert ("No city reaches break-even." in h) == bool((g.achieved < 1).all())


def test_city_break_even_is_the_sum_of_its_stores():
    st, _ = E.store_break_even_table()
    g, _ = E.city_break_even_table()
    for _, r in g.iterrows():
        s = st[st.city == r.city]
        assert np.isclose(r.orders, s.night_orders.sum()) and np.isclose(r.margin, s.margin_before_store_total.sum())


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_city_break_even_agrees_with_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    o = con.execute("""
        with o as (select city, count(*) n, sum(contribution_margin + store_night_cost) m from fact_orders
                   where slot = 'night' and week between 9 and 16 group by 1),
             s as (select city, count(*) nights, sum(store_night_cost) cost from fact_store_nights where week between 9 and 16 group by 1)
        select o.city, (o.n * 1.0 / s.nights) / ((s.cost / s.nights) / (o.m / o.n)) as achieved from o join s using (city)""").df()
    con.close()
    g = city_be()
    for _, r in o.iterrows():
        assert np.isclose(r.achieved, g.loc[r.city, "achieved"], atol=1e-6)


# ---------------------------------------------------------------- what-if for named cities only
def test_whatif_for_one_city_changes_only_that_city():
    a = E.ask("What would night CM be if demand rose 15% in Hyderabad?")
    assert a.query.intent == "whatif" and "in Hyderabad only" in head(a)
    inputs, comps = D.engine_inputs(), D.components()
    base = S.simulate(inputs, comps, S.Scenario()).set_index("city")
    up = S.simulate(inputs, comps, S.Scenario(demand_change=0.15)).set_index("city")
    expect = base.contribution_margin.sum() - base.loc["Hyderabad", "contribution_margin"] + up.loc["Hyderabad", "contribution_margin"]
    assert np.isclose(a.audit["result"], expect, atol=0.01)
    rows = {r[0]: r for r in a.table}
    for c in ("Bengaluru", "Mumbai", "Gurugram"):
        assert rows[c][5] in ("+₹0", "₹0", "−₹0")      # other cities unchanged


def test_whatif_only_two_cities_matches_their_forecast():
    a = E.ask("What if we only operate night delivery in Bengaluru and Mumbai?")
    rec = D.report(10, "city_recommendations").set_index("city")
    assert a.query.intent == "whatif" and "only in Bengaluru and Mumbai" in head(a)
    assert np.isclose(a.audit["result"], rec.loc[["Bengaluru", "Mumbai"], "forecast_night_cm_4wk"].sum(), atol=0.01)


def test_whatif_absolute_store_cost():
    a = E.ask("What if we raise the store-night cost to 2500?")
    assert a.query.intent == "whatif" and "(₹2,500)" in head(a)


# ---------------------------------------------------------------- routing fixes
ROUTES = [
    ("How did night orders change from week 9 to week 16?", "trend"),
    ("Which store had the best single night?", "extreme_nights"),
    ("Can night delivery ever be profitable?", "why_night_loses"),
    ("Which city improved the most from week 9 to week 16?", "city_change"),
    ("How confident are we in the free delivery result?", "experiment_significance"),
    ("Is the experiment result reliable?", "experiment_significance"),
    ("What will night orders be in March 2027?", "unsupported_long_forecast"),
    ("Why does Bengaluru lose less money than Gurugram?", "city_diagnosis"),
    ("Is Hyderabad worse than Gurugram per order?", "city_diagnosis"),
    ("Which band between 00-02 and 02-04 is worse?", "band_ranking"),
    ("Is 00:00-02:00 better than 02:00-04:00 for CM per order?", "band_ranking"),
    ("Did customers become regular night shoppers?", "experiment_persistence"),
    ("What is our cost per order?", "night_vs_day"),
    ("How many orders were cancelled?", "data_quality"),
]


@pytest.mark.parametrize("text,intent", ROUTES)
def test_routes(text, intent):
    assert E.ask(text).query.intent == intent


@pytest.mark.parametrize("text", ["What is the packaging cost per order?", "How much does each night order cost in rider pay?",
                                  "What is the margin before store cost at night?"])
def test_single_cost_questions_are_not_the_night_vs_day_table(text):
    assert E.ask(text).query.intent != "night_vs_day"


# ---------------------------------------------------------------- a daytime question never gets a night-only answer
@pytest.mark.parametrize("text", ["Which city has the highest CM per order during the day?", "How profitable is daytime delivery?",
                                  "What is the day CM per order?"])
def test_day_questions_use_day_orders(text):
    a = E.ask(text)
    assert a.query.intent == "generic_query" and "day orders" in head(a).lower()
    day = DAILY[DAILY.slot == "day"]
    if "which city" in text.lower():
        g = day.groupby("city").apply(lambda x: x.contribution_margin.sum() / x.orders.sum(), include_groups=False)
        assert head(a).startswith(g.idxmax()) and money(g.max()) in head(a)
    else:
        assert money(day.contribution_margin.sum() / day.orders.sum()) in head(a)


# ---------------------------------------------------------------- leads answer the question asked
def test_customers_per_group_lead():
    eg = D.public("experiment_groups").set_index("experiment_group")
    h = head(E.ask("How many customers were in each experiment group?"))
    assert h.startswith(f"Free delivery group: {eg.loc['free_delivery', 'assigned_customers']:,} customers; control group: "
                        f"{eg.loc['control', 'assigned_customers']:,}")


def test_customers_ordered_at_night_lead():
    off = D.report(5, "sql_vs_python").set_index("value")["sql"]
    h = head(E.ask("How many customers ordered at night at least once?"))
    assert h.startswith(f"{int(off['night_customers']):,} customers placed at least one night order")


def test_new_customers_lead_says_no():
    c = D.effect("Night conversion (>= 1 night order)")
    h = head(E.ask("Did free delivery bring in new night customers?"))
    assert h.startswith("No.") and f"p = {c['p_value']:.2f}" in h


def test_per_customer_lead_shows_both_groups():
    e = D.effect("Night orders per assigned user")
    h = head(E.ask("How much did the free delivery group order per customer vs control?"))
    assert f"{e['free_delivery']:.4f}" in h and f"{e['control']:.4f}" in h


def test_cancelled_count_comes_from_cleaning_audit():
    txt = (ROOT / "reports" / "stage2_cleaning_audit.md").read_text(encoding="utf-8")
    n = re.search(r"Cancelled orders set aside \(unique\) \| ([\d,]+)", txt).group(1)
    h = head(E.ask("How many night orders were cancelled?"))
    assert h.startswith(f"{n} orders were cancelled") and "not published" in h


def test_store_refund_question_leads_with_refunds():
    x = SN[SN.store_id == "SMUM02"]
    h = head(E.ask("What is the refund rate for SMUM02?"))
    assert h.startswith("The refund rate is not published per store.")
    assert money(x.refund_margin_loss.sum() / x.orders.sum()) in h


def test_equal_values_say_so():
    h = head(E.ask("What is the rider cost per night order by city?"))
    night = DAILY[DAILY.slot == "night"].groupby("city").apply(lambda x: x.rider_cost.sum() / x.orders.sum(), include_groups=False)
    assert night.round(2).nunique() == 1 and "is the same for every city" in h and "citie " not in h


def test_gap_uses_displayed_figures():
    night, day = (DAILY[DAILY.slot == s] for s in ("night", "day"))
    n, d = round(night.contribution_margin.sum() / night.orders.sum(), 2), round(day.contribution_margin.sum() / day.orders.sum(), 2)
    h = head(E.ask("What is the gap between night and day CM per order?"))
    assert h.startswith(f"Gap in CM per order: ₹{d - n:,.2f}")


def test_rider_cost_night_vs_day_lead():
    night, day = (DAILY[DAILY.slot == s] for s in ("night", "day"))
    h = head(E.ask("Compare rider cost night vs day"))
    assert h.startswith(f"Rider cost per order: night {money(night.rider_cost.sum() / night.orders.sum())} vs day "
                        f"{money(day.rider_cost.sum() / day.orders.sum())}")


def test_profitable_question_gets_yes_or_no():
    assert head(E.ask("Is Bengaluru profitable at night?")).startswith("No.")


def test_two_band_comparison_uses_only_those_bands():
    a = E.ask("Which band between 00-02 and 02-04 is worse?")
    assert [r[0] for r in a.table] == ["00:00–02:00", "02:00–04:00"]


def test_single_week_label():
    assert "week 12, 19 Oct – 25 Oct 2026" in head(E.ask("How many night orders did Mumbai get in week 12?"))


def test_average_order_revenue_is_per_order():
    night = DAILY[DAILY.slot == "night"]
    h = head(E.ask("How much revenue does an average night order bring in?"))
    assert "per order" in h and money(night.net_revenue.sum() / night.orders.sum()) in h


def test_median_is_not_invented():
    a = E.ask("What is the median order value at night?")
    assert any("median is not available" in n for n in a.notes)


def test_repeat_rate_by_city_says_breakdown_unavailable():
    a = E.ask("What is the repeat rate by city?")
    assert any("only available for the whole dataset" in n for n in a.notes)


def test_invest_question_does_not_recommend_expansion():
    h = head(E.ask("Which city should we invest in?"))
    assert h.startswith("No city makes money at night yet")


def test_worst_week_ranks_weeks():
    night = DAILY[DAILY.slot == "night"]
    w = night.groupby("week").apply(lambda x: x.contribution_margin.sum() / x.orders.sum(), include_groups=False)
    h = head(E.ask("What was the worst week for night contribution margin?"))
    assert h.startswith(f"Week {int(w.idxmin())}") and money(w.min()) in h


def test_combined_scope_is_labelled():
    assert "night and day orders combined" in head(E.ask("Which week had the best CM per order?"))


# ---------------------------------------------------------------- fresh round 2 (27 Dec)
def test_month_filter_is_applied():
    a = E.ask("How much did we lose at night in October?")
    oc = DAILY[(DAILY.slot == "night") & (DAILY.date >= "2026-10-01") & (DAILY.date <= "2026-10-31")]
    assert a.query.intent == "month"
    assert money(abs(oc.contribution_margin.sum()), 0) in head(a) and f"{oc.orders.sum():,} orders" in head(a)
    assert money(oc.contribution_margin.sum() / oc.orders.sum()) in head(a)


def test_month_partial_coverage_is_stated():
    a = E.ask("How many night orders were there in September?")
    sep = DAILY[(DAILY.slot == "night") & (DAILY.date >= "2026-09-01") & (DAILY.date <= "2026-09-30")]
    assert head(a).startswith(f"{sep.orders.sum():,} delivered night orders in September 2026")
    assert any("28 Sep" in n for n in a.notes)


@pytest.mark.parametrize("text", ["How much did we lose at night in December?", "Did night orders in May go up?"])
def test_month_without_data_says_so(text):
    a = E.ask(text)
    assert a.kind == "unsupported" and "no observed data" in head(a)


def test_forecast_month_still_goes_to_forecast():
    assert E.ask("What is the forecast for December?").query.intent == "forecast"


@pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")
def test_month_agrees_with_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    n, cm = con.execute("""select count(*), sum(contribution_margin) from fact_orders
                           where slot = 'night' and ist_date between date '2026-10-01' and date '2026-10-31'""").fetchone()
    con.close()
    h = head(E.ask("How much did we lose at night in October?"))
    assert f"{n:,} orders" in h and money(abs(cm), 0) in h


def test_hour_detail():
    hr = pd.read_csv(ROOT / "data" / "public" / "orders_hourly.csv")
    x = hr[hr.week.between(9, 16) & (hr.hour == 3)]
    a = E.ask("Is the 03:00 hour profitable?")
    assert a.query.intent == "hour_detail" and head(a).startswith("No.")
    assert money(x.contribution_margin.sum() / x.orders.sum()) in head(a)


def test_store_losing_share():
    a = E.ask("Which stores lose money on more than 90% of nights?")
    g = SN.groupby("store_id").contribution_margin.apply(lambda v: (v < 0).mean())
    assert a.query.intent == "store_losing_share"
    assert head(a).startswith(f"{int((g > 0.9).sum())} of {len(g)} stores")


def test_store_night_count_question():
    h = head(E.ask("How many store-nights did Hyderabad have?"))
    assert h.startswith(f"{len(SN[SN.city == 'Hyderabad'])} store-nights in Hyderabad")


def test_ties_are_reported():
    night = DAILY[DAILY.slot == "night"].groupby("week").orders.sum()
    h = head(E.ask("Which week had the fewest night orders?"))
    low = night[night == night.min()]
    if len(low) > 1:
        assert "tie for the lowest" in h and all(f"Week {w}" in h for w in low.index)


@pytest.mark.parametrize("text,intent", [("Is the night loss mainly a volume problem or a cost problem?", "why_night_loses"),
                                         ("What does it cost to run one store for one night?", "store_cost")])
def test_round2_routes(text, intent):
    assert E.ask(text).query.intent == intent


def test_refund_impact_per_order_leads_with_impact():
    a = E.ask("What is the night refund impact per order in Bengaluru?")
    b = DAILY[(DAILY.slot == "night") & (DAILY.city == "Bengaluru")]
    assert head(a).startswith(f"Refund impact per night order in Bengaluru: {money(-b.refund_margin_loss.sum() / b.orders.sum())}")


def test_night_orders_for_a_group_say_since_launch():
    assert "since launch" in head(E.ask("How many night orders came from the free delivery group?"))
