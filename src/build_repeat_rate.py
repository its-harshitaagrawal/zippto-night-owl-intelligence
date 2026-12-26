"""
Build data/public/repeat_rate.csv: the night repeat rate, pre-computed for the dashboard's filters.

Definition (approved Stage 5 Q8, unchanged, applied inside the selection):
    of customers with at least 1 delivered night order in the selected city, experiment group,
    night hour band and weeks, the share with 2 or more delivered night orders in that same selection.

One row per city x experiment group x night band selection (00-02, 02-04, or both) x week range
(weeks w0..w1 with 9 <= w0 <= w1 <= 16). Only customer COUNTS are published, never IDs.

Rows for different cities, or different groups, may be added together ONLY because every night
customer orders in exactly one city and one experiment group. This script checks that and stops
if it is ever untrue. Bands and week ranges are not additive (a customer can order in both),
so every band selection and week range has its own row.

Suppression: a row is suppressed (counts blank) if it has fewer than K customers, or fewer than K
repeaters or non-repeaters, so no small group's behaviour can be read off.

Reads the private model (data/model/night_owl.duckdb). Run: python src/build_repeat_rate.py
"""
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "data" / "public" / "repeat_rate.csv"
K = 10
BANDS = {"00-04": (0, 3), "00-02": (0, 1), "02-04": (2, 3)}   # night hours 0-3 IST; "00-04" = both night bands
FIRST_WEEK, LAST_WEEK = 9, 16


def build(con):
    orders = con.sql("""
        select customer_id, city, experiment_group, week, ist_hour
        from fact_orders
        where is_night and is_since_launch
    """).df()
    per_customer = orders.groupby("customer_id").agg(cities=("city", "nunique"), groups=("experiment_group", "nunique"))
    if (per_customer.cities > 1).any() or (per_customer.groups > 1).any():
        raise SystemExit("Some night customers order in more than one city or group: rows cannot be added together. "
                         "Pre-compute every city/group combination instead.")
    rows = []
    for band, (h0, h1) in BANDS.items():
        b = orders[orders.ist_hour.between(h0, h1)]
        for w0 in range(FIRST_WEEK, LAST_WEEK + 1):
            for w1 in range(w0, LAST_WEEK + 1):
                sel = b[b.week.between(w0, w1)]
                n = sel.groupby(["city", "experiment_group", "customer_id"]).size()
                agg = n.groupby(["city", "experiment_group"]).agg(customers="size", repeat_customers=lambda s: int((s >= 2).sum()))
                for (city, group), r in agg.iterrows():
                    rows.append({"city": city, "experiment_group": group, "band": band, "week_from": w0, "week_to": w1,
                                 "customers": int(r.customers), "repeat_customers": int(r.repeat_customers)})
    t = pd.DataFrame(rows)
    # every city x group x band x range must exist, even if empty
    full = pd.MultiIndex.from_product([sorted(orders.city.unique()), sorted(orders.experiment_group.unique()), list(BANDS),
                                       [(a, z) for a in range(FIRST_WEEK, LAST_WEEK + 1) for z in range(a, LAST_WEEK + 1)]])
    idx = pd.DataFrame([(c, g, b, a, z) for c, g, b, (a, z) in full],
                       columns=["city", "experiment_group", "band", "week_from", "week_to"])
    t = idx.merge(t, how="left").fillna({"customers": 0, "repeat_customers": 0})
    small = (t.customers < K) | (t.repeat_customers < K) | (t.customers - t.repeat_customers < K)
    t["suppressed"] = small
    t["customers"] = t["customers"].astype("Int64").mask(small)
    t["repeat_customers"] = t["repeat_customers"].astype("Int64").mask(small)
    return t.sort_values(["band", "week_from", "week_to", "city", "experiment_group"]).reset_index(drop=True)


def main():
    con = duckdb.connect(str(DB), read_only=True)
    t = build(con)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    t.to_csv(OUT, index=False)
    allrow = t[(t.band == "00-04") & (t.week_from == FIRST_WEEK) & (t.week_to == LAST_WEEK)]
    c, r = int(allrow.customers.sum()), int(allrow.repeat_customers.sum())
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(t)} rows, {int(t.suppressed.sum())} suppressed (k={K}).")
    print(f"Unfiltered check: {r:,} of {c:,} night customers repeated = {100 * r / c:.2f}%")


if __name__ == "__main__":
    main()
