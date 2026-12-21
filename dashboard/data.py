"""
Zippto Night Owl - dashboard data layer (Stage 9).

Every number the dashboard shows comes from one of two verified sources:
  1. data/model/night_owl.duckdb  - the Stage 3 star schema (queried live, so filters work)
  2. reports/stage4..stage8/*.csv - results already checked in Stages 4-8

The queries here reuse the exact definitions from sql/stage4_unit_economics.sql,
only adding WHERE filters for city and week. This file has no Streamlit code, so
the tests in tests/test_dashboard.py can call it directly.
"""
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
REPORTS = ROOT / "reports"

CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]
LAUNCH_WEEK, LAST_WEEK = 9, 16
SLOTS = {"Night and day": ["night", "day"], "Night only": ["night"], "Day only": ["day"]}


def connect():
    return duckdb.connect(str(DB), read_only=True)


def _q(con, sql, params):
    return con.execute(sql, params).df()


# Filter used by every order query: chosen cities, chosen week range, chosen slots.
ORDER_FILTER = "list_contains($cities, city) AND week BETWEEN $w0 AND $w1 AND list_contains($slots, slot)"
NIGHT_FILTER = "list_contains($cities, city) AND week BETWEEN $w0 AND $w1"


def params(cities, w0, w1, slots=("night", "day")):
    return {"cities": list(cities), "w0": int(w0), "w1": int(w1), "slots": list(slots)}


# --------------------------------------------------------------------------
# Live queries on the model (respond to filters)
# --------------------------------------------------------------------------
def slot_summary(con, p):
    """Per-slot totals and per-order averages (same columns as Stage 4 slot_economics)."""
    return _q(con, f"""
        SELECT slot,
               count(*)                         AS orders,
               sum(gmv)                         AS gmv,
               avg(gmv)                         AS aov,
               sum(contribution_margin)         AS contribution_margin,
               avg(contribution_margin)         AS cm_per_order,
               avg(cm_before_refunds)           AS cm_before_refunds_per_order
        FROM fact_orders WHERE {ORDER_FILTER}
        GROUP BY slot ORDER BY slot""", p)


def waterfall(con, p):
    """Average order, GMV to contribution margin (Stage 4 per_order_waterfall)."""
    return _q(con, f"""
        SELECT slot,
               avg(gmv)                            AS gmv,
               -avg(discount)                      AS discount,
               -avg((gmv - discount) * 0.78)       AS cost_of_goods,
               avg(delivery_fee)                   AS delivery_fee,
               -avg(rider_cost)                    AS rider_cost,
               -avg(packaging_cost)                AS packaging_cost,
               -avg(store_night_cost)              AS store_night_cost,
               -avg(refund_margin_loss)            AS refund_margin_loss,
               avg(contribution_margin)            AS contribution_margin
        FROM fact_orders WHERE {ORDER_FILTER}
        GROUP BY slot ORDER BY slot""", p)


def city_slot(con, p):
    return _q(con, f"""
        SELECT city, slot,
               count(*)                        AS orders,
               avg(gmv)                        AS aov,
               avg(contribution_margin)        AS cm_per_order,
               sum(contribution_margin)        AS contribution_margin
        FROM fact_orders WHERE {ORDER_FILTER}
        GROUP BY city, slot ORDER BY slot, city""", p)


def city_hour(con, p):
    return _q(con, f"""
        SELECT city, ist_hour,
               count(*)                        AS orders,
               avg(contribution_margin)        AS cm_per_order,
               sum(contribution_margin)        AS contribution_margin
        FROM fact_orders WHERE {ORDER_FILTER}
        GROUP BY city, ist_hour ORDER BY city, ist_hour""", p)


def weekly(con, p):
    """Weekly CM by city and slot (week filter applied)."""
    return _q(con, f"""
        SELECT week, city, slot,
               count(*)                        AS orders,
               sum(contribution_margin)        AS contribution_margin
        FROM fact_orders WHERE {ORDER_FILTER}
        GROUP BY week, city, slot ORDER BY week, city, slot""", p)


def store_nights(con, p):
    """One row per store-night (Stage 4 store_night_pnl), filtered by city and week."""
    return _q(con, f"""
        SELECT s.store_id, s.city, s.night_date, s.week,
               s.delivered_night_orders                                    AS orders,
               coalesce(sum(o.net_revenue - o.rider_cost - o.packaging_cost - o.refund_margin_loss), 0)
                   - s.store_night_cost                                    AS contribution_margin
        FROM fact_store_nights s
        LEFT JOIN fact_orders o
               ON o.store_id = s.store_id AND o.ist_date = s.night_date AND o.is_night
        WHERE list_contains($cities, s.city) AND s.week BETWEEN $w0 AND $w1
        GROUP BY s.store_id, s.city, s.night_date, s.week, s.delivered_night_orders, s.store_night_cost
        ORDER BY s.night_date, s.store_id""", {k: p[k] for k in ("cities", "w0", "w1")})


def break_even(con, p):
    """Stage 4 break_even, filtered by city and week."""
    q = {k: p[k] for k in ("cities", "w0", "w1")}
    return _q(con, f"""
        WITH per_order AS (
            SELECT city, avg(net_revenue - rider_cost - packaging_cost - refund_margin_loss) AS margin
            FROM fact_orders WHERE is_night AND {NIGHT_FILTER} GROUP BY city
        ), per_night AS (
            SELECT city, avg(delivered_night_orders) AS avg_orders
            FROM fact_store_nights WHERE {NIGHT_FILTER} GROUP BY city
        )
        SELECT city,
               margin                       AS margin_per_order_before_store_cost,
               2300 / margin                AS break_even_orders_per_store_night,
               avg_orders                   AS avg_orders_per_store_night,
               avg_orders / (2300 / margin) AS share_of_break_even
        FROM per_order JOIN per_night USING (city)
        ORDER BY share_of_break_even DESC""", q)


def kpis(con, p):
    """Headline numbers for the overview page. Night figures ignore the slot filter."""
    pn = dict(p, slots=["night", "day"])
    s = slot_summary(con, pn).set_index("slot")
    sn = store_nights(con, pn)
    out = {"night_orders": 0, "night_cm_total": 0.0, "night_cm_per_order": None, "day_cm_per_order": None,
           "night_share_of_orders": None, "store_nights": len(sn),
           "store_nights_losing": int((sn["contribution_margin"] < 0).sum()) if len(sn) else 0,
           "avg_orders_per_store_night": sn["orders"].mean() if len(sn) else None}
    if "night" in s.index:
        out.update(night_orders=int(s.loc["night", "orders"]), night_cm_total=float(s.loc["night", "contribution_margin"]),
                   night_cm_per_order=float(s.loc["night", "cm_per_order"]),
                   night_cm_per_order_literal=float(s.loc["night", "cm_before_refunds_per_order"]))
    if "day" in s.index:
        out["day_cm_per_order"] = float(s.loc["day", "cm_per_order"])
    if len(s):
        out["night_share_of_orders"] = out["night_orders"] / s["orders"].sum()
    return out


# --------------------------------------------------------------------------
# Verified report files (Stages 4-8)
# --------------------------------------------------------------------------
def report(stage, name, **kw):
    return pd.read_csv(REPORTS / f"stage{stage}" / f"{name}.csv", **kw)


def experiment_headline():
    e = report(6, "effects").set_index("metric")
    eco = report(6, "offer_economics").set_index("item")["value"]
    nightly = e.loc["Night orders per assigned user"]
    return {"lift": nightly["relative_lift"], "lift_lo": nightly["lift_ci_low"], "lift_hi": nightly["lift_ci_high"],
            "p_value": nightly["p_value"],
            "net_night_margin_change": eco["Net change, whole free-delivery group, 8 weeks (Rs)"],
            "break_even_lift": eco["Break-even lift in night orders needed to keep margin flat (%)"]}


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------
def indian(v, d=0):
    """1234567.8 -> '12,34,568' (Indian digit grouping); negatives get a real minus sign."""
    whole, _, frac = f"{abs(v):.{d}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join([head[max(i - 2, 0):i] for i in range(len(head), 0, -2)][::-1])
        whole = f"{head},{tail}"
    s = whole + (f".{frac}" if frac else "")
    return ("−" + s) if round(v, d) < 0 else s


def inr(v, d=0):
    s = indian(v, d)
    return ("−₹" + s[1:]) if s.startswith("−") else "₹" + s
