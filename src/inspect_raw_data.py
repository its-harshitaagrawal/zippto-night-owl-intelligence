"""
Zippto Night Owl - Stage 1: raw data inspection (read-only).

Usage:
    python src/inspect_raw_data.py   (or: python src/inspect_raw_data.py path/to/raw_folder)

The raw folder is the unzipped zippto_night_owl_v1.1.zip. Nothing is modified.
Every number in docs/stage1_data_inspection_report.md comes from this script.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RAW = Path(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
IST = "Asia/Kolkata"
LAUNCH = pd.Timestamp("2026-09-28 00:00", tz=IST)
STUDY_START = pd.Timestamp("2026-08-03 00:00", tz=IST)
pd.set_option("display.width", 200)
pd.set_option("display.max_columns", 40)


def section(title):
    print("\n" + "=" * 78 + f"\n{title}\n" + "=" * 78)


def load_raw(name):
    # Read everything as text first so we see the data exactly as stored.
    return pd.read_csv(RAW / name, dtype=str, keep_default_na=False)


def profile(df, name):
    section(f"{name}: {df.shape[0]:,} rows x {df.shape[1]} columns")
    print(f"Exact full-row duplicates: {df.duplicated().sum():,}")
    rows = []
    for col in df.columns:
        s = df[col]
        rows.append({
            "column": col,
            "empty_values": int((s == "").sum()),
            "distinct_values": int(s.nunique()),
            "example": s[s != ""].iloc[0] if (s != "").any() else "",
        })
    print(pd.DataFrame(rows).to_string(index=False))


# ---------------------------------------------------------------- 1. inventory
section("1. FILE INVENTORY")
for p in sorted(RAW.iterdir()):
    print(f"{p.name:30s} {p.stat().st_size:>12,} bytes")

orders = load_raw("orders.csv")
customers = load_raw("customers.csv")
stores = load_raw("stores.csv")
riders = load_raw("riders.csv")
assign = load_raw("experiment_assignment.csv")
rider_cost = pd.read_csv(RAW / "cost_rider_by_hour.csv")
cost_sheet = json.loads((RAW / "cost_sheet.json").read_text())

for df, n in [(orders, "orders.csv"), (customers, "customers.csv"),
              (stores, "stores.csv"), (riders, "riders.csv"),
              (assign, "experiment_assignment.csv")]:
    profile(df, n)
section("cost_rider_by_hour.csv")
print(rider_cost.to_string(index=False))
section("cost_sheet.json")
print(json.dumps(cost_sheet, indent=1))

# ----------------------------------------------------------- 2. orders values
section("2. ORDERS: CATEGORICAL VALUES")
for col in ["city", "source_system", "status", "delivery_fee", "promo_code",
            "promised_minutes", "is_test"]:
    print(f"\n{col}:", orders[col].value_counts().to_dict())

section("3. ID PATTERNS (digits shown as 9)")
for col in ["order_id", "customer_id", "store_id", "rider_id"]:
    print(col, orders[col].str.replace(r"\d", "9", regex=True).value_counts().to_dict())

# ------------------------------------------------------------- 4. timestamps
section("4. TIMESTAMPS")
is_utc = orders["created_at"].str.endswith("Z")
print(pd.crosstab(is_utc.map({True: "ends with Z (UTC)", False: "no zone (IST)"}),
                  orders["source_system"]))
ist = pd.Series(pd.NaT, index=orders.index, dtype=f"datetime64[ns, {IST}]")
ist[is_utc] = pd.to_datetime(orders.loc[is_utc, "created_at"], utc=True).dt.tz_convert(IST)
ist[~is_utc] = pd.to_datetime(orders.loc[~is_utc, "created_at"]).dt.tz_localize(IST)
orders["created_ist"] = ist
orders["hour_ist"] = ist.dt.hour
print("Unparseable timestamps:", ist.isna().sum())
print("IST range:", ist.min(), "->", ist.max())
utc_hour = pd.to_datetime(orders.loc[is_utc, "created_at"], utc=True).dt.hour
print("UTC rows whose night/day label flips after conversion:",
      int(((utc_hour < 4) != (orders.loc[is_utc, "hour_ist"] < 4)).sum()))
orders["week"] = (orders["created_ist"] - STUDY_START).dt.days // 7 + 1
print("Rows per week:", orders["week"].value_counts().sort_index().to_dict())

# -------------------------------------------------------------- 5. duplicates
section("5. DUPLICATE ORDER IDS")
print("Exact full-row duplicates:", orders.duplicated(subset=orders.columns[:15]).sum())
dup_rows = orders[orders["order_id"].duplicated(keep=False)]
print("Rows sharing an order_id:", len(dup_rows),
      "| distinct ids:", dup_rows["order_id"].nunique(),
      "| copies per id:", dup_rows["order_id"].value_counts().value_counts().to_dict())
g = dup_rows.groupby("order_id")
print("Pairs where each column differs:",
      {c: int((g[c].nunique() > 1).sum()) for c in orders.columns[:15]})
print("Pairs whose IST time differs after conversion:",
      int((g["created_ist"].nunique() > 1).sum()))
orders["row_type"] = np.where(orders["is_test"] == "True", "test",
                     np.where(orders["status"] == "REFUNDED", "refund",
                              orders["status"].str.lower()))
print("Extra (second) rows by type:",
      orders[orders["order_id"].duplicated()]["row_type"].value_counts().to_dict())
print("Source combination of pairs:",
      g["source_system"].apply(lambda s: "|".join(sorted(s))).value_counts().to_dict())
d = orders.drop_duplicates("order_id")
print("Different order_ids with same customer + exact IST time:",
      int(d.duplicated(["customer_id", "created_ist"], keep=False).sum()))

# ---------------------------------------------------------------- 6. refunds
section("6. REFUNDS")
ref = d[d["status"] == "REFUNDED"].copy()
ref["original_order_id"] = ref["order_id"].str.replace(r"-R$", "", regex=True)
base = d[d["status"] != "REFUNDED"]
m = ref.merge(base, left_on="original_order_id", right_on="order_id",
              how="left", suffixes=("", "_orig"), indicator=True)
print("Unique refund ids:", len(ref), "| link result:", m["_merge"].value_counts().to_dict())
print("Original order status:", m["status_orig"].value_counts(dropna=False).to_dict())
print("Refund as share of original GMV:",
      (-m["gmv"].astype(float) / m["gmv_orig"].astype(float)).describe().round(3).to_dict())
print("Refund time minus order time:", (m["created_ist"] - m["created_ist_orig"]).value_counts().to_dict())
print("Refund rows in night hours but original order in day hours:",
      int(((m["hour_ist"] < 4) & (m["hour_ist_orig"] >= 4)).sum()))

# ----------------------------------------------------------- 7. test orders
section("7. TEST ORDERS")
t = orders[orders["is_test"] == "True"]
print("Rows:", len(t), "| customer ids:", t["customer_id"].unique().tolist(),
      "| GMV values:", t["gmv"].unique().tolist(), "| order_id prefix:",
      t["order_id"].str[0].unique().tolist(), "| status:", t["status"].value_counts().to_dict())
print("Test rows where discount > GMV:",
      int((t["discount"].astype(float) > t["gmv"].astype(float)).sum()))

# --------------------------------------------------------- 8. relationships
section("8. FOREIGN KEYS")
for col, dim, key in [("customer_id", customers, "customer_id"),
                      ("store_id", stores, "store_id"),
                      ("rider_id", riders, "rider_id")]:
    missing = set(orders[col]) - set(dim[key])
    print(f"orders.{col} not in dimension: {sorted(missing)}")
print("customers not in assignment:", len(set(customers.customer_id) - set(assign.customer_id)))
print("assignment not in customers:", len(set(assign.customer_id) - set(customers.customer_id)))
print("customers with zero orders:", len(set(customers.customer_id) - set(orders.customer_id)))
city_code = {"BEN": "Bengaluru", "MUM": "Mumbai", "GUR": "Gurugram", "HYD": "Hyderabad"}
store_city = orders["store_id"].str[1:4].map(city_code)
print("\nRaw city spelling vs store city:")
print(pd.crosstab(orders["city"].map(repr), store_city))
print("Rider city != store city:", int((orders["rider_id"].str[1:4] != orders["store_id"].str[1:4]).sum()))
cust_city = orders["customer_id"].map(customers.set_index("customer_id")["city"])
print("Order store city != customer home city (non-test):",
      int(((store_city != cust_city) & (orders["is_test"] == "False")).sum()))

# -------------------------------------------------------- 9. experiment
section("9. EXPERIMENT ASSIGNMENT")
print(assign["experiment_group"].value_counts().to_dict(), "| assigned_at:",
      assign["assigned_at"].value_counts().to_dict())
print(pd.crosstab(assign.merge(customers, on="customer_id")["city"],
                  assign.merge(customers, on="customer_id")["experiment_group"]))
x = d[(d["status"] != "REFUNDED") & (d["is_test"] == "False")].merge(assign, on="customer_id")
x["period"] = np.where(x["created_ist"] < LAUNCH, "pre-launch", "post-launch")
x["slot"] = np.where(x["hour_ist"] < 4, "night", "day")
print("\nDelivery fee by period, slot, group (deduplicated, non-test, non-refund):")
print(pd.crosstab([x["period"], x["slot"], x["experiment_group"]], x["delivery_fee"]))

# --------------------------------------------------- 10. store-night calendar
section("10. NIGHT STORES AND STORE-NIGHTS")
night_stores = stores[stores["night_enabled"] == "True"]["store_id"]
print("Night-enabled stores:", len(night_stores))
post_night = d[(d["created_ist"] >= LAUNCH) & (d["hour_ist"] < 4)]
print("Post-launch night rows at stores NOT night-enabled, by status:",
      post_night[~post_night["store_id"].isin(night_stores)]["status"].value_counts().to_dict())
dn = post_night[(post_night["status"] == "DELIVERED") & (post_night["is_test"] == "False")]
per_sn = dn.groupby(["store_id", dn["created_ist"].dt.date]).size()
print("Nights with delivered night orders:", dn["created_ist"].dt.date.nunique(),
      "| store-nights with >=1 delivered order:", len(per_sn),
      "| min orders on a store-night:", per_sn.min())
print("Pre-launch night-hour rows by status:",
      d[(d["created_ist"] < LAUNCH) & (d["hour_ist"] < 4)]["status"].value_counts().to_dict())

# -------------------------------------------------------- 11. other checks
section("11. OTHER CHECKS")
nr = d[(d["status"] != "REFUNDED") & (d["is_test"] == "False")]
gmv, disc = nr["gmv"].astype(float), nr["discount"].astype(float)
for code in ["SAVE15", "NIGHT15"]:
    s = nr["promo_code"] == code
    ok = np.isclose(disc[s], np.minimum((0.15 * gmv[s]).round(2), 75), atol=0.011).mean()
    print(f"{code}: discount = min(15% of GMV, 75) on {ok:.1%} of rows")
print("Discount without promo:", int(((nr["promo_code"] == "") & (disc > 0)).sum()))
print("Real GMV range:", gmv.min(), "->", gmv.max())
print("Empty delivered_minutes by status:",
      orders[orders["delivered_minutes"] == ""]["status"].value_counts().to_dict())
print("Promised minutes by slot (post-launch, non-refund):")
print(pd.crosstab(x[x.period == "post-launch"]["slot"], x[x.period == "post-launch"]["promised_minutes"]))
