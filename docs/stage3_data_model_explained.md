# Stage 3: the analytical data model explained

*A study guide to `src/build_model.py`, `sql/model_crosscheck.sql` and `tests/test_model.py`. Every number in it was checked on my copy using your exact package versions. On your machine, treat them as confirmed only once your own run prints the same.*

---

## What a data model is, and why we need one

Stage 2 produced *clean* data. Stage 3 makes it *ready to analyse*. We arrange the data so that every later question (profit by city, by hour, by experiment group, by week) is a simple, safe query.

We use a **star schema**, the standard layout in business intelligence:

- **Fact tables** record events and their numbers: orders, refunds, store-nights. They are long tables, full of money and counts.
- **Dimension tables** describe the things in those events: customers, stores, riders, dates, hours. They are short tables you join on to filter and group.

```
                 dim_date            dim_hour
                    │ ist_date          │ ist_hour
dim_customers ──┐   │                   │   ┌── dim_stores
 (+ experiment) └── fact_orders ────────┘───┘
                      │ order_id         └── dim_riders
                 fact_refunds
 dim_stores ── fact_store_nights (store_id, night_date) ── feeds store_night_cost
```

Why bother? Because every fact row has exactly **one** match in each dimension. Joins therefore can't multiply rows, which is the classic way an analyst accidentally double-counts revenue.

---

## The tables and their grain

| Table | Grain (one row = …) | Rows | Why it exists |
|---|---|---:|---|
| `fact_orders` | one delivered order | 316,981 | the core table: every money and cost field plus contribution margin |
| `fact_refunds` | one refund | 10,005 | refund ledger with the margin lost on each refund |
| `fact_store_nights` | one night-enabled store on one night | 896 | holds the fixed ₹2,300 cost, *including any zero-order nights* |
| `dim_customers` | one customer | 42,000 | home city, signup date, experiment group |
| `dim_experiment_assignment` | one customer's assignment | 42,000 | the experiment's source of truth (intention-to-treat) |
| `dim_stores` | one store | 28 | city and night-enabled flag |
| `dim_riders` | one rider | 240 | rider city |
| `dim_date` | one calendar day | 112 | week number, weekday, pre/post-launch |
| `dim_hour` | one IST hour | 24 | label ("12 AM-1 AM"), night/day, hour band, rider cost |

Everything is saved twice: as CSV files in `data/model/`, and as one DuckDB database, `data/model/night_owl.duckdb`. The database lets us write SQL against the model in Stage 4 and beyond.

---

## The money, step by step (per delivered order)

| Field | Formula | Source |
|---|---|---|
| `goods_margin` | 0.22 × (gmv − discount) | cost_sheet.json |
| `net_revenue` | goods_margin + delivery_fee | cost_sheet.json note |
| `rider_cost` | rider cost for the order's **IST** hour | cost_rider_by_hour.csv |
| `packaging_cost` | ₹7 | cost_sheet.json |
| `store_night_cost` | ₹2,300 ÷ delivered night orders of that store on that night (night orders only; day orders 0) | cost_sheet.json + fact_store_nights |
| `cm_before_refunds` | net_revenue − rider − packaging − store_night | **Option B**: the literal official formula, kept as a sensitivity check |
| `refund_margin_loss` | 0.22 × refund_amount | your approved rule |
| `contribution_margin` | cm_before_refunds − refund_margin_loss | **Option A**: the headline measure |

**Why GMV isn't revenue.** If a customer buys ₹500 of groceries, most of that pays the supplier. Zippto keeps 22% of what the customer paid for goods (after discount), plus the delivery fee. That is `net_revenue`.

**Why the refund loss is 22% and not 100%.** We never counted the full GMV as revenue, only the 22% margin on it. So when goods are refunded, the margin we lose is 22% of the refund. Subtracting the full refund would remove money we never booked, which is double counting.

### A worked example you can check by hand (it's also a test)

One real order (its ID is kept private; the test finds it by store SMUM01 and GMV ₹346.14): Mumbai, store SMUM01, placed just after midnight on 28 Sep (launch night). Control group, so the delivery fee was ₹25. 90% of it was refunded later.

```
net revenue        0.22 × (346.14 − 0) + 25     =  101.1508
rider cost         hour 0                       =   58.0000
packaging                                       =    7.0000
store-night share  2,300 ÷ 50 orders that night =   46.0000
CM before refunds  (Option B)                   =   −9.8492
refund margin loss 0.22 × 311.53                =   68.5366
contribution margin (Option A)                  =  −78.3858
```

One example, not a conclusion. It just shows how each piece moves the number.

---

## Store-night cost: the part most candidates get wrong

The ₹2,300 is a **fixed** cost: it is paid whether 0 or 60 orders arrive. So:

1. We start from the **calendar**: 16 night stores × 56 nights = 896 rows, built from stores and dates, not from orders.
2. For each store-night *with* orders, ₹2,300 is split equally across that night's delivered night orders.
3. If a store-night had **zero** orders, its ₹2,300 has no order to sit on. It is kept in `fact_store_nights.unallocated_cost`, so it still counts in total business economics. In this dataset there are none (every store-night has at least 10 orders), but the model handles them and a test proves the totals add up.
4. **Day orders never carry night cost.** A store that runs at night also serves daytime orders on the same date. Those must not absorb the night's ₹2,300. A test checks this.

A rounding lesson I hit while building this. Stage 2's calendar shows `cost_per_delivered_order` rounded to 4 decimals for readability. Using that rounded value made the allocated total come out 17 paise above 896 × ₹2,300. The model now divides at full precision, and the totals match exactly. That's the kind of small discrepancy a reconciliation check exists to catch.

---

## How we know it's right

1. **Pandas reconciliation (step 6 of the script).** It checks seven things:
   - row count unchanged (316,981);
   - order_id unique;
   - total GMV unchanged;
   - refunds equal the ledger;
   - store-night cost fully accounted for;
   - CM equals its components;
   - day orders carry no night cost.
2. **Independent SQL (step 7).** `sql/model_crosscheck.sql` recomputes every money total in DuckDB from Stage 2's `orders_delivered.csv` and the **raw** cost files. It allocates store-night cost with a SQL window function, `2300 / count(*) OVER (PARTITION BY store_id, ist_date)`, a different method from pandas. All 9 totals match to the paisa.
3. **14 new pytest tests.** They re-derive each formula from the raw cost files, check the worked example by hand, check that each store-night's shares sum to ₹2,300, check that every foreign key resolves, and check that the DuckDB database matches the CSVs. They also check that times in DuckDB read as IST (DuckDB would otherwise display times in your computer's own timezone, so we store IST wall-clock times without a zone).

---

## Questions you should be ready for

- **"Why not just divide total night store cost by total night orders?"** That would charge quiet stores' costs to busy stores' orders, and it would hide which stores and nights lose money. Allocating per store-night keeps cost where it happened.
- **"Do refunds count as negative orders?"** No. A refunded order is still a delivered order. The refund reduces net GMV and, under our rule, margin. It never changes order counts.
- **"Why keep two CM versions?"** The official formula doesn't mention refunds. We report our reasoned treatment (Option A) as the headline, and show the literal formula (Option B) beside it, so a reviewer can see that our conclusion doesn't depend on that choice. If it ever did, we'd say so.
- **"Is CM the same as profit?"** No. Contribution margin covers only the costs that vary with orders, plus the night-store cost. It excludes head office, marketing, technology and so on. It answers "does each order (and each night) pay for itself?"
