"""Stage 12 hand spot-check: trace ONE real night order from the raw file to its
contribution margin, so a person (not the code) can confirm the maths with a calculator.

Run:  python src/spot_check.py
It only READS files. It changes nothing.
"""
import csv
import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DB = ROOT / "data" / "model" / "night_owl.duckdb"

con = duckdb.connect(str(DB), read_only=True)

# 1. Pick one order the same way every time: the first (by order_id) delivered night
#    order since launch that came from legacy_pos (UTC time) AND has a refund.
#    That one order exercises the timezone fix, the refund rule and the store-night cost.
o = con.sql("""
    SELECT * FROM fact_orders
    WHERE is_night AND is_since_launch AND source_system = 'legacy_pos' AND has_refund
    ORDER BY order_id LIMIT 1
""").df().iloc[0]

# 2. Read the same order straight from the untouched raw CSV, by its line number.
with open(RAW / "orders.csv", newline="", encoding="utf-8") as f:
    lines = list(csv.reader(f))
header, raw = lines[0], lines[int(o.raw_row_id) - 1]
raw = dict(zip(header, raw))

# 3. Inputs from the cost files, read directly (not from the model).
cost = json.loads((RAW / "cost_sheet.json").read_text())
with open(RAW / "cost_rider_by_hour.csv", newline="") as f:
    rider = {int(r["hour"]): float(r["rider_cost_per_order"]) for r in csv.DictReader(f)}

# 4. Count that store-night's delivered night orders with a fresh query on fact_orders
#    (not the stored fact_store_nights number).
n = con.execute("""
    SELECT count(*) FROM fact_orders
    WHERE is_night AND store_id = $s AND ist_date = $d
""", {"s": o.store_id, "d": o.ist_date}).fetchone()[0]
refund_raw = con.execute("SELECT * FROM fact_refunds WHERE original_order_id = $id",
                         {"id": o.order_id}).df()

print("=== A. The raw row (data/raw/orders.csv, line", int(o.raw_row_id), ") ===")
for k in ["order_id", "created_at", "source_system", "city", "store_id", "gmv", "discount", "delivery_fee"]:
    print(f"  {k:15} {raw[k]}")
print("\n=== B. What the pipeline turned it into ===")
print(f"  created_ist     {o.created_ist}   (raw time + 5h30m)")
print(f"  ist_hour        {o.ist_hour}  -> slot {o.slot}")
print(f"  city            {o.city}")
print(f"  refund_amount   {o.refund_amount:.2f}")
print("\n=== C. Inputs for your calculator ===")
print(f"  gross margin            {cost['gross_margin_on_goods']}")
print(f"  packaging per order     {cost['packaging_cost_per_order']}")
print(f"  store cost per night    {cost['night_store_cost_per_store_per_night_inr']}")
print(f"  rider cost at hour {o.ist_hour}    {rider[int(o.ist_hour)]}")
print(f"  orders that store-night {n}")
print(f"  refund rows found       {len(refund_raw)}")
print("\n=== D. The model's answer (check yours against this) ===")
print(f"  net_revenue          {o.net_revenue:.2f}")
print(f"  store_night_cost     {o.store_night_cost:.2f}")
print(f"  cm_before_refunds    {o.cm_before_refunds:.2f}")
print(f"  contribution_margin  {o.contribution_margin:.2f}")
