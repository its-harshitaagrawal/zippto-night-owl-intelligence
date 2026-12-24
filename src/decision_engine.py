"""
Zippto Night Owl - Stage 10: the Night Owl Decision Intelligence Engine.

Run from the project root, after Stages 3-8:
    python src/decision_engine.py

The dashboard uses recommend() directly, and dashboard/simulator.py is tested to give
exactly the same scenario results as simulate() below (tests/test_dashboard.py).

Parts:
  1. Measured inputs   - per-city demand, margins, hour mix and store volumes (SQL + Stage 6/8 reports)
  2. Simulator         - what happens to the next 4 weeks if we change stores, hours or the offer
  3. Recommendations   - SCALE / OPTIMISE / INVESTIGATE / EXIT CANDIDATE, from written rules
  4. Hour actions      - KEEP / CUT for every city x night hour
  5. Customer value    - what each night segment is worth per city

Honesty rules built into the code:
  * Only levers the data measured get a "measured" label: the 25 fee vs free delivery
    (randomised experiment) and the forecast demand (Stage 8).
  * Levers the data never tested (closing stores, closing hours, what customers do then)
    are explicit ASSUMPTION parameters with visible defaults, never hidden constants.
  * Any scenario that would make stores busier than the busiest store-night ever
    observed in that city is flagged, because the data cannot say whether that works.
"""
import re
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data" / "model"
REPORTS = ROOT / "reports"
OUT = REPORTS / "stage10"
INPUT_SQL = ROOT / "sql" / "stage10_engine_inputs.sql"
ASK_SQL = ROOT / "sql" / "stage10_ask_night_owl.sql"

CITIES = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]
STORE_NIGHT_COST = 2300.0        # cost_sheet.json: per night-enabled store per night (flat)
NIGHT_FEE = 25.0                 # control customers' night fee (every control night order paid exactly 25)
NIGHT_HOURS = 4                  # 00:00-03:59 IST
WEEKS = 4                        # forecast horizon (Stage 8, weeks 17-20)
T, C = "free_delivery", "control"

# Default simulator settings = "nothing changes" (reproduces the Stage 8 expected loss).
DEFAULTS = {
    "stores": {c: 4 for c in CITIES},  # night stores open per city (0 = night delivery stopped)
    "close_hour": 4,                   # last hour served ends here: 4 = 04:00 (today), 1 = 01:00
    "offer": "current",                # current (half free) / none (everyone pays 25) / all (everyone free)
    "lift": "late",                    # free-delivery lift: late (weeks 13-16) or whole (weeks 9-16)
    "store_retention": 1.0,            # ASSUMPTION: share of a closed store's orders kept by the others
    "hour_shift": 0.0,                 # ASSUMPTION: share of cut-hour orders that move to open hours
    "cost_mode": "fixed",              # fixed = cost sheet (2,300 per night); by_hours = what-if pro-rata
}


# --------------------------------------------------------------------------
# 1. Measured inputs
# --------------------------------------------------------------------------
def run_named_sql(path, con):
    text = Path(path).read_text(encoding="utf-8")
    blocks = re.split(r"^-- name: (\w+)\s*$", text, flags=re.M)[1:]
    out = {}
    for name, sql in zip(blocks[::2], blocks[1::2]):
        try:
            out[name] = con.execute(sql).df()
        except duckdb.Error as err:
            raise RuntimeError(f"SQL query '{name}' failed: {err}") from err
    return out


def load_inputs(con=None):
    """One row per city with every measured number the engine needs."""
    own = con is None
    con = con or duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    q = run_named_sql(INPUT_SQL, con)
    if own:
        con.close()
    g = q["city_group_margin"].pivot(index="city", columns="experiment_group")
    inp = pd.DataFrame({
        "orders_control": g[("night_orders", C)],
        "orders_free": g[("night_orders", T)],
        "margin_control": g[("margin_before_store_cost", C)],   # pays the 25 fee
        "margin_free": g[("margin_before_store_cost", T)],      # pays 0
    })
    assert (g[("delivery_fee", C)] == NIGHT_FEE).all() and (g[("delivery_fee", T)] == 0).all()
    inp["free_share"] = inp["orders_free"] / (inp["orders_free"] + inp["orders_control"])
    hrs = q["city_hour_orders"].pivot(index="city", columns="ist_hour", values="night_orders")
    for h in range(NIGHT_HOURS):
        inp[f"hour_share_{h}"] = hrs[h] / hrs.sum(axis=1)
    sn = q["city_store_nights"].set_index("city")
    inp["night_stores"] = sn["night_stores"]
    inp["avg_orders_per_store_night"] = sn["avg_orders_per_store_night"]
    inp["max_orders_per_store_night"] = sn["max_orders_per_store_night"]
    tr = q["city_trend"].set_index("city")
    inp["trend_pct"] = tr["orders_weeks_13_16"] / tr["orders_weeks_9_12"] - 1
    fc = pd.read_csv(REPORTS / "stage8" / "forecast_4wk_totals.csv").set_index("city")
    inp["forecast_orders_4wk"] = fc["forecast_orders_4wk"]          # Stage 8, "nothing changes"
    inp["stage8_expected_cm_4wk"] = fc["expected_night_cm_4wk"]
    lifts = pd.read_csv(REPORTS / "stage6" / "early_vs_late.csv").iloc[0]
    eff = pd.read_csv(REPORTS / "stage6" / "effects.csv").set_index("metric")
    inp["lift_late"] = float(lifts["lift_weeks_13_16"])                                     # Stage 6
    inp["lift_whole"] = float(eff.loc["Night orders per assigned user", "relative_lift"])   # Stage 6 / Q12
    return inp.loc[CITIES]


# --------------------------------------------------------------------------
# 2. Simulator
# --------------------------------------------------------------------------
def simulate(inp, **changes):
    """Next-4-weeks night economics per city under a scenario. Any setting not
    passed keeps its DEFAULTS value. Returns one row per city."""
    s = {**DEFAULTS, **changes}
    s["stores"] = {**DEFAULTS["stores"], **changes.get("stores", {})}
    rows = []
    for city, r in inp.iterrows():
        k = int(s["stores"][city])
        lift = r[f"lift_{s['lift']}"]
        base = r["forecast_orders_4wk"]
        free_now, paid_now = base * r["free_share"], base * (1 - r["free_share"])
        free_no_offer = free_now / (1 + lift)                      # remove the measured lift
        m_free_pays = r["margin_free"] + NIGHT_FEE                 # same baskets, fee added back
        m_paid_free = r["margin_control"] - NIGHT_FEE              # same baskets, fee removed
        if s["offer"] == "current":
            parts = [(free_now, r["margin_free"]), (paid_now, r["margin_control"])]
        elif s["offer"] == "none":
            parts = [(free_no_offer, m_free_pays), (paid_now, r["margin_control"])]
        elif s["offer"] == "all":
            parts = [(free_now, r["margin_free"]), (paid_now * (1 + lift), m_paid_free)]
        else:
            raise ValueError(f"unknown offer {s['offer']!r}")
        orders = sum(o for o, _ in parts)
        margin_pool = sum(o * m for o, m in parts)
        m_avg = margin_pool / orders if orders else 0.0
        # hours: orders after close_hour are lost unless a share moves earlier (assumption)
        kept_share = sum(r[f"hour_share_{h}"] for h in range(s["close_hour"]))
        hour_factor = kept_share + s["hour_shift"] * (1 - kept_share)
        # stores: closing stores loses (1 - retention) of the closed stores' orders (assumption)
        store_factor = 0.0 if k == 0 else (k + (r["night_stores"] - k) * s["store_retention"]) / r["night_stores"]
        orders *= hour_factor * store_factor
        store_nights = k * 7 * WEEKS
        cost_per_store_night = STORE_NIGHT_COST * (s["close_hour"] / NIGHT_HOURS if s["cost_mode"] == "by_hours" else 1)
        store_cost = store_nights * cost_per_store_night
        cm = orders * m_avg - store_cost
        per_sn = orders / store_nights if store_nights else np.nan
        be = cost_per_store_night / m_avg if m_avg > 0 else np.inf
        rows.append({"city": city, "night_stores": k, "orders_4wk": orders, "store_nights": store_nights,
                     "orders_per_store_night": per_sn, "margin_per_order_before_store_cost": m_avg,
                     "margin_before_store_cost": orders * m_avg, "store_cost": store_cost, "night_cm_4wk": cm,
                     "break_even_per_store_night": be if k else np.nan,
                     "share_of_break_even": per_sn / be if k else np.nan,
                     "busier_than_ever_observed": bool(k and per_sn > r["max_orders_per_store_night"])})
    return pd.DataFrame(rows)


PRESETS = {
    "0. Nothing changes (Stage 8 forecast)": {},
    "1. Stop free delivery (everyone pays 25)": {"offer": "none"},
    "2. Free delivery for everyone": {"offer": "all"},
    "3. Close one store per city (3 stores, all orders kept)": {"stores": {c: 3 for c in CITIES}},
    "4. Two stores per city (all orders kept)": {"stores": {c: 2 for c in CITIES}},
    "5. Close at 03:00 (cost sheet: store cost unchanged)": {"close_hour": 3},
    "6. Close at 03:00 (what-if: store cost falls pro rata)": {"close_hour": 3, "cost_mode": "by_hours"},
    "7. Stop free delivery + 3 stores per city": {"offer": "none", "stores": {c: 3 for c in CITIES}},
    "8. Stop night delivery entirely": {"stores": {c: 0 for c in CITIES}},
    "9. Combined: stop free delivery, Mumbai 3 stores, pause Gurugram + Hyderabad nights":
        {"offer": "none", "stores": {"Bengaluru": 4, "Mumbai": 3, "Gurugram": 0, "Hyderabad": 0}},
}


def run_presets(inp):
    rows = []
    for name, ch in PRESETS.items():
        sim = simulate(inp, **ch)
        row = {"scenario": name, "night_orders_4wk": sim["orders_4wk"].sum(), "night_cm_4wk": sim["night_cm_4wk"].sum(),
               "any_store_busier_than_observed": bool(sim["busier_than_ever_observed"].any())}
        row.update({f"cm_{c}": v for c, v in zip(sim["city"], sim["night_cm_4wk"])})
        rows.append(row)
    out = pd.DataFrame(rows)
    out["change_vs_nothing_changes"] = out["night_cm_4wk"] - out.loc[0, "night_cm_4wk"]
    return out


# --------------------------------------------------------------------------
# 3. City recommendations
# --------------------------------------------------------------------------
RULES = {
    "SCALE": "Already at or above break-even and demand is not falling by more than 5%.",
    "OPTIMISE": "Within 25% of break-even (>= 75%), or a fix reaches break-even: stopping free delivery "
                "(measured) and/or keeping at least 2 stores, with no store busier than ever observed.",
    "EXIT CANDIDATE": "Below 50% of break-even and no such fix reaches break-even. "
                      "A candidate for a decision, not a decision.",
    "INVESTIGATE": "Everything else: between 50% and 75% of break-even with no fix found.",
}
# Fixes tried in order, smallest change first: (offer, stores)
FIXES = [("none", 4), ("current", 3), ("none", 3), ("current", 2), ("none", 2)]
FIX_TEXT = {"none": "stop free delivery", "current": "keep the current offer"}


def find_fix(inp, city, max_obs):
    """Smallest tested change that makes the city's 4-week night CM >= 0 within observed volumes."""
    for offer, k in FIXES:
        if k > inp.loc[city, "night_stores"]:
            continue
        sim = simulate(inp, offer=offer, stores={city: k}).set_index("city").loc[city]
        if sim["night_cm_4wk"] >= 0 and not sim["busier_than_ever_observed"]:
            return offer, k, sim
    return None


def recommend(inp):
    base = simulate(inp).set_index("city")
    rows = []
    for city, r in inp.iterrows():
        b = base.loc[city]
        fix = find_fix(inp, city, r["max_orders_per_store_night"])
        share, trend = b["share_of_break_even"], r["trend_pct"]
        fix_text = ""
        if fix:
            offer, k, sim = fix
            change = FIX_TEXT[offer] + ("" if k == r["night_stores"] else f" and run {k} night stores instead of "
                                        f"{int(r['night_stores'])}")
            fix_text = (f" Smallest fix found: {change}. That gives {sim['orders_per_store_night']:.1f} orders per "
                        f"store-night (busiest ever seen: {r['max_orders_per_store_night']:.0f}) and "
                        f"Rs {sim['night_cm_4wk']:,.0f} night CM in 4 weeks.")
            if k < r["night_stores"]:
                fix_text += " Untested: assumes customers of a closed store order from the others."
        if share >= 1 and trend >= -0.05:
            label, why = "SCALE", f"At {share:.0%} of break-even and demand change {trend:+.1%}."
        elif share >= 0.75 or fix:
            label = "OPTIMISE"
            why = f"At {share:.0%} of break-even." + (fix_text or " No tested fix closes the gap.")
        elif share < 0.5:
            label = "EXIT CANDIDATE"
            two = simulate(inp, offer="none", stores={city: 2}).set_index("city").loc[city]
            why = (f"At {share:.0%} of break-even. Even after stopping free delivery and running only 2 stores with "
                   f"every order kept, a store would need {two['orders_per_store_night']:.1f} orders a night, more "
                   f"than the busiest night ever seen ({r['max_orders_per_store_night']:.0f}).")
        else:
            label, why = "INVESTIGATE", f"At {share:.0%} of break-even with no tested fix."
        rows.append({"city": city, "recommendation": label, "share_of_break_even": share, "demand_trend": trend,
                     "forecast_night_cm_4wk": b["night_cm_4wk"], "fix_offer": fix[0] if fix else None,
                     "fix_stores": fix[1] if fix else None, "fix_night_cm_4wk": fix[2]["night_cm_4wk"] if fix else None,
                     "reason": why})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# 4. City x hour actions
# --------------------------------------------------------------------------
def hour_actions(con=None):
    """Value of keeping each night hour open, per store-night, under both cost views."""
    own = con is None
    con = con or duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)
    q = run_named_sql(INPUT_SQL, con)
    if own:
        con.close()
    h = q["city_hour_orders"].merge(q["city_store_nights"][["city", "store_nights"]], on="city")
    h["orders_per_store_night"] = h["night_orders"] / h["store_nights"]
    h["margin_per_store_night"] = h["orders_per_store_night"] * h["margin_before_store_cost"]
    h["store_cost_per_hour"] = STORE_NIGHT_COST / NIGHT_HOURS
    h["value_cost_fixed"] = h["margin_per_store_night"]                       # cost sheet: closing saves nothing
    h["value_cost_by_hours"] = h["margin_per_store_night"] - h["store_cost_per_hour"]
    h["action_cost_fixed"] = np.where(h["value_cost_fixed"] > 0, "KEEP", "CUT")
    h["action_cost_by_hours"] = np.where(h["value_cost_by_hours"] > 0, "KEEP", "CUT")
    return h


# --------------------------------------------------------------------------
# 5. Customer value
# --------------------------------------------------------------------------
def customer_value():
    cust = pd.read_csv(REPORTS / "stage7" / "customer_table.csv")
    nc = cust[cust["night_orders"] > 0]
    g = nc.groupby(["city", "segment"])
    v = pd.DataFrame({"customers": g.size(), "night_orders": g["night_orders"].sum(),
                      "night_margin_before_store_cost": g["night_var_margin"].sum(),
                      "night_cm": g["night_cm"].sum(),
                      "day_cm_per_customer": g["post_day_cm"].mean()}).reset_index()
    v["night_margin_per_customer"] = v["night_margin_before_store_cost"] / v["customers"]
    v["share_of_city_night_margin"] = v["night_margin_before_store_cost"] / \
        v.groupby("city")["night_margin_before_store_cost"].transform("sum")
    return v


# --------------------------------------------------------------------------
# 6. Ask Night Owl: approved questions only
# --------------------------------------------------------------------------
FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|ATTACH|DETACH|COPY|INSTALL|LOAD|PRAGMA|SET|EXPORT|"
                       r"IMPORT|CALL|CHECKPOINT|VACUUM|GRANT)\b", re.I)


def approved_questions():
    """Parse sql/stage10_ask_night_owl.sql into {key: (question, sql, takes_city)}."""
    text = ASK_SQL.read_text(encoding="utf-8")
    blocks = re.split(r"^-- name: (\w+)\s*\n-- question: (.+?)\s*$", text, flags=re.M)[1:]
    out = {}
    for key, question, sql in zip(blocks[::3], blocks[1::3], blocks[2::3]):
        body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--")).strip().rstrip(";")
        if FORBIDDEN.search(body) or ";" in body:
            raise ValueError(f"approved question {key!r} contains a forbidden statement")
        out[key] = (question, body, "$city" in body)
    return out


def ask(con, key, city=None):
    """Run one approved question. The city is passed as a bound parameter, never pasted into SQL."""
    question, sql, takes_city = approved_questions()[key]
    if takes_city:
        if city not in CITIES:
            raise ValueError(f"city must be one of {CITIES}")
        return con.execute(sql, {"city": city}).df()
    return con.execute(sql).df()


# --------------------------------------------------------------------------
# Script
# --------------------------------------------------------------------------
def inr(v):
    s = f"{abs(v):,.0f}"
    return ("-" if round(v) < 0 else "") + "Rs " + s


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(MODEL / "night_owl.duckdb"), read_only=True)

    print("\nStep 1 - measured inputs per city")
    inp = load_inputs(con)
    for city, r in inp.iterrows():
        print(f"  {city}: forecast {r['forecast_orders_4wk']:,.0f} night orders in 4 weeks; free-delivery share "
              f"{r['free_share']:.1%}; margin before store cost {r['margin_control']:.2f} (pays 25) / "
              f"{r['margin_free']:.2f} (free); demand change wk13-16 vs 9-12 {r['trend_pct']:+.1%}; "
              f"busiest store-night {r['max_orders_per_store_night']:.0f}")
    print(f"  Free-delivery lift: late (weeks 13-16) {inp['lift_late'].iloc[0]:.2%}, "
          f"whole period {inp['lift_whole'].iloc[0]:.2%}")

    print("\nStep 2 - simulator check: 'nothing changes' must equal the Stage 8 expected loss")
    base = simulate(inp).set_index("city")
    for city in CITIES:
        a, b = base.loc[city, "night_cm_4wk"], inp.loc[city, "stage8_expected_cm_4wk"]
        assert abs(a - b) < 0.01, f"{city}: simulator {a} vs Stage 8 {b}"
        print(f"  OK   {city}: {inr(a)} = Stage 8 {inr(b)}")

    print("\nStep 3 - preset scenarios (next 4 weeks, all cities)")
    pre = run_presets(inp)
    for r in pre.itertuples():
        flag = "  [stores busier than ever observed]" if r.any_store_busier_than_observed else ""
        print(f"  {r.scenario:<58} night CM {inr(r.night_cm_4wk):>14}  change {inr(r.change_vs_nothing_changes):>13}{flag}")

    print("\nStep 4 - city recommendations")
    rec = recommend(inp)
    for r in rec.itertuples():
        print(f"  {r.city}: {r.recommendation}. {r.reason}")

    print("\nStep 5 - city x hour actions (value per store-night of keeping the hour open)")
    ha = hour_actions(con)
    for cost_mode, col, act in [("cost sheet (fixed store cost)", "value_cost_fixed", "action_cost_fixed"),
                                ("what-if (store cost by hours)", "value_cost_by_hours", "action_cost_by_hours")]:
        cut = ha[ha[act] == "CUT"]
        print(f"  {cost_mode}: {len(ha) - len(cut)} KEEP, {len(cut)} CUT"
              + (": " + ", ".join(f"{c} {h:02d}h" for c, h in zip(cut["city"], cut["ist_hour"])) if len(cut) else ""))

    print("\nStep 6 - customer value (night customers, 8 weeks since launch)")
    cv = customer_value()
    tot = cv.groupby("segment")[["customers", "night_margin_before_store_cost"]].sum()
    for seg, r in tot.iterrows():
        print(f"  {seg}: {r['customers']:,.0f} customers, night margin before store cost {inr(r['night_margin_before_store_cost'])}")

    print("\nStep 7 - Ask Night Owl: run every approved question")
    qs = approved_questions()
    for key, (question, _, takes_city) in qs.items():
        df = ask(con, key, "Hyderabad" if takes_city else None)
        print(f"  OK   {key}: {len(df)} rows - {question}")
    con.close()

    print("\nStep 8 - save tables")
    for name, df in [("inputs", inp.reset_index()), ("baseline_simulation", base.reset_index()),
                     ("preset_scenarios", pre), ("city_recommendations", rec), ("hour_actions", ha),
                     ("customer_value", cv)]:
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"  reports/stage10/{name}.csv")
    print("\nStage 10 engine complete.")


if __name__ == "__main__":
    main()
