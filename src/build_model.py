"""
Zippto Night Owl - Stage 3: build the analytical data model.

Run from the project root, after src/clean_pipeline.py:
    python src/build_model.py

Reads data/processed (Stage 2 outputs) and the raw dimension and cost files.
Writes data/model/*.csv and data/model/night_owl.duckdb (same tables, for SQL).

Contribution margin (CM), per delivered order:
    net_revenue          = 0.22 x (gmv - discount) + delivery_fee
    rider_cost           = cost_rider_by_hour[IST hour]
    packaging_cost       = 7
    store_night_cost     = 2,300 / delivered night orders of that store-night
                           (night orders only; day orders carry 0)
    cm_before_refunds    = net_revenue - rider_cost - packaging_cost - store_night_cost
                           -> "literal" official formula, sensitivity case (Option B)
    refund_margin_loss   = 0.22 x refund_amount
    contribution_margin  = cm_before_refunds - refund_margin_loss
                           -> headline measure (approved Option A)
"""
import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
PROC = ROOT / "data" / "processed"
MODEL = ROOT / "data" / "model"

STUDY_START = pd.Timestamp("2026-08-03")
STUDY_LAST_DAY = pd.Timestamp("2026-11-22")
LAUNCH_DAY = pd.Timestamp("2026-09-28")


def say(msg):
    print(f"  {msg}")


# --------------------------------------------------------------------------
# Inputs
# --------------------------------------------------------------------------
def load_inputs():
    print("\nStep 1 - load Stage 2 outputs, dimensions and cost files")
    cost = json.loads((RAW / "cost_sheet.json").read_text(encoding="utf-8"))
    rider = pd.read_csv(RAW / "cost_rider_by_hour.csv")
    assert sorted(rider["hour"]) == list(range(24)), "rider cost must cover hours 0-23"

    delivered = pd.read_csv(PROC / "orders_delivered.csv", keep_default_na=False,
                            na_values=[""], dtype={"promo_code": "string"})
    refunds = pd.read_csv(PROC / "refunds_ledger.csv")
    calendar = pd.read_csv(PROC / "store_night_calendar.csv")
    customers = pd.read_csv(RAW / "customers.csv", dtype=str)
    stores = pd.read_csv(RAW / "stores.csv", dtype=str)
    riders = pd.read_csv(RAW / "riders.csv", dtype=str)
    assignment = pd.read_csv(RAW / "experiment_assignment.csv", dtype=str)

    say(f"gross margin on goods: {cost['gross_margin_on_goods']}")
    say(f"packaging cost per order: {cost['packaging_cost_per_order']}")
    say(f"night store cost per store-night: {cost['night_store_cost_per_store_per_night_inr']:,}")
    say(f"delivered orders: {len(delivered):,} | refunds: {len(refunds):,} | "
        f"store-nights: {len(calendar):,}")
    return cost, rider, delivered, refunds, calendar, customers, stores, riders, assignment


# --------------------------------------------------------------------------
# Dimensions
# --------------------------------------------------------------------------
def build_dimensions(customers, stores, riders, assignment, rider):
    print("\nStep 2 - build dimension tables")
    dim_customers = customers.merge(assignment, on="customer_id", how="left",
                                    validate="one_to_one")
    assert dim_customers["experiment_group"].notna().all()

    dim_stores = stores.assign(night_enabled=stores["night_enabled"].map({"True": True, "False": False}))
    assert dim_stores["night_enabled"].notna().all()

    dim_experiment = assignment.copy()

    dates = pd.date_range(STUDY_START, STUDY_LAST_DAY, freq="D")
    dim_date = pd.DataFrame({
        "date": dates.date,
        "week": (dates - STUDY_START).days // 7 + 1,
        "day_of_week": dates.day_name(),
        "is_weekend": dates.day_of_week >= 5,
        "is_since_launch": dates >= LAUNCH_DAY,
        "period": np.where(dates >= LAUNCH_DAY, "post-launch (weeks 9-16)", "pre-launch (weeks 1-8)"),
    })

    def label(h):
        fmt = lambda x: f"{(x % 12) or 12} {'AM' if x % 24 < 12 else 'PM'}"
        return f"{fmt(h)}-{fmt(h + 1)}"
    dim_hour = rider.rename(columns={"rider_cost_per_order": "rider_cost"}).assign(
        hour_label=lambda d: d["hour"].map(label),
        slot=lambda d: np.where(d["hour"] <= 3, "night", "day"),
        hour_band=lambda d: pd.cut(d["hour"], [-1, 3, 5, 11, 16, 21, 23],
                                   labels=["night 00-04", "early 04-06", "morning 06-12",
                                           "afternoon 12-17", "evening 17-22", "late 22-24"]).astype(str),
    )[["hour", "hour_label", "slot", "hour_band", "rider_cost"]]

    for n, d in [("dim_customers", dim_customers), ("dim_stores", dim_stores),
                 ("dim_riders", riders), ("dim_experiment_assignment", dim_experiment),
                 ("dim_date", dim_date), ("dim_hour", dim_hour)]:
        say(f"{n}: {len(d):,} rows")
    return dim_customers, dim_stores, riders, dim_experiment, dim_date, dim_hour


# --------------------------------------------------------------------------
# Facts
# --------------------------------------------------------------------------
def build_fact_store_nights(calendar):
    print("\nStep 3 - fact_store_nights")
    f = calendar.copy()
    f["has_orders"] = f["delivered_night_orders"] > 0
    f["allocated_cost"] = np.where(f["has_orders"], f["store_night_cost"], 0.0)
    f["unallocated_cost"] = f["store_night_cost"] - f["allocated_cost"]  # zero-order nights
    say(f"store-nights: {len(f):,} | total cost: {f['store_night_cost'].sum():,.0f} | "
        f"cost on zero-order nights: {f['unallocated_cost'].sum():,.0f}")
    return f


def build_fact_orders(delivered, rider, cost, fact_store_nights):
    print("\nStep 4 - fact_orders (one row per delivered order)")
    n = len(delivered)
    gm = cost["gross_margin_on_goods"]
    o = delivered.merge(rider.rename(columns={"hour": "ist_hour", "rider_cost_per_order": "rider_cost"}),
                        on="ist_hour", how="left", validate="many_to_one")

    # Full-precision share: 2,300 / that store-night's delivered night orders.
    # (Stage 2's cost_per_delivered_order is rounded for display; not used here.)
    sn = fact_store_nights.loc[fact_store_nights["has_orders"], ["store_id", "night_date"]].assign(
        store_night_cost=fact_store_nights["store_night_cost"] / fact_store_nights["delivered_night_orders"]
    ).rename(columns={"night_date": "ist_date"})
    is_night_order = o["is_night"] & o["is_since_launch"]
    o = o.merge(sn, on=["store_id", "ist_date"], how="left", validate="many_to_one")
    # Only night orders carry the night-store cost. A day order at a night store
    # on the same date must not pick up the night's cost.
    o["store_night_cost"] = np.where(is_night_order, o["store_night_cost"], 0.0)
    assert len(o) == n, "a join changed the row count"
    assert o["rider_cost"].notna().all(), "order without rider cost"
    assert o.loc[is_night_order, "store_night_cost"].gt(0).all(), "night order without store-night cost"

    o["packaging_cost"] = cost["packaging_cost_per_order"]
    o["goods_margin"] = gm * (o["gmv"] - o["discount"])
    o["net_revenue"] = o["goods_margin"] + o["delivery_fee"]
    o["cm_before_refunds"] = (o["net_revenue"] - o["rider_cost"] - o["packaging_cost"]
                              - o["store_night_cost"])
    o["refund_margin_loss"] = gm * o["refund_amount"]
    o["contribution_margin"] = o["cm_before_refunds"] - o["refund_margin_loss"]

    cols = ["order_id", "customer_id", "store_id", "rider_id", "city", "experiment_group",
            "created_at_raw", "source_system", "created_ist", "ist_date", "week", "ist_hour",
            "slot", "is_night", "is_since_launch", "gmv", "discount", "delivery_fee",
            "promo_code", "refund_amount", "has_refund", "net_gmv", "promised_minutes",
            "delivered_minutes", "is_on_time", "goods_margin", "net_revenue", "rider_cost",
            "packaging_cost", "store_night_cost", "cm_before_refunds", "refund_margin_loss",
            "contribution_margin", "raw_row_id"]
    o = o[cols]
    say(f"rows: {len(o):,} (unchanged by joins)")
    say(f"orders carrying a store-night cost share: {int(is_night_order.sum()):,}")
    return o


def build_fact_refunds(refunds, cost):
    print("\nStep 5 - fact_refunds")
    f = refunds.copy()
    f["refund_margin_loss"] = cost["gross_margin_on_goods"] * f["refund_amount"]
    say(f"rows: {len(f):,}")
    return f


# --------------------------------------------------------------------------
# Reconciliation (pandas) and SQL cross-check
# --------------------------------------------------------------------------
def reconcile(fact_orders, fact_refunds, fact_store_nights, delivered):
    print("\nStep 6 - reconcile")
    checks = {
        "fact_orders rows = Stage 2 delivered rows": len(fact_orders) == len(delivered),
        "order_id unique": fact_orders["order_id"].is_unique,
        "GMV total unchanged by the model":
            round(fact_orders["gmv"].sum(), 2) == round(delivered["gmv"].sum(), 2),
        "refunds in fact_orders = refund ledger":
            round(fact_orders["refund_amount"].sum(), 2) == round(fact_refunds["refund_amount"].sum(), 2),
        "store-night cost allocated + zero-order nights = 896 x 2,300":
            abs(fact_orders["store_night_cost"].sum() + fact_store_nights["unallocated_cost"].sum()
                - fact_store_nights["store_night_cost"].sum()) < 0.5,
        "CM = net revenue - rider - packaging - store-night - refund loss":
            np.allclose(fact_orders["contribution_margin"],
                        fact_orders["net_revenue"] - fact_orders["rider_cost"]
                        - fact_orders["packaging_cost"] - fact_orders["store_night_cost"]
                        - fact_orders["refund_margin_loss"], atol=0.001),
        "day orders carry no store-night cost":
            (fact_orders.loc[~fact_orders["is_night"], "store_night_cost"] == 0).all(),
    }
    for name, ok in checks.items():
        say(f"{'OK  ' if ok else 'FAIL'} {name}")
    assert all(checks.values()), "reconciliation failed"


def sql_crosscheck(fact_orders, fact_store_nights):
    """Recompute money totals in DuckDB straight from Stage 2 outputs + cost files."""
    print("\nStep 7 - DuckDB cross-check (independent SQL)")
    con = duckdb.connect()
    sql = (ROOT / "sql" / "model_crosscheck.sql").read_text(encoding="utf-8")
    sql = sql.replace("{ROOT}", ROOT.as_posix())
    rows = dict(con.execute(sql).fetchall())
    con.close()

    paise = lambda s: int(round(s.sum() * 100))
    py = {
        "orders": len(fact_orders),
        "net revenue (paise)": paise(fact_orders["net_revenue"]),
        "rider cost (paise)": paise(fact_orders["rider_cost"]),
        "packaging cost (paise)": paise(fact_orders["packaging_cost"]),
        "store-night cost in calendar (paise)": paise(fact_store_nights["store_night_cost"]),
        "store-night cost allocated to orders (paise)": paise(fact_orders["store_night_cost"]),
        "refund margin loss (paise)": paise(fact_orders["refund_margin_loss"]),
        "CM before refunds (paise)": paise(fact_orders["cm_before_refunds"]),
        "contribution margin (paise)": paise(fact_orders["contribution_margin"]),
    }
    t = pd.DataFrame({"duckdb_sql": pd.Series(rows), "pandas_model": pd.Series(py)})
    # Both sides use full precision; allow 1 paisa for floating-point rounding.
    t["match"] = (t["duckdb_sql"] - t["pandas_model"]).abs() <= 1
    print(t.to_string(formatters={c: "{:,}".format for c in ["duckdb_sql", "pandas_model"]}))
    assert t["match"].all(), "DuckDB and pandas disagree"
    return t


# --------------------------------------------------------------------------
# Save
# --------------------------------------------------------------------------
def save(tables):
    print("\nStep 8 - save")
    MODEL.mkdir(parents=True, exist_ok=True)
    db_path = MODEL / "night_owl.duckdb"
    if db_path.exists():
        db_path.unlink()  # rebuild from scratch every run
    con = duckdb.connect(str(db_path))
    for name, df in tables.items():
        df.to_csv(MODEL / f"{name}.csv", index=False)
        out = df.copy()
        if "created_ist" in out:  # store IST wall-clock time, no zone, so SQL hours read as IST
            out["created_ist"] = pd.to_datetime(out["created_ist"], format="ISO8601").dt.tz_localize(None)
        for c in ["ist_date", "night_date", "date", "signup_date", "assigned_at"]:
            if c in out:
                out[c] = pd.to_datetime(out[c]).dt.date
        con.register("tmp_df", out)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM tmp_df")
        con.unregister("tmp_df")
        say(f"data/model/{name}.csv  ({len(df):,} rows)")
    con.close()
    say("data/model/night_owl.duckdb  (all tables above, for SQL)")


def main():
    cost, rider, delivered, refunds, calendar, customers, stores, riders, assignment = load_inputs()
    dims = build_dimensions(customers, stores, riders, assignment, rider)
    fact_store_nights = build_fact_store_nights(calendar)
    fact_orders = build_fact_orders(delivered, rider, cost, fact_store_nights)
    fact_refunds = build_fact_refunds(refunds, cost)
    reconcile(fact_orders, fact_refunds, fact_store_nights, delivered)
    sql_crosscheck(fact_orders, fact_store_nights)
    dim_customers, dim_stores, dim_riders, dim_experiment, dim_date, dim_hour = dims
    save({
        "fact_orders": fact_orders, "fact_refunds": fact_refunds,
        "fact_store_nights": fact_store_nights, "dim_customers": dim_customers,
        "dim_stores": dim_stores, "dim_riders": dim_riders,
        "dim_experiment_assignment": dim_experiment, "dim_date": dim_date, "dim_hour": dim_hour,
    })
    print("\nDone. All model checks passed.")


if __name__ == "__main__":
    main()
