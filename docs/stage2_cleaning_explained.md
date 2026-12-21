# Stage 2: the cleaning pipeline explained

*A study guide to `src/clean_pipeline.py`, `sql/crosscheck_counts.sql` and `tests/test_cleaning.py`. Read it with the code open beside it. Every number quoted here was produced on your own machine on 21 Dec 2026, and both checks passed: SQL agreed with pandas on 14 of 14 numbers, and 36 of 36 tests passed.*

---

## The big picture in one paragraph

Raw data is evidence, so we never edit it. Instead, a script reads it, applies written rules, and saves new tables. Each rule leaves a trail: a count in the log, a row in an audit file, and a test that would fail if the rule broke. Anyone can delete `data/processed`, run one command, and get identical results. That property is called **reproducibility**, and it is what makes the numbers defensible.

```
data/raw (read-only)
   │  Step 1 load as text + raw_row_id
   │  Step 2 timestamps → IST
   │  Step 3 dedup on order_id ──────────────► duplicates_removed.csv   (3,702)
   │  Step 4 cast types, add flags
   │  Step 5 split ──┬─ test ────────────────► orders_test_excluded.csv (900)
   │                 ├─ refund ──┐
   │                 ├─ cancelled ───────────► orders_cancelled.csv     (8,661)
   │                 └─ delivered ─┐
   │  Step 6 join dims             │
   │  Step 7 refund ledger ◄───────┴─────────► refunds_ledger.csv       (10,005)
   │  Step 8 store-night calendar ───────────► store_night_calendar.csv (896)
   │  Step 9 reconcile + save ───────────────► orders_delivered.csv     (316,981)
   ▼                                           cleaning_audit.csv, reports/stage2_cleaning_audit.md
```

---

## Configuration block (top of the file)

```python
ROOT = Path(__file__).resolve().parents[1]
```
`__file__` is the script's own path (`...\src\clean_pipeline.py`). `.parents[1]` goes up two levels, to the project root. Because of this, the script finds `data/raw` no matter which folder you run it from.

```python
LAUNCH = pd.Timestamp("2026-09-28 00:00:00", tz=IST)
STUDY_END = pd.Timestamp("2026-11-23 00:00:00", tz=IST)
NIGHT_HOURS = {0, 1, 2, 3}
```
Every business constant lives here and only here. If the definition of night ever changes, you edit one line. **Interview point:** "magic numbers" scattered through code are a classic source of inconsistent results.

`log()` prints each count and stores it. Those stored counts become `cleaning_audit.csv`, so the audit is generated *by the same code that did the work*. It cannot drift out of sync.

---

## Step 1: load as text

```python
read = dict(dtype=str, keep_default_na=False)
```
- `dtype=str`: pandas would otherwise guess types, and its guesses can change data. For example, it would read the text `'True'` as a boolean, or turn the empty `delivered_minutes` into NaN before we've decided what blank means.
- `keep_default_na=False`: keep empty cells as `''`, so *we* decide their meaning in Step 4.

```python
orders.insert(0, "raw_row_id", np.arange(2, len(orders) + 2))
```
Each row gets its line number in `orders.csv`. Line 1 is the header, so data starts at 2. Any cleaned row can be traced back to the exact raw line. This is your **audit trail**.

---

## Step 2: UTC → IST

```python
mismatch = is_utc != (orders["source_system"] == "legacy_pos")
assert not mismatch.any()
```
We decide the zone from the format (a trailing `Z`). We also insist that the format agrees with the source system. If a future file broke that pattern, the script stops instead of silently mislabelling times.

```python
pd.to_datetime(raw[is_utc], format="%Y-%m-%dT%H:%M:%SZ", utc=True).dt.tz_convert(IST)
pd.to_datetime(raw[~is_utc], format="%Y-%m-%d %H:%M:%S").dt.tz_localize(IST)
```
This is the key distinction, and you must be able to explain it:
- **`tz_convert`** keeps the *same moment* and changes the clock reading: 13:17 UTC becomes 18:47 IST. Use it for UTC rows.
- **`tz_localize`** keeps the *same clock reading* and attaches a zone label. Use it for app rows, which are already IST.

Using `tz_localize(IST)` on UTC rows would be the classic bug the brief warns about ("do not simply change the timezone label"). It would shift those orders 5½ hours and relabel 17,710 of them between night and day.

`format=` is given explicitly, so pandas never guesses. Any row that doesn't match raises an error.

The original text is kept in `created_at_raw`, and `timestamp_zone_raw` records which zone it was in.

---

## Step 3: deduplicate

```python
orders["_prefer"] = (orders["source_system"] != "app").astype(int)
orders = orders.sort_values(["order_id", "_prefer", "raw_row_id"])
is_extra = orders.duplicated("order_id", keep="first")
```
We sort so the row we want to keep comes first within each order_id: the app copy first (it records native IST), then the earliest raw line. Then `duplicated(keep="first")` marks the *second* copy as extra.

```python
conflicts = {c: int((pairs.groupby("order_id")[c].nunique() > 1).sum()) for c in BUSINESS_FIELDS + ["city_canonical"]}
assert sum(conflicts.values()) == 0
```
This is the safety net. For every duplicated id, it counts how many distinct values each business field has. If any pair disagreed on GMV, customer, time (after IST conversion) and so on, we would *not* be allowed to just drop one copy. The script would stop and we would investigate. The result was **0 conflicts**, which is the evidence that dropping 3,702 rows removes no real transaction.

Each removed row is saved with `kept_raw_row_id`, which says which row survived, and `pair_type`:
- **cross_system (1,547):** app + legacy_pos copies of the same order.
- **exact_copy (1,133):** byte-for-byte identical rows.
- **same_system_city_spelling (1,022):** the same system logged it twice, with different city spelling.

**Why dedup first, before removing tests?** That was the rule you approved. It gives one clear number for Question 10 (3,702). The 17 test duplicates are reported separately in the audit, so nothing is hidden.

---

## Step 4: types and flags

- `to_bool()` maps only `'True'`/`'False'` and fails on anything else. That's safer than `astype(bool)`, which turns *any* non-empty text, even `'False'`, into True.
- `delivered_minutes`: empty becomes missing (`<NA>`), **never 0**. A cancelled order was not delivered in 0 minutes. The `Int64` type (capital I) allows whole numbers *and* missing values.
- `week = (created_ist − 3 Aug 00:00 IST).days // 7 + 1`. `//` is whole-number division, so days 0–6 are week 1 and so on.
- `is_night = ist_hour in {0,1,2,3}`. An order at 03:59:59 is night, and one at 04:00:00 is day. A test checks this boundary.
- `is_since_launch = created_ist >= 28 Sep 00:00 IST`.

---

## Step 5: split into four groups

Order matters: **test is checked first**. A test order that was cancelled therefore goes to the test file, not the cancelled file, so no row can land in two groups.

```python
assert (signals.nunique(axis=1) == 1).all()
```
The three test signals (flag, customer `C_TEST_QA`, id starting with `T`) must agree on every row. If even one row had `is_test=False` but customer `C_TEST_QA`, we'd want to know.

---

## Step 6: join dimensions safely

```python
df.merge(..., how="left", validate="many_to_one")
assert len(df) == n
```
- `how="left"` keeps every order, even if the lookup failed. (The next assertions would then catch the missing value.)
- `validate="many_to_one"` makes pandas *prove* that the right-hand table has one row per key. If stores.csv ever had a store twice, every order at that store would silently double, which is the "row multiplication" the brief warns about. With validate, it errors instead.
- The row count assertion is a second guard against the same problem.

We also assert that each customer's home city equals the city of the store that served them. It does for every row, which supports using `stores.csv` as the city source.

---

## Step 7: refund ledger

```python
r["original_order_id"] = r["order_id"].str.removesuffix("-R")
led = r.merge(orig, ..., how="left", validate="one_to_one", indicator=True)
assert (led["_merge"] == "both").all()
```
`indicator=True` adds a column saying whether each refund found its order. We require all 10,005 to say "both", meaning 0 orphans. `one_to_one` proves no order has two refunds.

**Inheritance (approved rule):** the ledger's `slot`, `week`, `city`, `store`, `experiment_group` and `order_created_ist` all come from the *original order*. The refund's own timestamp is kept as `refund_created_ist` for audit, along with `refund_slot_if_misused`: the label you'd wrongly get from the refund row itself. That label is wrong for **4,303** refunds. Every refund is stamped exactly 6 hours after its order, which pushes night orders into the day and day orders into the night.

`refund_amount = −gmv`, stored as a positive number. Delivered orders also get `refund_amount`, `has_refund` and `net_gmv = gmv − refund_amount`. The refunded order **stays a delivered order**: it was delivered, and money was returned later.

---

## Step 8: store-night calendar

```python
cal = night_stores.merge(pd.DataFrame({"night_date": nights}), how="cross")
```
A **cross join** pairs every night store with every night: 16 × 56 = 896 rows. It is built from the *stores table and the date range*, not from orders. That is the whole point: a store that had zero orders on a night would still get a row and still cost ₹2,300. In this dataset no store-night had zero orders (the minimum is 10), but the logic doesn't depend on that.

Order counts are then *left-joined* onto the calendar. Missing counts become 0, and `cost_per_delivered_order = 2,300 / orders`. A test proves that the allocated cost adds back up to 896 × ₹2,300.

Three assertions protect the calendar's assumptions:
- no night orders at day-only stores;
- no night orders before launch;
- no delivered orders after 22 Nov.

---

## Step 9: reconcile

```python
assert len(removed) + len(test) + len(refunds) + len(cancelled) + len(delivered) == raw_n
```
Every raw row must land in **exactly one** bucket: 3,702 + 900 + 10,005 + 8,661 + 316,981 = 340,249. This is the "unique excluded rows" view the brief asks for.

The audit report *also* shows issue-level counts, which overlap. For example, 917 raw test rows includes 17 that were also duplicates. Keeping the two views apart is what makes the reconciliation mathematically clean.

---

## The SQL cross-check: why it counts as independent evidence

`sql/crosscheck_counts.sql` reads the **raw** CSVs, not pandas' outputs, and redoes the logic in a different language with different functions:
- **IST conversion:** `strptime(...) + INTERVAL 330 MINUTE`, plain arithmetic, instead of a timezone library. This is valid because India has no daylight saving.
- **Dedup:** `QUALIFY row_number() OVER (PARTITION BY order_id ORDER BY (source_system <> 'app'), rn) = 1`. In words: number the rows inside each order_id, app first, and keep number 1.
- **Calendar:** `CROSS JOIN generate_series(DATE '2026-09-28', DATE '2026-11-22', INTERVAL 1 DAY)`.
- **Money:** summed in paise (₹ × 100) as whole numbers, so the two tools can be compared exactly, without decimal rounding noise.

All 14 numbers matched, including total delivered GMV to the paisa. One honest limitation: the "rows with unknown status" check is 0 on the pandas side because the pipeline *asserts* there are none, rather than counting them.

---

## The tests: what each group protects

| Group | Protects against |
|---|---|
| Raw fingerprints (9) | someone or something editing raw data |
| Reconciliation (2) | rows lost or counted twice |
| Duplicates (2) | wrong dedup count; an order surviving twice |
| Test orders (2) | test orders leaking into metrics |
| Refunds (4) | orphan refunds, wrong amounts, refunds taking their own (wrong) timing |
| Timestamps (4) | label-only "conversion", shifting app rows, wrong offset |
| Night boundaries (4) | 04:00 counted as night; night orders before launch |
| City and types (5) | non-canonical cities, on-time computed wrongly, experiment fee mismatch |
| Calendar (3) | missing store-nights, cost not fully allocated |
| SQL vs pandas (1) | any disagreement between the two methods |

---

## Questions you should be ready for (and your answers)

- **"How do you know dropping 3,702 rows didn't remove real orders?"** Every duplicated id had exactly two copies with identical customer, store, rider, status, GMV, discount, fee, promo, minutes and IST time. The pipeline asserts this and would stop otherwise. No two *different* order ids share the same customer and exact timestamp, so we did not treat look-alikes as duplicates.
- **"Why take city from the store and not clean the text?"** The store is a controlled key that always maps to one city, while the text field has 13 spellings. We still keep the raw text and a mapping table to show that every spelling agrees with its store.
- **"Why do refunds use the original order's time?"** Refund rows are stamped exactly 6 hours later. Using their own time would mislabel 4,303 refunds and put 1,461 "night" refunds before night service even existed.
- **"Why build the calendar from stores × dates instead of from orders?"** Fixed costs exist whether or not orders arrive. A calendar built from orders can never contain a zero-order night, so it would hide exactly the cost the CFO cares about.
- **"Are cancelled orders free?"** The cost sheet assigns them no cost, so we assume so. They're kept in their own file in case a later analysis needs them. This assumption is documented.

## Common mistakes this pipeline avoids

1. Changing the timezone label instead of converting the moment.
2. Deduplicating on "similar-looking" rows instead of the order key.
3. Treating refunds as orders, or filing them under the hour the refund happened.
4. Filling missing delivery minutes with 0.
5. Joining without `validate=`, which silently multiplies rows.
6. Allocating store cost only over store-nights that had orders.
7. Editing raw files, or generating audit numbers by hand.
