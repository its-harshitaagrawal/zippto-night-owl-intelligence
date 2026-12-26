"""Decision simulator for weeks 17-20 of night delivery (23 Nov - 20 Dec 2026, forecast from data up to 22 Nov 2026).

It extends the verified Stage 10 engine (src/decision_engine.py) with more levers and a
cost breakdown, WITHOUT changing its logic: with the engine's own settings it returns the
same contribution margin (tests/test_dashboard.py checks this preset by preset).

What is measured and what is assumed
------------------------------------
Measured (Stages 4-8): the 4-week demand forecast per city, the free-delivery share of
night orders, the per-order net revenue / rider / packaging / refund loss of each
experiment group, the free-delivery lift (Stage 6), the flat ₹2,300 store-night cost.

Assumptions (always shown as such on screen):
- Fee between ₹0 and ₹25: only ₹0 and ₹25 were tested. Demand in between is a straight
  line between the two measured points. Values outside ₹0-₹25 are not offered.
- Closing stores: share of the closed stores' orders that the remaining stores keep.
- Fewer operating nights: share of lost nights' orders that move to the open nights.
- Closing earlier than 04:00: share of the lost late-hour orders that move earlier, and
  whether the store-night cost falls with the hours (the cost sheet says it does not).
- Demand change, rider cost, packaging cost and store cost per night: user overrides.
"""
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]
MEASURED_FEE = 25.0
WEEKS = 4


@dataclass
class Scenario:
    stores: dict = field(default_factory=lambda: {c: 4 for c in CITIES})
    offer: str = "current"            # "current" (half free, half ₹25), "uniform" (everyone pays `fee`) or
                                      # "free_group" (only the previously free group pays `fee`; control keeps ₹25)
    fee: float = 25.0                 # used when offer == "uniform"; ₹0-₹25 only
    lift: str = "late"                # free-delivery lift: "late" (weeks 13-16) or "whole" (weeks 9-16)
    store_retention: float = 1.0      # ASSUMPTION: share of a closed store's orders kept by the others
    close_hour: int = 4               # night closes at this IST hour (4 = today's 00:00-04:00)
    hour_shift: float = 0.0           # ASSUMPTION: share of lost late-hour orders that move earlier
    cost_by_hours: bool = False       # ASSUMPTION switch: store-night cost falls pro rata with hours
    nights_per_week: int = 7
    night_shift: float = 0.0          # ASSUMPTION: share of a closed night's orders that move to open nights
    demand_change: float = 0.0        # ASSUMPTION: +/- share applied to the forecast
    rider_per_order: float | None = None      # None = measured
    packaging_per_order: float | None = None  # None = measured
    store_cost_per_night: float = 2300.0      # cost sheet


def simulate(inputs, comps, sc: Scenario):
    """inputs: Stage 10 engine inputs (one row per city). comps: per-order components per
    city and experiment group (data.components()). Returns one row per city."""
    if not 1 <= sc.close_hour <= 4:
        raise ValueError("close_hour must be 1-4 (night is 00:00-04:00 IST)")
    if not 0 <= sc.fee <= MEASURED_FEE:
        raise ValueError("fee must be between ₹0 and ₹25: other values were never tested")
    c = comps.set_index(["city", "experiment_group"])
    rows = []
    for city, r in inputs.iterrows():
        k = int(sc.stores.get(city, 4))
        lift = float(r[f"lift_{sc.lift}"])
        base = float(r["forecast_orders_4wk"])                  # Stage 8, nothing changes
        free_now, paid_now = base * r["free_share"], base * (1 - r["free_share"])
        free_paying = free_now / (1 + lift)                      # free group if it paid ₹25 (measured lift removed)
        paid_free = paid_now * (1 + lift)                        # control group if delivery were free
        groups = []
        for g, now, at0, at25, fee_now in [("free_delivery", free_now, free_now, free_paying, 0.0),
                                            ("control", paid_now, paid_free, paid_now, MEASURED_FEE)]:
            p = c.loc[(city, g)]
            goods = p["net_revenue_per_order"] - fee_now          # net revenue without the delivery fee
            if sc.offer == "current":
                orders, fee = now, fee_now
            elif sc.offer == "uniform":
                t = sc.fee / MEASURED_FEE                         # ASSUMPTION: straight line between ₹0 and ₹25
                orders, fee = at0 + (at25 - at0) * t, sc.fee
            elif sc.offer == "free_group":                        # only the previously free group pays `fee`; control keeps ₹25
                if g == "control":
                    orders, fee = now, fee_now
                else:
                    t = sc.fee / MEASURED_FEE                     # ASSUMPTION: straight line between ₹0 and ₹25
                    orders, fee = at0 + (at25 - at0) * t, sc.fee
            else:
                raise ValueError(sc.offer)
            groups.append(dict(orders=orders, nr=goods + fee,
                               rider=p["rider_per_order"] if sc.rider_per_order is None else sc.rider_per_order,
                               pack=p["packaging_per_order"] if sc.packaging_per_order is None else sc.packaging_per_order,
                               refund=p["refund_loss_per_order"]))
        n_stores = float(r["night_stores"])
        store_factor = 0.0 if k == 0 else (k + (n_stores - k) * sc.store_retention) / n_stores
        night_factor = sc.nights_per_week / 7 + sc.night_shift * (1 - sc.nights_per_week / 7)
        kept = sum(float(r[f"hour_share_{h}"]) for h in range(sc.close_hour))
        hour_factor = kept + sc.hour_shift * (1 - kept)
        scale = store_factor * night_factor * hour_factor * (1 + sc.demand_change)
        orders = sum(g["orders"] for g in groups) * scale
        net_revenue = sum(g["orders"] * g["nr"] for g in groups) * scale
        rider = sum(g["orders"] * g["rider"] for g in groups) * scale
        pack = sum(g["orders"] * g["pack"] for g in groups) * scale
        refund = sum(g["orders"] * g["refund"] for g in groups) * scale
        store_nights = k * sc.nights_per_week * WEEKS
        cost_per_sn = sc.store_cost_per_night * (sc.close_hour / 4 if sc.cost_by_hours else 1)
        store_cost = store_nights * cost_per_sn
        margin = net_revenue - rider - pack - refund
        cm = margin - store_cost
        m_per = margin / orders if orders else np.nan
        per_sn = orders / store_nights if store_nights else np.nan
        be = cost_per_sn / m_per if orders and m_per > 0 else np.nan
        rows.append({"city": city, "night_stores": k, "store_nights": store_nights, "orders": orders,
                     "net_revenue": net_revenue, "rider_cost": rider, "packaging_cost": pack, "refund_loss": refund,
                     "margin_before_store_cost": margin, "store_cost": store_cost, "cost_per_store_night": cost_per_sn, "contribution_margin": cm,
                     "margin_per_order": m_per, "orders_per_store_night": per_sn, "break_even_per_store_night": be,
                     "busiest_ever": float(r["max_orders_per_store_night"]),
                     "beyond_observed": bool(k and per_sn > r["max_orders_per_store_night"])})
    return pd.DataFrame(rows)


# The ten Stage 10 presets, expressed as simulator settings (same names as reports/stage10/preset_scenarios.csv).
_ALL = lambda k: {c: k for c in CITIES}  # noqa: E731
PRESETS = {
    "0. Nothing changes (Stage 8 forecast)": {},
    "1. Stop free delivery (everyone pays 25)": {"offer": "uniform", "fee": 25.0},
    "2. Free delivery for everyone": {"offer": "uniform", "fee": 0.0},
    "3. Close one store per city (3 stores, all orders kept)": {"stores": _ALL(3)},
    "4. Two stores per city (all orders kept)": {"stores": _ALL(2)},
    "5. Close at 03:00 (cost sheet: store cost unchanged)": {"close_hour": 3},
    "6. Close at 03:00 (what-if: store cost falls pro rata)": {"close_hour": 3, "cost_by_hours": True},
    "7. Stop free delivery + 3 stores per city": {"offer": "uniform", "fee": 25.0, "stores": _ALL(3)},
    "8. Stop night delivery entirely": {"stores": _ALL(0)},
    "9. Combined: stop free delivery, Mumbai 3 stores, pause Gurugram + Hyderabad nights":
        {"offer": "uniform", "fee": 25.0, "stores": {"Bengaluru": 4, "Mumbai": 3, "Gurugram": 0, "Hyderabad": 0}},
}


def preset(name):
    return Scenario(**PRESETS[name])


CUSTOM = "Custom (your own settings)"          # the Decision simulator's label for settings that match no preset


def scenario_from_widgets(s):
    """The Decision simulator's widget values (keys sim_*) -> Scenario. Used by the simulator page itself and by Ask the
    Data, so both read one selection the same way."""
    return Scenario(
        stores={c: int(s[f"sim_stores_{c}"]) for c in CITIES}, offer=s["sim_offer"], fee=float(s["sim_fee"]),
        lift=s["sim_lift"], store_retention=s["sim_ret"] / 100, close_hour=int(s["sim_close"]), hour_shift=s["sim_hshift"] / 100,
        cost_by_hours=bool(s["sim_cbh"]), nights_per_week=int(s["sim_nights"]), night_shift=s["sim_nshift"] / 100,
        demand_change=s["sim_demand"] / 100, rider_per_order=float(s["sim_rider"]) if s["sim_rider_on"] else None,
        packaging_per_order=float(s["sim_pack"]) if s["sim_pack_on"] else None, store_cost_per_night=float(s["sim_store_cost"]))


# ============================================================================ the Flip Point
FLIP_PERIODS = {"recent": (13, 16), "since_launch": (9, 16)}


def flip_point(store_nights, daily, weeks=(13, 16), fee="observed", lift=0.0, store_cost=2300.0,
               rider_per_order=None, packaging_per_order=None):
    """Break-even demand transfer when night stores close.

    For each city and each number of stores kept (busiest stores kept first, by orders in the
    period), solve for r*, the share of the closed stores' orders that must move to the kept
    stores for the city's night contribution margin to reach zero:

        m * (O_k + r* * O_c) = store_cost * S * N    ->    r* = (store_cost * S * N / m - O_k) / O_c

    m  = contribution margin per order before the store-night cost, over the period
         (net revenue - rider - packaging - 22% refund loss: the approved definition, unchanged)
    S  = stores kept, N = nights in the period, O_k / O_c = orders at kept / closed stores.
    The store-night cost enters only through store_cost * S * N, never through m, so it is
    not counted twice.

    fee = "observed": the fee mix that actually ran (half the customers had free delivery).
    fee = "uniform25": everyone pays ₹25. m becomes the control group's margin per order, and
          the free group's orders lose the measured lift (orders / (1 + lift)), as in simulate().
    rider/packaging overrides replace the measured per-order costs in m.

    This is a break-even condition, not a forecast of how many customers would move.
    """
    w0, w1 = weeks
    sn = store_nights[store_nights["week"].between(w0, w1)]
    d = daily[daily["week"].between(w0, w1) & (daily["slot"] == "night")]
    rows = []
    for city, g in sn.groupby("city"):
        dc = d[d["city"] == city]
        orders = dc["orders"].sum()
        margin = (dc["contribution_margin"] + dc["store_night_cost"]).sum()
        rider = dc["rider_cost"].sum() / orders
        pack = dc["packaging_cost"].sum() / orders
        if fee == "uniform25":
            ctl, free = dc[dc.experiment_group == "control"], dc[dc.experiment_group == "free_delivery"]
            m = (ctl["contribution_margin"] + ctl["store_night_cost"]).sum() / ctl["orders"].sum()
            volume = (ctl["orders"].sum() + free["orders"].sum() / (1 + lift)) / orders
        else:
            m = margin / orders
            volume = 1.0
        if rider_per_order is not None:
            m += rider - rider_per_order
        if packaging_per_order is not None:
            m += pack - packaging_per_order
        per_store = g.groupby("store_id")["orders"].sum().sort_values(ascending=False) * volume
        nights = g["date"].nunique()
        n_stores = len(per_store)
        avg_sn = g["orders"].mean()                                            # in the period
        max_sn = store_nights.loc[store_nights["city"] == city, "orders"].max()  # busiest since launch
        for s in range(n_stores, 0, -1):
            o_k, o_c = per_store.iloc[:s].sum(), per_store.iloc[s:].sum()
            need = store_cost * s * nights / m if m > 0 else float("inf")     # orders needed at kept stores
            if o_c == 0:
                r, status = float("nan"), ("No closure" if o_k < need else "No closure, profitable")
            else:
                r = (need - o_k) / o_c
                status = ("Already profitable" if r <= 0 else "Possible" if r <= 1 else "Not possible")
            rows.append({"city": city, "stores_kept": s, "stores_closed": n_stores - s, "nights": nights,
                         "orders_kept": o_k, "orders_closed": o_c, "margin_per_order": m,
                         "orders_needed": need, "break_even_per_store_night": store_cost / m if m > 0 else float("inf"),
                         "required_transfer": r, "status": status,
                         "kept_store_ids": ", ".join(per_store.index[:s]),
                         "avg_orders_per_store_night": avg_sn, "max_orders_per_store_night": max_sn})
    return pd.DataFrame(rows)


def flip_cm(row, retention, store_cost=2300.0):
    """Night CM over the period if the kept stores keep `retention` of the closed stores' orders."""
    orders = row["orders_kept"] + retention * row["orders_closed"]
    return row["margin_per_order"] * orders - store_cost * row["stores_kept"] * row["nights"]
