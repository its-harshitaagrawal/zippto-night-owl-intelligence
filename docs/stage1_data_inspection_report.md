# Zippto Night Owl — Stage 1: Dataset Inspection Report

*Source: `zippto_night_owl_v1.1.zip` (unzipped, never modified). Every number below was produced by `01_inspect_raw_data.py`, which you can re-run to get the same output. No cleaning was applied and none of the 12 business questions is answered here.*

---

## 0. The dataset in plain English

Zippto sells groceries through 28 small warehouses ("dark stores"), 7 in each of four cities. For 16 weeks (3 Aug to 22 Nov 2026) every order was logged. On 28 Sep 2026 (the start of week 9), 16 of those stores (4 per city) started opening from midnight to 4 AM. On the same day, all 42,000 customers were split at random into two groups: one gets free delivery at night, the other pays the normal night fee.

The data has one big transaction table (`orders.csv`) and four small "lookup" tables that describe customers, stores, riders and the experiment group. Two cost files tell us how to turn an order's money into profit.

The orders table is deliberately messy. It was stitched together from two systems: the **app**, which writes times in Indian time, and an old **legacy_pos** system, which writes times in UTC (5½ hours behind India). Some orders were written twice, cities are spelled 13 different ways, refunds appear as extra negative rows, and there are QA test orders. Stage 2 fixes all of this.

---

## 1. File inventory

| File | Size | What it is | Grain (one row = …) | Rows | Columns |
|---|---|---|---|---|---|
| `orders.csv` | 36.9 MB | All order transactions + refund transactions | one **order event as logged by one source system** (not one order: some orders appear twice, refunds are separate rows) | 340,249 | 15 |
| `customers.csv` | 1.2 MB | Customer master | one customer | 42,000 | 3 |
| `experiment_assignment.csv` | 1.3 MB | Experiment group per customer | one customer's assignment | 42,000 | 3 |
| `stores.csv` | 0.6 KB | Dark-store master | one store | 28 | 3 |
| `riders.csv` | 4 KB | Rider master | one rider | 240 | 2 |
| `cost_rider_by_hour.csv` | 0.2 KB | Rider cost per order by hour | one IST hour of the day | 24 | 2 |
| `cost_sheet.json` | 0.3 KB | Margin, packaging, store-night cost | one set of constants | 3 values + a note | — |
| `README.md` | 0.8 KB | Dataset description | — | — | — |
| `questions.md` | 1.8 KB | 12 questions and the official definitions | — | — | — |

Nothing was missing from the ZIP: all 9 files named in the brief are present, and there are no extra files.

The README says "about 340,000 raw order rows". We measured exactly **340,249**.

---

## 2. Columns, data types and keys

All CSVs store every value as text. The "recommended type" is what each column becomes in Stage 2. The full dictionary, with ranges and notes for all 31 fields, is in [`data_dictionary.csv`](data_dictionary.csv).

### orders.csv (340,249 × 15)

| Column | Recommended type | Empty values | Distinct | Notes |
|---|---|---|---|---|
| order_id | string | 0 | 336,547 | `O1234567` = order, `O1234567-R` = refund of that order, `T1234567` = test order. **Not unique in raw data.** |
| customer_id | string (FK) | 0 | 40,403 | includes `C_TEST_QA` |
| store_id | string (FK) | 0 | 28 | `S` + city code (BEN/MUM/GUR/HYD) + 2 digits |
| rider_id | string (FK) | 0 | 240 | `R` + city code + 3 digits |
| city | category | 0 | 13 | 13 spellings of 4 cities |
| created_at | timestamp (IST) | 0 | 333,070 | two formats, see §6 |
| source_system | category | 0 | 2 | app 238,025 · legacy_pos 102,224 |
| status | category | 0 | 3 | DELIVERED 321,328 · CANCELLED 8,793 · REFUNDED 10,128 |
| gmv | decimal | 0 | 105,242 | negative on refund rows |
| discount | decimal | 0 | 5,120 | 0 to 75 |
| delivery_fee | decimal | 0 | 3 | 0, 15, 25 |
| promo_code | category | 280,899 | 2 + empty | empty = no promo used (not an error) |
| promised_minutes | integer | 0 | 2 | 10 or 15 |
| delivered_minutes | integer | 18,921 | 24 + empty | empty on every CANCELLED and REFUNDED row |
| is_test | boolean | 0 | 2 | True 917 |

### Small tables

| Table | Columns (recommended type) | Primary key | Checks |
|---|---|---|---|
| customers | customer_id (string), city (category), signup_date (date) | customer_id | 42,000 unique, no blanks, 4 clean city names, signups 30 Jun 2025 to 3 Aug 2026 |
| experiment_assignment | customer_id (string), experiment_group (category), assigned_at (date) | customer_id | 42,000 unique, every customer has exactly one group, all assigned 28 Sep 2026 |
| stores | store_id (string), city (category), night_enabled (boolean) | store_id | 28 unique, 16 night-enabled (stores 00–03 in each city) |
| riders | rider_id (string), city (category) | rider_id | 240 unique, 60 per city |
| cost_rider_by_hour | hour (int 0–23), rider_cost_per_order (decimal) | hour | complete 0–23 |

### Primary and foreign keys

| Table | Primary key | Foreign keys |
|---|---|---|
| orders (raw) | **none** (order_id repeats) | customer_id → customers, store_id → stores, rider_id → riders, hour(IST) → cost_rider_by_hour |
| orders (after dedup) | order_id | same as above |
| refunds (Stage 2, from orders) | refund order_id | original_order_id → orders.order_id |
| customers | customer_id | — |
| experiment_assignment | customer_id | customer_id → customers (1:1) |
| stores | store_id | — |
| riders | rider_id | — |
| cost_rider_by_hour | hour | — |

Foreign-key check results:

- Every `store_id` and `rider_id` in orders exists in its dimension table.
- One `customer_id` in orders is missing from customers: `C_TEST_QA` (the test account, 917 rows).
- Every customer has an assignment and every assignment has a customer.
- 1,598 customers never placed any order. They still count in the experiment, because an assigned user who never orders is a valid zero.

---

## 3. Relationships and ER diagram

```mermaid
erDiagram
    CUSTOMERS ||--|| EXPERIMENT_ASSIGNMENT : "has one group"
    CUSTOMERS ||--o{ ORDERS : places
    STORES ||--o{ ORDERS : fulfils
    RIDERS ||--o{ ORDERS : delivers
    ORDERS ||--o| REFUNDS : "may have one"
    COST_RIDER_BY_HOUR ||--o{ ORDERS : "priced by IST hour"
    STORES ||--o{ STORE_NIGHTS : "night-enabled stores x 56 nights"
    STORE_NIGHTS ||--o{ ORDERS : "night orders share cost"

    CUSTOMERS { string customer_id PK
                string city
                date signup_date }
    EXPERIMENT_ASSIGNMENT { string customer_id PK
                string experiment_group
                date assigned_at }
    STORES { string store_id PK
             string city
             bool night_enabled }
    RIDERS { string rider_id PK
             string city }
    ORDERS { string order_id PK
             string customer_id FK
             string store_id FK
             string rider_id FK
             timestamp created_ist
             string status
             decimal gmv
             decimal discount
             decimal delivery_fee }
    REFUNDS { string refund_id PK
              string original_order_id FK
              decimal refund_amount }
    COST_RIDER_BY_HOUR { int hour PK
                         decimal rider_cost_per_order }
    STORE_NIGHTS { string store_id FK
                   date night_date
                   decimal cost_2300 }
```

*(GitHub renders this diagram automatically. `REFUNDS` and `STORE_NIGHTS` are tables we will **build** in Stage 2; they are not separate files in the ZIP.)*

How the tables connect, in words:

- **Customer → orders** (one to many). A customer's home city always matches the city of every store they ordered from (0 mismatches), and no customer ordered in more than one city.
- **Customer → experiment group** (one to one). Join on customer_id. This join can never multiply rows.
- **Store → orders** and **rider → orders** (one to many). The rider's city always equals the store's city (0 mismatches).
- **Order → refund** (one to zero-or-one). 10,005 unique refund IDs. Each links to exactly one original order, and every original is a DELIVERED, non-test order. No order has more than one refund.
- **Hour → rider cost**. Join on the **IST** hour. Joining on the raw UTC hour of legacy rows would charge the wrong cost.
- **Store-night calendar → night orders**. The ₹2,300 cost belongs to each (night-enabled store × night) pair. It is shared across the orders that store delivered that night.

---

## 4. Missing values

| Where | Count | Is it a problem? |
|---|---|---|
| orders.promo_code empty | 280,899 | **No.** It means no promo was used. Discount is 0 on all of them. |
| orders.delivered_minutes empty | 18,921 | **No.** These are exactly the 8,793 CANCELLED + 10,128 REFUNDED rows. A cancelled order is never delivered, and a refund row is not a delivery. Every DELIVERED row has a value. |
| Every other column, every table | 0 | — |

So there are no "real" missing values. All blanks have a clear meaning. Stage 2 must not fill them with zeros (for example, cancelled orders must not count as delivered in 0 minutes).

---

## 5. Duplicates — what is and is not a duplicate

**Definition we used:** two rows are duplicates only if they have the **same order_id**. We did *not* treat rows as duplicates because they look similar.

| Check | Result |
|---|---|
| order_ids that appear more than once | 3,702 (each exactly twice) |
| Extra rows these create | 3,702 |
| Pairs that are byte-for-byte identical | 1,133 |
| Pairs that differ only in city spelling (same system) | 1,022 (= 2,155 same-system pairs − 1,133 identical) |
| Pairs from different systems (app + legacy_pos) | 1,547: timestamps look different, but after converting UTC to IST **all 1,547 show the same moment** |
| Pairs that differ in customer, store, rider, status, GMV, discount, fee, promo, promised or delivered minutes | **0** |
| Different order_ids with the same customer and the exact same timestamp | 0 |

Plain English: every duplicate is the same order logged twice, either by both systems or twice by the same system. The money is identical in both copies, so dropping one copy loses nothing. No pair conflicts.

Extra (second-copy) rows by type: delivered 3,461 · refund 123 · cancelled 101 · test 17.

**Ambiguity for Question 10:** the 17 test duplicates are removed anyway as test rows. So "duplicate rows removed" is either **3,702** (dedup first, on all raw rows) or **3,685** (excluding test rows first). We recommend deduplicating first and reporting 3,702, and showing the 17 test overlap in the cleaning audit. See §11.

After deduplication there would be 336,547 unique IDs: 316,981 delivered real orders, 8,661 cancelled, 10,005 refunds and 900 test orders. *These are preliminary counts for orientation only. The official Stage 2 numbers come after all cleaning rules are agreed.*

---

## 6. Timestamps (UTC vs IST)

- **app** rows look like `2026-11-10 18:02:19`: Indian time, with no zone marker. 238,025 rows.
- **legacy_pos** rows look like `2026-08-24T13:17:47Z`: the `Z` means UTC. **102,224 rows.** This is a perfect one-to-one match: every legacy_pos row ends in Z and no app row does.
- Converting UTC → IST adds 5 h 30 min. This changes the **date** of 10,423 legacy rows and flips the **night/day label** of 17,710 legacy rows. Skipping the conversion would therefore badly distort night metrics.
- Evidence the conversion is right: the 1,547 cross-system duplicate pairs line up to the exact second only after conversion. Also, after conversion, the hour-of-day pattern of legacy rows matches the app's pattern.
- All timestamps parse. After conversion, data runs from **3 Aug 2026 06:00:31 IST** to **23 Nov 2026 05:03:47 IST**.
- Rows per week (IST, week 1 starts Mon 3 Aug): weeks 1–8 have about 19,000 each, and weeks 9–16 about 23,000–23,600 each. A "week 17" holds just **36 rows, all refunds** stamped in the early hours of 23 Nov. They belong to week-16 orders (see §7).

---

## 7. Refunds — the biggest trap

| Fact | Result |
|---|---|
| Refund rows (raw / unique) | 10,128 / 10,005 |
| ID pattern | original order_id + `-R` |
| Link to original | 10,005 of 10,005 link; 0 orphans |
| Original order status | always DELIVERED, never test |
| Refund size | 20% to 100% of the original GMV, average 60% (partial refunds are the norm) |
| GMV / discount / fee on refund row | GMV negative; discount 0; delivery fee 0 |
| **Refund timestamp** | **always exactly 6 hours after the original order** |

Why this matters: the refund row's timestamp is the time of the *refund*, not the time of the *order*.

- All 1,357 refunds of night orders are stamped in day hours.
- 2,946 refund rows fall in night hours but belong to day orders.
- 1,461 refund rows sit in night hours *before* launch, when no night service existed. That is the signature of this trap.
- 632 night-hour refund rows after launch sit at stores that do not open at night.

So refunds must take their night/day label, city, week and experiment group **from the original order**. If not, the night refund rate (Question 9) is wrong.

Also, the original order keeps status DELIVERED. A refunded order is still a delivered order that later had money returned. It must not be removed from delivered counts, and the refund must not be counted as a second order.

---

## 8. Test orders

917 rows (900 unique after dedup). They are easy to spot: `is_test = True`, customer `C_TEST_QA` (not in customers.csv), order_id starting with `T` and GMV = ₹1.00. Some carry a promo, so on 171 rows the discount (up to ₹75) is larger than the GMV. Left in, they would create fake negative revenue and a fake customer. All four signals agree perfectly, so there is no ambiguous test row.

---

## 9. City spellings

| Canonical city | Raw spellings (row count) |
|---|---|
| Bengaluru | Bengaluru 80,300 · `bengaluru␣` (trailing space) 11,624 · Bangalore 11,578 · BLR 11,501 |
| Mumbai | Mumbai 72,839 · Bombay 15,687 · mumbai 15,577 |
| Gurugram | Gurugram 42,640 · Gurgaon 9,228 · gurugram 9,088 |
| Hyderabad | Hyderabad 42,111 · `hyderabad␣` (trailing space) 9,041 · Hyd 9,035 |

Each spelling maps to exactly one store city (cross-check against store_id: zero conflicts). The safest cleaning rule is to **take city from the store** (`stores.city` via store_id), and to keep the text mapping above only as a documented check.

---

## 10. The cost sheet explained

```
gross_margin_on_goods                    = 0.22
packaging_cost_per_order                 = ₹7
night_store_cost_per_store_per_night_inr = ₹2,300
note: Net revenue = 22% of (GMV − discount) + delivery fee.
      Night store cost applies to night-enabled stores for every night
      (00:00–04:00 IST) since launch, spread over that store-night's orders.
```

Rider cost by IST hour: **₹58** for 00–03, **₹42** for 04–05 and 22–23, **₹34** for 06–21.

In simple terms:

1. **Zippto does not keep the GMV.** Most of the basket price pays the supplier. Zippto keeps 22% of what the customer actually paid for goods (GMV minus discount), plus the full delivery fee.
2. **Every order costs** a rider (by hour) and ₹7 of packaging.
3. **Every night-enabled store costs ₹2,300 for every night it is open**, busy or not. This is a fixed cost. It is shared equally across the orders that store delivered that night.

Contribution margin per order = 0.22 × (GMV − discount) + delivery fee − rider cost − 7 − (₹2,300 ÷ orders that store delivered that night, night orders only)

*Illustrative example with made-up numbers (not from the data):* a ₹500 night order, no discount, control group (₹25 fee), at a store that delivered 30 orders that night: 0.22×500 + 25 − 58 − 7 − 2,300/30 = 110 + 25 − 58 − 7 − 76.67 = **−₹6.67**. The same order in the free-delivery group would be −₹31.67.

Facts from the data that matter for the cost:

- **Store-night calendar:** 16 night-enabled stores × 56 nights (28 Sep – 22 Nov) = **896 store-nights**, a fixed cost pool of 896 × ₹2,300 = ₹20,60,800.
- **Every one of the 896 store-nights has at least 10 delivered night orders.** In this dataset no store-night has zero orders, so the "include empty store-nights" rule does not change the total. We will still build the full calendar so the logic is correct and this result is proven, not assumed.
- Real night orders happen only at night-enabled stores. The only night-hour rows at other stores are the time-shifted refunds from §7.
- **Not specified by the cost sheet:** how refunds affect margin, and whether cancelled orders cost anything. This is a decision for you (see §13).

---

## 11. The experiment assignment explained

- **Unit:** the customer. All 42,000 customers were assigned on 28 Sep 2026: free_delivery **21,098**, control **20,902** (50.2% / 49.8%).
- **Integrity:** no duplicates, no customer in two groups, no customer missing a group.
- **City split** looks balanced: Bengaluru 7,255 vs 7,119, Mumbai 6,387 vs 6,254, Gurugram 3,729 vs 3,798, Hyderabad 3,727 vs 3,731. Formal balance tests are for Stage 6.
- **The treatment shows up in the data exactly as described:** after launch, every night order from a free_delivery customer has fee ₹0 and every night order from a control customer has fee ₹25. Day orders cost ₹15 for both groups, and before launch everyone paid ₹15 by day. No customer got the wrong price.
- **Promos are separate from the experiment:** NIGHT15 (15% off, max ₹75) is used at night by both groups, and SAVE15 is used by day. Both follow min(15% of GMV, ₹75) on 100% of rows.
- **Denominator rule:** "per assigned user" means divide by all 21,098 / 20,902 assigned users, including those who never ordered at night (and the 1,598 who never ordered at all). Dividing only by people who ordered would bias the result.
- Night orders have a 15-minute promise and day orders a 10-minute promise, so on-time % is judged against each order's own promise.

---

## 12. Data quality problems found (complete list)

| # | Problem | Rows affected (raw) | Severity | Fix in Stage 2 |
|---|---|---|---|---|
| 1 | Duplicate order_id (same order logged twice) | 3,702 extra rows (7,404 involved) | High | Keep one row per order_id (prefer the app copy). Log removed rows. |
| 2 | Mixed timezones (legacy_pos = UTC) | 102,224 | High | Convert UTC → IST properly; keep the original string |
| 3 | Refund timestamp ≠ order timestamp (+6 h) | 10,128 | High | Take refund timing, slot and attributes from the original order |
| 4 | Refunds stored as negative order rows | 10,128 (10,005 unique) | High | Move to a separate refund ledger linked by original_order_id |
| 5 | Test orders | 917 (900 unique) | High | Exclude `is_test = True`; verify T-prefix and C_TEST_QA match |
| 6 | City spelling variants incl. trailing spaces | 102,359 non-canonical rows | Medium | Canonical city from store_id; mapping table as a check |
| 7 | Cancelled orders | 8,793 (8,661 unique) | Medium | Exclude from delivered metrics; keep for reporting |
| 8 | All columns stored as text (`'9.0'`, `'True'`) | all | Low | Cast types explicitly |
| 9 | Test customer not in customers.csv | 917 | Low | Resolved by #5 |
| 10 | Discount > GMV | 171 (all test) | Low | Resolved by #5 |
| 11 | "Week 17" spill-over rows | 36 (all refunds) | Low | Resolved by #3 (attributed to week 16 orders) |
| 12 | Night-hour rows before launch, and at non-night stores | 1,473 / 640 (all refunds) | Low | Resolved by #3 |

Checks that came back clean: no unparseable timestamps, no orphan store or rider IDs, no rider/store city mismatch, no order before signup, no conflicting duplicate values, no non-test GMV below ₹53.51, no discount without a promo, no wrong experiment fee.

---

## 13. Recommended cleaning strategy (Stage 2 plan)

The raw files stay untouched in `data/raw/`. Each step writes to `data/processed/`, and each step logs row counts so the audit reconciles.

1. **Load as text and keep a row number** (`raw_row_id`) for traceability.
2. **Parse timestamps:** if the value ends in Z, read it as UTC and convert to Asia/Kolkata; otherwise read it as IST. Keep `created_at_raw`, `created_ist`, `ist_date`, `ist_hour` and `week` (1–16), and set `slot` = night if the IST hour is 0–3.
3. **Deduplicate on order_id** (all rows, before other filters). Assert that the two copies agree on every business field. Keep the app copy if there is one, else the first. Write `removed_duplicates.csv`.
4. **Split row types:** test (is_test) → `excluded_test`; REFUNDED → `fact_refunds`; DELIVERED/CANCELLED → `orders_clean`.
5. **Refund ledger:** `original_order_id` = id without `-R`; `refund_amount` = −gmv. Take slot, week, city, store and experiment group from the original order. Assert 100% linkage.
6. **Canonical city** from `stores.city`, plus a check against the spelling map.
7. **Cast types** and add flags: `is_delivered`, `is_on_time` (delivered_minutes ≤ promised_minutes), `is_since_launch` (≥ 28 Sep 2026 00:00 IST).
8. **Join dimensions** (customers, assignment, stores) and assert the row count does not change.
9. **Cleaning audit:** issue-level counts **and** unique excluded rows, reconciling raw 340,249 → final.
10. **Validation tests** (pytest): unique keys, no test rows left, all refunds linked, no UTC strings misparsed, totals reconcile, and the same counts from Python and SQL (DuckDB).

---

## 14. What we need from you before Stage 2

Please approve these defaults, or change any of them:

1. **Duplicates:** dedup on order_id across all raw rows first. Question 10 = 3,702, with the 17 test duplicates noted in the audit.
2. **Refund timing:** refunds inherit night/day, week, city and group from their original order.
3. **Refunds in contribution margin:** the official CM formula does not mention refunds. Options:
   - (a) follow it literally, with no refund deduction;
   - (b) also subtract the lost margin on refunded goods, 22% × refund amount;
   - (c) subtract the full refund as cash returned.

   **Recommended: (b)**, reported next to (a) so either reading is visible.
4. **Cancelled orders:** excluded from all delivered metrics and from the store-night cost denominator. We will assume they cost nothing, because the cost sheet assigns them no cost.
5. **Store-night denominator:** delivered, non-test night orders at that store that night. The calendar covers 16 stores × 56 nights.
6. **Tools for Stage 2:** Python (pandas) + DuckDB SQL, run from a Jupyter notebook. You will need Python 3.10+ with `pandas`, `duckdb`, `jupyter` and `pytest` installed locally.

Files to save now (repo layout):

```
zippto-night-owl-intelligence/
  data/raw/                         <- the 9 unzipped files, unchanged
  src/01_inspect_raw_data.py        <- inspection script
  docs/stage1_data_inspection_report.md
  docs/data_dictionary.csv
```

Run it with `python src/01_inspect_raw_data.py data/raw`. Every number in this report should match its output.
