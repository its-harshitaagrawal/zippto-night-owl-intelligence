"""
Zippto Night Owl - on-time rate against a common 10-minute benchmark.

The approved on-time rate measures each order against its own promise: 15 minutes at night,
10 minutes by day. Those two rates use different thresholds. This script adds a second,
separately labelled measure: the share of orders delivered within 10 minutes, for night and day
alike. The approved definition (is_on_time) is not changed.

Source: the private star-schema model (data/model/night_owl.duckdb), delivered orders since launch.
Output: reports/ontime/on_time_benchmark.csv, aggregated to city x slot x experiment group
(smallest cell is well over the k=10 suppression threshold; no IDs).

Run from the project root:
    python src/ontime_benchmark.py
"""
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "reports" / "ontime" / "on_time_benchmark.csv"
K = 10

SQL = """
select city, slot, experiment_group,
       count(*)                                         as orders,
       sum(is_on_time::int)                             as on_time_orders,     -- approved: within own promise
       sum((delivered_minutes <= 10)::int)              as within_10_orders,   -- common 10-minute benchmark
       sum(delivered_minutes)                           as delivered_minutes_sum,
       min(promised_minutes)                            as promise_min,
       max(promised_minutes)                            as promise_max
from fact_orders
where is_since_launch
group by 1, 2, 3
order by 1, 2, 3
"""


def main():
    if not DB.exists():
        sys.exit("Private model not found (data/model/night_owl.duckdb). Run src/build_model.py first.")
    con = duckdb.connect(str(DB), read_only=True)
    t = con.execute(SQL).df()
    con.close()
    assert (t.promise_min == t.promise_max).all(), "one promise per slot expected"
    assert t.orders.min() >= K, "small cell"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    t.to_csv(OUT, index=False)
    g = t.groupby("slot")[["orders", "on_time_orders", "within_10_orders", "delivered_minutes_sum"]].sum()
    print("Since launch, all cities and groups")
    for s, r in g.iterrows():
        promise = int(t.loc[t.slot == s, "promise_min"].iloc[0])
        print(f"  {s:5}  promise {promise} min: on time {r.on_time_orders / r.orders:.2%}  |  "
              f"within 10 min: {r.within_10_orders / r.orders:.2%}  |  average {r.delivered_minutes_sum / r.orders:.2f} min")
    print(f"Smallest cell: {t.orders.min():,} orders. Wrote {OUT.relative_to(ROOT)} ({len(t)} rows)")


if __name__ == "__main__":
    main()
