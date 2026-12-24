"""Build the PUBLIC summary dataset used by the deployed dashboard.

Run from the project root (with the .venv activated), after Stage 3:
    python src/build_public_data.py

Source of truth: the private model data/model/night_owl.duckdb (never published).
Output: data/public/*.csv + data/public/manifest.json. These contain only aggregated
totals: no customer, rider or order identifiers, and no row-level records.

Privacy rule (small-cell suppression): any published row that summarises fewer than
MIN_ORDERS orders has every measure blanked and `suppressed` set to True. The grains
below were chosen so that, on this dataset, no row needs suppression (see manifest).

Nothing here changes an analytical definition: every column is a plain SUM (or COUNT)
of a column already computed and verified in fact_orders / fact_store_nights.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "model" / "night_owl.duckdb"
OUT = ROOT / "data" / "public"
MIN_ORDERS = 10

# Additive measures, all taken as-is from fact_orders (Stage 3).
MEASURES = """
    count(*)                            AS orders,
    sum(gmv)                            AS gmv,
    sum(discount)                       AS discount,
    sum(delivery_fee)                   AS delivery_fee,
    sum(refund_amount)                  AS refund_amount,
    sum(net_gmv)                        AS net_gmv,
    sum(goods_margin)                   AS goods_margin,
    sum(net_revenue)                    AS net_revenue,
    sum(rider_cost)                     AS rider_cost,
    sum(packaging_cost)                 AS packaging_cost,
    sum(store_night_cost)               AS store_night_cost,
    sum(cm_before_refunds)              AS cm_before_refunds,
    sum(refund_margin_loss)             AS refund_margin_loss,
    sum(contribution_margin)            AS contribution_margin,
    count(*) FILTER (WHERE is_on_time)  AS on_time_orders,
    count(*) FILTER (WHERE has_refund)  AS refunded_orders
"""

TABLES = {
    # Daily totals: filters for city, date range, week, night/day and experiment group.
    "orders_daily": f"""
        SELECT city, ist_date AS date, week, slot, experiment_group, is_since_launch, {MEASURES}
        FROM fact_orders GROUP BY ALL ORDER BY ALL""",
    # Hourly totals by week (no experiment group: that split would create cells under the threshold).
    "orders_hourly": f"""
        SELECT city, week, ist_hour AS hour, slot, is_since_launch, {MEASURES}
        FROM fact_orders GROUP BY ALL ORDER BY ALL""",
    # One row per night-enabled store per night (the 896-row calendar), with its night P&L.
    "store_nights": """
        SELECT s.store_id, s.city, s.night_date AS date, s.week,
               s.delivered_night_orders                      AS orders,
               coalesce(sum(o.net_revenue), 0)               AS net_revenue,
               coalesce(sum(o.rider_cost), 0)                AS rider_cost,
               coalesce(sum(o.packaging_cost), 0)            AS packaging_cost,
               coalesce(sum(o.refund_margin_loss), 0)        AS refund_margin_loss,
               s.store_night_cost,
               coalesce(sum(o.contribution_margin), 0) - s.unallocated_cost AS contribution_margin
        FROM fact_store_nights s
        LEFT JOIN fact_orders o ON o.is_night AND o.store_id = s.store_id AND o.ist_date = s.night_date
        GROUP BY s.store_id, s.city, s.night_date, s.week, s.delivered_night_orders,
                 s.store_night_cost, s.unallocated_cost
        ORDER BY s.store_id, s.night_date""",
    # Experiment denominators: assigned customers per group (a count, no identifiers).
    "experiment_groups": """
        SELECT experiment_group, count(*) AS assigned_customers
        FROM dim_experiment_assignment GROUP BY 1 ORDER BY 1""",
}
COUNT_COLUMN = {"orders_daily": "orders", "orders_hourly": "orders", "store_nights": "orders",
                "experiment_groups": "assigned_customers"}


def build(con):
    out = {}
    for name, sql in TABLES.items():
        df = con.execute(sql).df()
        n = COUNT_COLUMN[name]
        small = df[n] < MIN_ORDERS
        measures = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
                    and c not in ("week", "hour") and df[c].dtype != bool]
        counts = [c for c in measures if c in ("orders", "on_time_orders", "refunded_orders", "assigned_customers")]
        money = [c for c in measures if c not in counts]
        df[counts] = df[counts].astype("Int64")      # whole numbers; blank if suppressed
        df[money] = df[money].astype("float64")
        df.loc[small, measures] = pd.NA
        df["suppressed"] = small
        out[name] = df
    return out


def main():
    con = duckdb.connect(str(DB), read_only=True)
    tables = build(con)
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"source": "data/model/night_owl.duckdb (private; built by src/build_model.py)",
                "built_by": "src/build_public_data.py",
                "built_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"),
                "min_orders_per_row": MIN_ORDERS, "tables": {}}
    for name, df in tables.items():
        df.to_csv(OUT / f"{name}.csv", index=False, float_format="%.6f")
        manifest["tables"][name] = {"rows": len(df), "suppressed_rows": int(df["suppressed"].sum()),
                                    "columns": list(df.columns)}
        print(f"{name:18} {len(df):6,} rows, {int(df['suppressed'].sum())} suppressed, "
              f"{(OUT / f'{name}.csv').stat().st_size / 1024:,.0f} KB")
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
