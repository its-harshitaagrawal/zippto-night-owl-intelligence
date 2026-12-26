"""
Zippto Night Owl - independent check of the Flip Point (dashboard/simulator.py: flip_point).

The dashboard computes the Flip Point from the public, aggregated files in data/public/.
This script recomputes it a second way, in SQL, straight from the private star-schema model
(data/model/night_owl.duckdb, order level), and compares the two.

Flip Point: for each city and each number of stores kept (busiest stores kept first, by night
orders in the period), the share r* of the closed stores' orders that must move to the kept
stores for the city's night contribution margin to reach zero:

    r* = (2300 * S * N / m - O_k) / O_c
    m   = (contribution_margin + store_night_cost) / orders   (margin before the store-night cost)

Run from the project root:
    python src/flip_point_check.py
Writes reports/flip_point/flip_point_weeks13_16.csv and reports/flip_point/reconciliation.csv.
"""
import logging
import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "reports" / "flip_point"
STORE_COST = 2300.0

SQL = """
with per_store as (                         -- night orders per store in weeks 13-16
    select city, store_id, count(*) as orders
    from fact_orders
    where is_night and week between ? and ?
    group by 1, 2
),
city as (                                   -- margin before store cost, and nights, per city
    select city,
           sum(contribution_margin + store_night_cost) / count(*) as m,
           count(distinct ist_date) as nights
    from fact_orders
    where is_night and week between ? and ?
    group by 1
),
ranked as (
    select p.*, row_number() over (partition by city order by orders desc, store_id) as rnk,
           count(*) over (partition by city) as n_stores
    from per_store p
),
kept as (                                   -- every possible number of stores kept, 1..n-1
    select r.city, k.s, r.n_stores,
           sum(case when r.rnk <= k.s then r.orders else 0 end) as o_k,
           sum(case when r.rnk >  k.s then r.orders else 0 end) as o_c
    from ranked r
    join (select distinct rnk as s from ranked) k on k.s < r.n_stores
    group by 1, 2, 3
)
select k.city, k.s as stores_kept, k.n_stores - k.s as stores_closed, c.nights, k.o_k as orders_kept,
       k.o_c as orders_closed, c.m as margin_per_order,
       (? * k.s * c.nights / c.m - k.o_k) / k.o_c as required_transfer
from kept k join city c using (city)
order by k.city, k.s desc
"""


def model_flip_point(weeks=(13, 16), db=DB):
    w0, w1 = weeks
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(SQL, [w0, w1, w0, w1, STORE_COST]).df()
    finally:
        con.close()


def dashboard_flip_point(weeks=(13, 16)):
    logging.getLogger("streamlit").setLevel(logging.ERROR)   # quiet "no runtime" notes outside the app
    sys.path.insert(0, str(ROOT / "dashboard"))
    import data as D
    import simulator as S
    f = S.flip_point(D.public("store_nights"), D.public("orders_daily"), weeks=weeks)
    return f[f.stores_closed > 0]


def status(r):
    return "already profitable" if r <= 0 else "possible" if r <= 1 else "not possible (over 100%)"


def main():
    if not DB.exists():
        sys.exit("Private model not found (data/model/night_owl.duckdb). Run src/build_model.py first.")
    OUT.mkdir(parents=True, exist_ok=True)
    m = model_flip_point()
    d = dashboard_flip_point()
    j = m.merge(d, on=["city", "stores_kept"], suffixes=("_model", "_dashboard"))
    assert len(j) == len(m) == len(d) == 12, (len(j), len(m), len(d))
    cols = ["orders_kept", "orders_closed", "margin_per_order", "required_transfer"]
    for c in cols:
        j[c + "_diff"] = (j[c + "_model"] - j[c + "_dashboard"]).abs()
    j["match"] = (j[[c + "_diff" for c in cols]].max(axis=1) < 1e-9)
    m.assign(status=m.required_transfer.map(status)).to_csv(OUT / "flip_point_weeks13_16.csv", index=False)
    j.to_csv(OUT / "reconciliation.csv", index=False)

    print("Flip Point, weeks 13-16 (26 Oct - 22 Nov 2026), from the private model (SQL)")
    print("Share of the closed stores' night orders that must move for night CM to reach zero\n")
    piv = m.pivot(index="city", columns="stores_kept", values="required_transfer")
    piv = piv[[3, 2, 1]].rename(columns=lambda s: f"keep {s}")
    print(piv.map(lambda r: f"{r:.0%}" + ("" if r <= 1 else " (not possible)")).to_string())
    print("\nMargin per order before store cost:",
          ", ".join(f"{c} {v:.2f}" for c, v in m.groupby("city").margin_per_order.first().items()))
    print(f"\nReconciliation, dashboard (public files) vs model (order level): "
          f"{int(j.match.sum())} of {len(j)} rows match on orders kept, orders closed, margin and r*")
    print(f"Largest difference in r*: {j.required_transfer_diff.max():.2e}")
    if not j.match.all():
        sys.exit("MISMATCH")
    print("Wrote reports/flip_point/flip_point_weeks13_16.csv and reconciliation.csv")


if __name__ == "__main__":
    main()
