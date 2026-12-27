"""Data layer for the public dashboard.

Reads ONLY public, aggregated files:
  data/public/*.csv     built by src/build_public_data.py from the private model
                        (tests/test_public_data.py proves they reproduce the verified results)
  reports/stage*/...    the verified, aggregated outputs of Stages 4-10
No row-level data, no identifiers, no database connection. Works the same locally and on
Streamlit Community Cloud.
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "data" / "public"
REPORTS = ROOT / "reports"
sys.path.insert(0, str(ROOT / "src"))

CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]
GROUPS = ["free_delivery", "control"]
GROUP_LABEL = {"free_delivery": "Free delivery", "control": "Control (₹25 fee)"}
LAUNCH = date(2026, 9, 28)
FIRST, LAST = date(2026, 8, 3), date(2026, 11, 22)
STORE_NIGHT_COST = 2300.0
SUMS = ["orders", "gmv", "discount", "delivery_fee", "refund_amount", "net_gmv", "goods_margin", "net_revenue",
        "rider_cost", "packaging_cost", "store_night_cost", "cm_before_refunds", "refund_margin_loss",
        "contribution_margin", "on_time_orders", "refunded_orders"]


@st.cache_data(show_spinner=False)
def public(name):
    df = pd.read_csv(PUBLIC / f"{name}.csv")
    if "date" in df:
        df["date"] = pd.to_datetime(df["date"]).dt.date
    return df


@st.cache_data(show_spinner=False)
def report(stage, name):
    return pd.read_csv(REPORTS / f"stage{stage}" / f"{name}.csv")


def on_time_benchmark(cities=CITIES, groups=GROUPS):
    """Since launch: on time against each slot's own promise, and within a common 10 minutes."""
    t = pd.read_csv(REPORTS / "ontime" / "on_time_benchmark.csv")
    t = t[t.city.isin(cities) & t.experiment_group.isin(groups)]
    g = t.groupby("slot")[["orders", "on_time_orders", "within_10_orders", "delivered_minutes_sum"]].sum()
    g["promise"] = t.groupby("slot")["promise_min"].first()
    g["on_time_rate"] = g.on_time_orders / g.orders
    g["within_10_rate"] = g.within_10_orders / g.orders
    g["avg_minutes"] = g.delivered_minutes_sum / g.orders
    return g


def offer_value(item):
    t = report(6, "offer_economics").set_index("item")["value"]
    return float(t[item])


def effect(metric):
    return report(6, "effects").set_index("metric").loc[metric]


# ----------------------------------------------------------------------------- filters
def daily(cities=CITIES, d0=LAUNCH, d1=LAST, slots=("night", "day"), groups=GROUPS):
    d = public("orders_daily")
    m = d["city"].isin(list(cities)) & (d["date"] >= d0) & (d["date"] <= d1) & d["slot"].isin(list(slots)) \
        & d["experiment_group"].isin(list(groups))
    return d[m]


def hourly(cities=CITIES, w0=9, w1=16, slots=("night", "day")):
    h = public("orders_hourly")
    return h[h["city"].isin(list(cities)) & h["week"].between(w0, w1) & h["slot"].isin(list(slots))]


HOUR_BANDS = {"00–02": range(0, 2), "02–04": range(2, 4), "04–11": range(4, 11), "11–17": range(11, 17), "17–24": range(17, 24)}


def band_totals(cities=CITIES, w0=9, w1=16, bands=tuple(HOUR_BANDS), groups=GROUPS):
    """Totals by hour band and experiment group (orders_band.csv: city x week x band x group, whole weeks),
    per-order rates from sums."""
    h = public("orders_band").copy()
    h["band"] = h["band"].str.replace("-", "–")
    h = h[h["city"].isin(list(cities)) & h["week"].between(w0, w1) & h["experiment_group"].isin(list(groups))]
    t = totals(h[h["band"].isin(list(bands))], "band").reindex([b for b in HOUR_BANDS if b in bands])
    t[SUMS] = t[SUMS].fillna(0.0)          # a band with no orders (e.g. 04–06 has none): zero, not missing
    return t


NIGHT_BANDS = ("00–02", "02–04")


def repeat_rate(cities=CITIES, groups=GROUPS, bands=NIGHT_BANDS, w0=9, w1=16):
    """Night repeat rate inside a selection (approved Q8 definition, applied to the selection), from the
    pre-computed public table. Cities and groups are added together (each night customer orders in one city and
    one group only, checked when the table is built); the band selection and week range are looked up, never summed.
    Returns (customers, repeat_customers, rate) or None when any needed row is suppressed (under 10)."""
    bands = [b for b in NIGHT_BANDS if b in bands]
    key = "00-04" if len(bands) == 2 else bands[0].replace("–", "-")
    t = public("repeat_rate")
    t = t[(t.band == key) & (t.week_from == w0) & (t.week_to == w1) & t.city.isin(list(cities))
          & t.experiment_group.isin(list(groups))]
    if len(t) != len(cities) * len(groups) or t.suppressed.any():
        return None
    c, r = int(t.customers.sum()), int(t.repeat_customers.sum())
    return c, r, (r / c if c else float("nan"))


def store_nights(cities=CITIES, d0=LAUNCH, d1=LAST):
    s = public("store_nights")
    s = s[s["city"].isin(list(cities)) & (s["date"] >= d0) & (s["date"] <= d1)].copy()
    s["margin_before_store_cost"] = s["contribution_margin"] + s["store_night_cost"]
    s["margin_per_order"] = s["margin_before_store_cost"] / s["orders"]
    return s


def weeks_for(d0, d1):
    """Whole weeks touched by a date range (week 1 starts 3 Aug 2026)."""
    return 1 + (d0 - FIRST).days // 7, 1 + (d1 - FIRST).days // 7


# ----------------------------------------------------------------------------- metrics
def totals(df, by=None):
    """Sum the additive measures, then derive per-order rates (never average averages)."""
    g = df.groupby(by)[SUMS].sum() if by else df[SUMS].sum().to_frame().T
    g = g.astype(float)
    o = g["orders"].replace(0, np.nan)
    g["aov"] = g["gmv"] / o
    g["cm_per_order"] = g["contribution_margin"] / o
    g["cm_official_per_order"] = g["cm_before_refunds"] / o
    g["net_revenue_per_order"] = g["net_revenue"] / o
    g["rider_per_order"] = g["rider_cost"] / o
    g["packaging_per_order"] = g["packaging_cost"] / o
    g["store_per_order"] = g["store_night_cost"] / o
    g["refund_loss_per_order"] = g["refund_margin_loss"] / o
    g["margin_before_store_per_order"] = (g["contribution_margin"] + g["store_night_cost"]) / o
    g["on_time_rate"] = g["on_time_orders"] / o
    g["refund_rate"] = g["refund_amount"] / g["gmv"].replace(0, np.nan)
    return g


def slot_totals(**f):
    t = totals(daily(**f), "slot").reindex(["night", "day"])
    t[SUMS] = t[SUMS].fillna(0.0)          # a slot with no orders in the filter: zero, not missing
    return t


def assigned():
    return public("experiment_groups").set_index("experiment_group")["assigned_customers"]


def official(value):
    """A verified Stage 5 value (SQL result) by name."""
    return float(report(5, "sql_vs_python").set_index("value").loc[value, "sql"])


# ----------------------------------------------------------------------------- engine (Stage 10)
@st.cache_data(show_spinner=False)
def engine_inputs():
    """The Stage 10 engine's measured inputs per city (aggregated, verified)."""
    return report(10, "inputs").set_index("city").loc[CITIES]


@st.cache_data(show_spinner=False)
def recommendations():
    import decision_engine as de  # the verified Stage 10 rules, unchanged
    return de.recommend(engine_inputs())


@st.cache_data(show_spinner=False)
def components():
    """Per night order, per city and experiment group, since launch: the building blocks
    of the simulator (net revenue, rider, packaging, refund loss) from the public data."""
    t = totals(daily(slots=("night",)), ["city", "experiment_group"])
    return t[["orders", "net_revenue_per_order", "rider_per_order", "packaging_per_order", "refund_loss_per_order",
              "margin_before_store_per_order"]].reset_index()
