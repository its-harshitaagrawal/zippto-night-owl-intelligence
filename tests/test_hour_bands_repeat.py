"""
Hour-band filter (00-02, 02-04, 04-11, 11-17, 17-24) and the filterable night repeat rate (27 Dec).

Expected values are recomputed from the published tables, or from the private model when it is present;
nothing is typed in except the approved Q8 result (7,687 of 8,968), which the user asked to test explicitly.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
DASH = ROOT / "dashboard"
sys.path[:0] = [str(DASH)]

import data as D  # noqa: E402
import filters as F  # noqa: E402

DB = ROOT / "data" / "model" / "night_owl.duckdb"
RR = pd.read_csv(ROOT / "data" / "public" / "repeat_rate.csv")
private = pytest.mark.skipif(not DB.exists(), reason="private model not present (public clone)")


# ----------------------------------------------------------------------------- hour bands
def test_bands_cover_every_hour_exactly_once():
    hours = [h for r in F.BANDS.values() for h in r]
    assert sorted(hours) == list(range(24))
    assert list(F.BANDS) == ["00–02", "02–04", "04–11", "11–17", "17–24"]


def test_band_totals_add_up_to_slot_totals():
    b = D.band_totals(w0=9, w1=16)
    s = D.totals(D.hourly(w0=9, w1=16), "slot")
    for col in ("orders", "net_revenue", "rider_cost", "store_night_cost", "contribution_margin"):
        assert b.loc[["00–02", "02–04"], col].sum() == pytest.approx(s.loc["night", col])
        assert b.loc[["04–11", "11–17", "17–24"], col].sum() == pytest.approx(s.loc["day", col])
    assert (b.loc[["04–11", "11–17", "17–24"], "store_night_cost"] == 0).all()


def test_night_cm_since_launch_unchanged_by_bands():
    b = D.band_totals(w0=9, w1=16)
    night = D.slot_totals().loc["night"]
    assert b.loc[["00–02", "02–04"], "contribution_margin"].sum() == pytest.approx(night["contribution_margin"])


def test_band_subset_and_city_filter():
    one = D.band_totals(cities=["Mumbai"], w0=13, w1=16, bands=["02–04"])
    h = D.hourly(cities=["Mumbai"], w0=13, w1=16)
    assert list(one.index) == ["02–04"]
    assert one.loc["02–04", "orders"] == h[h.hour.isin([2, 3])].orders.sum()


@private
def test_band_totals_match_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    p = con.sql("""select case when ist_hour < 2 then '00–02' when ist_hour < 4 then '02–04' when ist_hour < 11 then '04–11'
                              when ist_hour < 17 then '11–17' else '17–24' end band,
                         count(*) orders, sum(contribution_margin) cm
                   from fact_orders where is_since_launch group by 1""").df().set_index("band")
    b = D.band_totals(w0=9, w1=16)
    for band in F.BANDS:
        assert b.loc[band, "orders"] == p.loc[band, "orders"]
        assert b.loc[band, "contribution_margin"] == pytest.approx(p.loc[band, "cm"], abs=0.01)


# ----------------------------------------------------------------------------- repeat rate
def test_unfiltered_repeat_rate_is_the_official_q8():
    c, r, rate = D.repeat_rate()
    assert (r, c) == (7687, 8968)
    assert round(100 * rate, 2) == 85.72
    q8 = D.report(5, "q08").iloc[0]
    assert (c, r) == (int(q8.night_customers), int(q8.repeat_customers))


def test_table_shape_and_suppression():
    assert len(RR) == 4 * 2 * 3 * 36
    shown = RR[~RR.suppressed]
    assert (shown.customers >= 10).all() and (shown.repeat_customers >= 10).all()
    assert ((shown.customers - shown.repeat_customers) >= 10).all()
    assert RR[RR.suppressed][["customers", "repeat_customers"]].isna().all().all()
    assert not set(RR.columns) & {"customer_id", "order_id", "rider_id"}


def test_city_and_group_rows_add_up_to_the_whole():
    rows = RR[(RR.band == "00-04") & (RR.week_from == 9) & (RR.week_to == 16)]
    assert len(rows) == 8 and not rows.suppressed.any()
    by_city = {c: D.repeat_rate(cities=[c])[0] for c in D.CITIES}
    assert sum(by_city.values()) == 8968


def test_suppressed_selection_returns_none():
    s = RR[RR.suppressed].iloc[0]
    band = {"00-02": ["00–02"], "02-04": ["02–04"], "00-04": list(D.NIGHT_BANDS)}[s.band]
    assert D.repeat_rate(cities=[s.city], groups=[s.experiment_group], bands=band, w0=s.week_from, w1=s.week_to) is None


@private
def test_no_customer_orders_at_night_in_two_cities_or_groups():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    n = con.sql("""select count(*) from (select customer_id from fact_orders where is_night and is_since_launch
                   group by 1 having count(distinct city) > 1 or count(distinct experiment_group) > 1)""").fetchall()[0][0]
    assert n == 0


@private
def test_repeat_rows_match_private_model():
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    for city, group, band, w0, w1, hrs in [("Mumbai", "control", "02-04", 13, 16, (2, 3)),
                                           ("Gurugram", "free_delivery", "00-02", 9, 12, (0, 1)),
                                           ("Bengaluru", "control", "00-04", 10, 10, (0, 3))]:
        c, r = con.sql(f"""select count(*), sum((n >= 2)::int) from (select customer_id, count(*) n from fact_orders
                           where is_night and is_since_launch and city = '{city}' and experiment_group = '{group}'
                           and week between {w0} and {w1} and ist_hour between {hrs[0]} and {hrs[1]} group by 1)""").fetchall()[0]
        row = RR[(RR.city == city) & (RR.experiment_group == group) & (RR.band == band) & (RR.week_from == w0) & (RR.week_to == w1)].iloc[0]
        assert (int(row.customers), int(row.repeat_customers)) == (c, r)


def test_shorter_ranges_give_lower_rates_here():
    full = D.repeat_rate()[2]
    assert D.repeat_rate(w0=16, w1=16)[2] < full


# ----------------------------------------------------------------------------- pages
SRC = f"""
import sys; sys.path[:0] = [{str(DASH)!r}]
import streamlit as st
import views_a_d, views_e_h
page = st.session_state.get("_page", "customers")
(views_e_h.customers if page == "customers" else views_a_d.night_vs_day)()
"""


def _text(at):
    return " ".join(m.value for m in at.markdown) + " ".join(str(h.proto) for h in at.get("html"))


@pytest.fixture
def at():
    return AppTest.from_string(SRC, default_timeout=120)


def test_customers_page_unfiltered_shows_8572(at):
    at.run()
    assert not at.exception
    t = _text(at)
    assert "Repeat rate for your filters" in t and "85.72%" in t and "7,687 of 8,968" in t
    assert "Shorter week ranges usually give lower repeat rates" in t


def test_day_bands_only_say_not_applicable(at):
    at.session_state["f_bands"] = ["11–17", "17–24"]
    at.run()
    assert not at.exception and "Not applicable for day hour bands" in _text(at)


def test_custom_dates_not_whole_weeks_are_refused(at):
    import datetime as dt
    at.session_state["f_period"] = "Dates"
    at.session_state["f_dates"] = (dt.date(2026, 10, 1), dt.date(2026, 10, 20))
    at.run()
    t = _text(at)
    assert not at.exception and "not available for these dates" in t and "night customers ordered 2+ times" not in t


def test_night_vs_day_band_filter_runs(at):
    at.session_state["_page"] = "nvd"
    at.session_state["f_bands"] = ["00–02", "17–24"]
    at.run()
    t = _text(at)
    assert not at.exception and "By hour band" in t and "Hour bands shown: 00–02, 17–24" in t
