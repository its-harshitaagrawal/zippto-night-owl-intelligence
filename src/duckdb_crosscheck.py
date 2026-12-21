"""
Zippto Night Owl - compare the pandas pipeline outputs with an independent
DuckDB SQL recount from the raw files.

Run from the project root, after src/clean_pipeline.py:
    python src/duckdb_crosscheck.py

Exits with an error if any number differs.
"""
import os
import sys
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SQL_FILE = ROOT / "sql" / "crosscheck_counts.sql"
OUT = ROOT / "data" / "processed"


def duckdb_counts():
    """Run sql/crosscheck_counts.sql against data/raw and return {metric: value}."""
    os.chdir(ROOT)  # the SQL uses paths relative to the project root
    con = duckdb.connect()  # in-memory database, nothing saved to disk
    result = con.execute(SQL_FILE.read_text(encoding="utf-8")).fetchall()
    con.close()
    return {metric: int(value) for metric, value in result}


def pandas_counts():
    """Read the pipeline's outputs and compute the same metrics."""
    read = dict(dtype=str, keep_default_na=False)
    delivered = pd.read_csv(OUT / "orders_delivered.csv", **read)
    refunds = pd.read_csv(OUT / "refunds_ledger.csv", **read)
    cancelled = pd.read_csv(OUT / "orders_cancelled.csv", **read)
    test = pd.read_csv(OUT / "orders_test_excluded.csv", **read)
    removed = pd.read_csv(OUT / "duplicates_removed.csv", **read)
    calendar = pd.read_csv(OUT / "store_night_calendar.csv", **read)
    raw_n = len(pd.read_csv(ROOT / "data" / "raw" / "orders.csv", **read))
    all_rows = pd.concat([delivered, refunds, cancelled, test, removed])
    utc = (all_rows.get("timestamp_zone_raw", pd.Series(dtype=str)) == "UTC").sum() \
        + (refunds["refund_source_system"] == "legacy_pos").sum()
    paise = lambda s: int(round(pd.to_numeric(s).sum() * 100))
    night = delivered[(delivered["is_night"] == "True") & (delivered["is_since_launch"] == "True")]
    return {
        "raw order rows": raw_n,
        "rows stamped in UTC": int(utc),
        "duplicate rows removed": len(removed),
        "unique orders after dedup": len(delivered) + len(refunds) + len(cancelled) + len(test),
        "test rows excluded (unique)": len(test),
        "refund rows (unique)": len(refunds),
        "cancelled orders (unique)": len(cancelled),
        "delivered orders (unique)": len(delivered),
        "rows with unknown status": 0,
        "refunds linked to a delivered order": int(refunds["original_order_id"].isin(delivered["order_id"]).sum()),
        "store-nights in calendar": len(calendar),
        "delivered night orders since launch": len(night),
        "delivered GMV in paise": paise(delivered["gmv"]),
        "refund amount in paise": paise(refunds["refund_amount"]),
    }


def compare():
    sql, py = duckdb_counts(), pandas_counts()
    table = pd.DataFrame({"duckdb_sql": pd.Series(sql), "pandas_pipeline": pd.Series(py)})
    table["match"] = table["duckdb_sql"] == table["pandas_pipeline"]
    return table


if __name__ == "__main__":
    t = compare()
    with pd.option_context("display.width", 120):
        print(t.to_string(formatters={c: "{:,}".format for c in ["duckdb_sql", "pandas_pipeline"]}))
    if t["match"].all():
        print(f"\nAll {len(t)} checks match between DuckDB SQL and the pandas pipeline.")
    else:
        print("\nMISMATCH: investigate the rows marked False before continuing.")
        sys.exit(1)
