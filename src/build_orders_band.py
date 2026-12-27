"""
Build data/public/orders_band.csv: order totals by city x week x hour band x experiment group.

It lets the dashboard's hour-band table follow the experiment-group filter. The hourly table
(orders_hourly.csv) has no group split, because a city x week x hour x group cell can hold fewer
than 10 orders; grouping hours into the five bands keeps every cell above that threshold.

Bands (IST hour the order was placed): 00-02, 02-04, 04-11, 11-17, 17-24.
Measures are the same additive sums as the other public tables (taken as-is from fact_orders),
and the same small-cell rule applies: a row with fewer than MIN_ORDERS orders is blanked.
No identifiers are read into the output.

Reads the private model (data/model/night_owl.duckdb). Run: python src/build_orders_band.py
"""
from pathlib import Path

import duckdb
import pandas as pd

from build_public_data import MEASURES, MIN_ORDERS

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "data" / "public" / "orders_band.csv"

SQL = f"""
    SELECT city, week,
           CASE WHEN ist_hour < 2 THEN '00-02' WHEN ist_hour < 4 THEN '02-04' WHEN ist_hour < 11 THEN '04-11'
                WHEN ist_hour < 17 THEN '11-17' ELSE '17-24' END AS band,
           slot, experiment_group, is_since_launch, {MEASURES}
    FROM fact_orders GROUP BY ALL ORDER BY ALL"""


def build(con):
    df = con.execute(SQL).df()
    small = df["orders"] < MIN_ORDERS
    counts = ["orders", "on_time_orders", "refunded_orders"]
    money = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and c not in counts + ["week"]
             and df[c].dtype != bool]
    df[counts] = df[counts].astype("Int64")
    df[money] = df[money].astype("float64")
    df.loc[small, counts + money] = pd.NA
    df["suppressed"] = small
    return df


def main():
    con = duckdb.connect(str(DB), read_only=True)
    df = build(con)
    df.to_csv(OUT, index=False, float_format="%.6f")
    shown = df[~df.suppressed]
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(df):,} rows, {int(df.suppressed.sum())} suppressed "
          f"(min {MIN_ORDERS} orders); smallest published cell: {int(shown.orders.min())} orders.")


if __name__ == "__main__":
    main()
