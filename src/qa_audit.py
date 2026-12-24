"""Stage 15: final quality-assurance audit.

Run from the project root (with the .venv activated), after all earlier stages:
    python src/qa_audit.py

Each of the 15 checks in the brief is re-tested here, as far as possible from the
RAW files or with a different calculation from the one that produced the result.
It reads files only, writes reports/stage15/qa_results.csv, and prints PASS/FAIL.
Exit code 0 = all 15 pass.
"""
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DB = ROOT / "data" / "model" / "night_owl.duckdb"
REP = ROOT / "reports"
OUT = REP / "stage15"
sys.path.insert(0, str(ROOT / "dashboard"))
sys.stdout.reconfigure(encoding="utf-8")  # the ₹ sign must print on Windows consoles and pipes too

con = duckdb.connect(str(DB), read_only=True)
con.execute(f"""CREATE TEMP VIEW raw_orders AS
    SELECT * FROM read_csv('{(RAW / 'orders.csv').as_posix()}', header = true, all_varchar = true)""")
q = lambda sql, p=None: con.execute(sql, p or {}).fetchone()  # noqa: E731
results = []


def check(n, area, test, expected, actual, ok):
    results.append({"#": n, "area": area, "test": test, "expected": str(expected),
                    "actual": str(actual), "result": "PASS" if ok else "FAIL"})


# 1. Duplicate removal -------------------------------------------------------
raw_rows, raw_ids = q("SELECT count(*), count(DISTINCT order_id) FROM raw_orders")
fo_rows, fo_ids = q("SELECT count(*), count(DISTINCT order_id) FROM fact_orders")
check(1, "Duplicate removal", "raw rows - distinct raw order_ids = 3,702; fact_orders has one row per order_id",
      "3702 and unique", f"{raw_rows - raw_ids} and {'unique' if fo_rows == fo_ids else 'NOT unique'}",
      raw_rows - raw_ids == 3702 and fo_rows == fo_ids)

# 2. UTC to IST conversion ---------------------------------------------------
bad_legacy, n_legacy = q("""SELECT count(*) FILTER (WHERE created_ist <> replace(created_at_raw, 'Z', '')::TIMESTAMP
                                                    + INTERVAL 330 MINUTE), count(*)
                            FROM fact_orders WHERE source_system = 'legacy_pos'""")
bad_app = q("SELECT count(*) FROM fact_orders WHERE source_system = 'app' AND created_ist <> created_at_raw::TIMESTAMP")[0]
check(2, "UTC-to-IST conversion", "legacy_pos time = raw UTC + 5h30m; app time unchanged (rows that differ)",
      "0 and 0", f"{bad_legacy} of {n_legacy:,} and {bad_app}", bad_legacy == 0 and bad_app == 0 and n_legacy > 0)

# 3. Midnight boundary -------------------------------------------------------
bad_slot = q("""SELECT count(*) FROM fact_orders
                WHERE is_night <> (hour(created_ist) < 4) OR ist_hour <> hour(created_ist)
                   OR (slot = 'night') <> is_night""")[0]
trap = q("""SELECT count(*) FROM fact_orders WHERE source_system = 'legacy_pos'
            AND (hour(replace(created_at_raw, 'Z', '')::TIMESTAMP) < 4) <> is_night""")[0]
check(3, "Midnight boundary", "night = IST hour 0-3 on every order (mismatches); legacy rows the raw UTC hour would mislabel",
      "0 mismatches", f"{bad_slot} mismatches; {trap:,} legacy rows avoided", bad_slot == 0)

# 4. City mappings ------------------------------------------------------------
bad_city, n_city = q("""SELECT count(*) FILTER (WHERE f.city <> s.city OR s.city IS NULL), count(DISTINCT f.city)
                        FROM fact_orders f LEFT JOIN dim_stores s USING (store_id)""")
check(4, "City mappings", "order city = its store's city; number of canonical cities",
      "0 and 4", f"{bad_city} and {n_city}", bad_city == 0 and n_city == 4)

# 5. Refund reconciliation ----------------------------------------------------
n_ref, orphans, bad_attr = q("""SELECT count(*), count(*) FILTER (WHERE o.order_id IS NULL),
                                       count(*) FILTER (WHERE r.slot <> o.slot OR r.city <> o.city OR r.week <> o.week)
                                FROM fact_refunds r LEFT JOIN fact_orders o ON r.original_order_id = o.order_id""")
# raw refund rows, one per refund id (123 refund rows are duplicates, like order rows)
raw_ref = q("""SELECT sum(amt) FROM (SELECT order_id, max(-gmv::DOUBLE) AS amt
                                      FROM raw_orders WHERE status = 'REFUNDED' GROUP BY order_id)""")[0]
ledger, on_orders = q("SELECT (SELECT sum(refund_amount) FROM fact_refunds), (SELECT sum(refund_amount) FROM fact_orders)")
money_ok = abs(ledger - on_orders) < 0.01 and abs(ledger - raw_ref) < 0.01
check(5, "Refund reconciliation", "10,005 refunds, none orphaned, same slot/city/week as original; ledger = orders = raw refund rows",
      "10005, 0, 0, amounts equal", f"{n_ref}, {orphans}, {bad_attr}, ₹{ledger:,.2f} / ₹{on_orders:,.2f} / ₹{raw_ref:,.2f}",
      n_ref == 10005 and orphans == 0 and bad_attr == 0 and money_ok)

# 6. Delivered-order filtering (independent recount from raw) ---------------
raw_deliv = q("""SELECT count(DISTINCT order_id) FROM raw_orders
                 WHERE status = 'DELIVERED' AND is_test = 'False' AND order_id NOT LIKE '%-R'""")[0]
check(6, "Delivered-order filtering", "distinct DELIVERED non-test order_ids in raw = rows in fact_orders",
      316981, f"raw {raw_deliv:,} vs model {fo_rows:,}", raw_deliv == fo_rows == 316981)

# 7. Test-order exclusion -----------------------------------------------------
test_left = q("SELECT count(*) FROM fact_orders WHERE order_id LIKE 'T%' OR customer_id = 'C_TEST_QA'")[0]
raw_test = q("SELECT count(DISTINCT order_id) FROM raw_orders WHERE is_test = 'True'")[0]
check(7, "Test-order exclusion", "test orders left in the model; unique test orders in raw",
      "0 and 900", f"{test_left} and {raw_test}", test_left == 0 and raw_test == 900)

# 8. Financial calculations (recomputed from the raw cost files) ------------
cost = pd.read_json(RAW / "cost_sheet.json", typ="series")
rider = pd.read_csv(RAW / "cost_rider_by_hour.csv").set_index("hour")["rider_cost_per_order"]
f = con.execute("""SELECT order_id, store_id, ist_date, ist_hour, is_night, gmv, discount, delivery_fee, refund_amount,
                          net_revenue, contribution_margin, cm_before_refunds FROM fact_orders""").df()
gm = cost["gross_margin_on_goods"]
nr = gm * (f.gmv - f.discount) + f.delivery_fee
n_store_night = f[f.is_night].groupby(["store_id", "ist_date"]).order_id.transform("count")
store = pd.Series(0.0, index=f.index)
store[f.is_night] = cost["night_store_cost_per_store_per_night_inr"] / n_store_night
before = nr - f.ist_hour.map(rider) - cost["packaging_cost_per_order"] - store
cm = before - gm * f.refund_amount
err = max((nr - f.net_revenue).abs().max(), (before - f.cm_before_refunds).abs().max(), (cm - f.contribution_margin).abs().max())
night_cm = cm[f.is_night & (f.ist_date >= pd.Timestamp("2026-09-28"))]
check(8, "Financial calculations", "net revenue and CM recomputed for all 316,981 orders from cost_sheet.json; largest difference (₹)",
      "< 0.01; night CM/order −24.36", f"{err:.6f}; {night_cm.mean():.2f}", err < 0.01 and round(night_cm.mean(), 2) == -24.36)

# 9. Zero-order store-night costs ---------------------------------------------
sn, zero, pool = q("SELECT count(*), count(*) FILTER (WHERE delivered_night_orders = 0), sum(store_night_cost) FROM fact_store_nights")
night_stores = q("SELECT count(*) FROM dim_stores WHERE night_enabled")[0]
allocated = q("SELECT sum(store_night_cost) FROM fact_orders")[0]
check(9, "Zero-order store-night costs", "calendar = night stores x 56 nights; cost pool = 896 x ₹2,300; all cost reaches the P&L",
      "896; ₹20,60,800", f"{sn} ({night_stores} x 56), {zero} zero-order nights; ₹{pool:,.0f} pool, ₹{allocated:,.0f} allocated",
      sn == night_stores * 56 == 896 and pool == 2060800 and abs(allocated + q("SELECT sum(unallocated_cost) FROM fact_store_nights")[0] - pool) < 0.01)

# 10. SQL / Python reconciliation ---------------------------------------------
svp = pd.read_csv(REP / "stage5" / "sql_vs_python.csv")
check(10, "SQL/Python reconciliation", "Stage 5 values where SQL and Python agree",
      f"{len(svp)} of {len(svp)}", f"{int(svp['match'].sum())} of {len(svp)}", bool(svp["match"].all()))

# 11. Experiment assignment integrity ----------------------------------------
n_a, n_c, groups = q("SELECT count(*), count(DISTINCT customer_id), count(DISTINCT experiment_group) FROM dim_experiment_assignment")
sizes = dict(con.execute("SELECT experiment_group, count(*) FROM dim_experiment_assignment GROUP BY 1").fetchall())
bad_fee = q("""SELECT count(*) FROM fact_orders WHERE is_night AND is_since_launch AND
               delivery_fee <> CASE experiment_group WHEN 'free_delivery' THEN 0 ELSE 25 END""")[0]
check(11, "Experiment assignment integrity", "one row per customer, 2 groups; night fee matches group (wrong fees)",
      "42000 unique, 2 groups, 0", f"{n_a} rows/{n_c} customers, {groups} groups {sizes}, {bad_fee}",
      n_a == n_c == 42000 and groups == 2 and bad_fee == 0)

# 12. Statistical calculations (recomputed, then compared with Stage 6) -------
per_user = con.execute("""SELECT a.experiment_group, count(o.order_id) AS n
                          FROM dim_experiment_assignment a LEFT JOIN fact_orders o
                            ON o.customer_id = a.customer_id AND o.is_night AND o.is_since_launch
                          GROUP BY a.customer_id, a.experiment_group""").df()
g = per_user.groupby("experiment_group")["n"]
m, v, k = g.mean(), g.var(ddof=1), g.size()
diff = m["free_delivery"] - m["control"]
se = np.sqrt(v["free_delivery"] / k["free_delivery"] + v["control"] / k["control"])
eff = pd.read_csv(REP / "stage6" / "effects.csv")
row = eff[eff.metric.str.startswith("Night orders per assigned user")].iloc[0]
lift = diff / m["control"]
check(12, "Statistical calculations", "night orders per assigned user: lift and Welch 95% CI recomputed vs Stage 6",
      f"lift {row.relative_lift:.4f}, diff {row.difference:.4f}",
      f"lift {lift:.4f}, diff {diff:.4f} (CI {diff - 1.96 * se:.4f} to {diff + 1.96 * se:.4f})",
      abs(lift - row.relative_lift) < 1e-9 and abs(diff - row.difference) < 1e-9
      and diff - 1.96 * se > 0 and round(lift * 100, 2) == 14.85)

# 13. Dashboard metrics ---------------------------------------------------------
import data as dash  # dashboard/data.py, the layer every dashboard page uses (public aggregated files)
from theme import indian  # dashboard/theme.py number format

_n = dash.slot_totals().loc["night"]          # all cities, since launch (weeks 9-16)
_sn = dash.store_nights()
k_ = {"night_orders": int(_n["orders"]), "night_cm_per_order": float(_n["cm_per_order"]),
      "store_nights_losing": int((_sn["contribution_margin"] < 0).sum()), "store_nights": len(_sn)}
check(13, "Dashboard metrics", "dashboard KPIs (all cities, weeks 9-16) = audit values",
      f"29,343 orders; {night_cm.mean():.2f}; 795 of 896",
      f"{k_['night_orders']:,} orders; {k_['night_cm_per_order']:.2f}; {k_['store_nights_losing']} of {k_['store_nights']}",
      k_["night_orders"] == 29343 and abs(k_["night_cm_per_order"] - night_cm.mean()) < 1e-6
      and k_["store_nights_losing"] == 795 and k_["store_nights"] == 896)

# 14. Forecast validation -------------------------------------------------------
bt = pd.read_csv(REP / "stage8" / "backtest_summary.csv")
best = bt.loc[bt.mean_wape.idxmin()]
fc = pd.read_csv(REP / "stage8" / "forecast_4wk_totals.csv")
base = pd.read_csv(REP / "stage10" / "preset_scenarios.csv").iloc[0]
check(14, "Forecast validation", "chosen method has the lowest backtest WAPE; Stage 10 baseline = Stage 8 forecast",
      "Average of last 7 nights; 14,152; −3,81,421",
      f"{best.method} ({best.mean_wape:.2%}, chosen={bool(best.chosen)}); {fc.forecast_orders_4wk.sum():,.0f} = {base.night_orders_4wk:,.0f}; "
      f"{fc.expected_night_cm_4wk.sum():,.0f} = {base.night_cm_4wk:,.0f}",
      bool(best.chosen) and round(fc.forecast_orders_4wk.sum()) == round(base.night_orders_4wk) == 14152
      and abs(fc.expected_night_cm_4wk.sum() - base.night_cm_4wk) < 1)

# 15. Report consistency: key numbers, recomputed above, must appear in the documents
key = {"night CM per order": f"{abs(night_cm.mean()):.2f}", "free-delivery lift": f"{lift * 100:.1f}%",
       "forecast loss": indian(abs(base.night_cm_4wk)),
       "stop-free-delivery saving": indian(pd.read_csv(REP / "stage10" / "preset_scenarios.csv").iloc[1].change_vs_nothing_changes),
       "store-nights losing": "795 of 896"}
missing = []
for doc in ["README.md", "docs/cfo_memo.md"]:
    text = (ROOT / doc).read_text(encoding="utf-8")
    missing += [f"{doc}: {name} ({val})" for name, val in key.items() if val not in text]
check(15, "Report consistency", "5 key numbers, recomputed here, appear in README.md and the CFO memo",
      "0 missing", f"{len(missing)} missing " + "; ".join(missing), not missing)

# ---------------------------------------------------------------------------------
res = pd.DataFrame(results)
OUT.mkdir(parents=True, exist_ok=True)
res.to_csv(OUT / "qa_results.csv", index=False)
pd.set_option("display.width", 250, "display.max_colwidth", 70)
print(res[["#", "area", "result", "actual"]].to_string(index=False))
print(f"\n{(res.result == 'PASS').sum()} of {len(res)} checks PASS")
sys.exit(0 if (res.result == "PASS").all() else 1)
