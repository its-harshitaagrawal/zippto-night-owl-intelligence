# Stage 15: final quality-assurance checklist

Analyst: Harshita Agrawal. Run: `python src/qa_audit.py` (results saved to `reports/stage15/qa_results.csv`). `tests/test_qa.py` fails the test suite if any of the 15 checks fails, so the audit re-runs with every `python -m pytest` (1,152 tests: 1,146 passed, 6 skipped, 0 failed on 27 Dec 2026).

**How this audit differs from the earlier tests.** Wherever possible, each check recomputes the result from the **raw files** or by a **different calculation** from the one that produced it. Examples: delivered orders are recounted straight from `orders.csv`; every order's contribution margin is recomputed from `cost_sheet.json` and `cost_rider_by_hour.csv`; the experiment lift and confidence interval are recomputed with a fresh query and compared with Stage 6.

## Automated checks (the brief's 15 areas)

| # | Area | What is checked | Result on the development copy |
|---|---|---|---|
| 1 | Duplicate removal | Raw rows minus distinct raw order_ids = 3,702; the model has exactly one row per order_id | PASS: 3,702, unique |
| 2 | UTC-to-IST conversion | Every legacy_pos order's IST time = raw UTC time + 5 h 30 min; every app order's time is unchanged | PASS: 0 of 94,603 legacy orders wrong, 0 app orders changed |
| 3 | Midnight boundary | Night = IST hour 0–3 on every order; hour, slot and night flag agree | PASS: 0 mismatches. Using the raw UTC hour would have mislabelled 15,484 legacy orders |
| 4 | City mappings | Each order's city = its store's city; 4 canonical cities | PASS: 0 mismatches, 4 cities |
| 5 | Refund reconciliation | 10,005 refunds, none orphaned, each with its original order's slot, city and week; refund money equal in the ledger, on the orders and in the raw refund rows | PASS: ₹33,74,553.45 in all three |
| 6 | Delivered-order filtering | Distinct DELIVERED, non-test order IDs counted straight from raw = rows in the model | PASS: 316,981 = 316,981 |
| 7 | Test-order exclusion | No test order or test customer left; 900 unique test orders in raw | PASS: 0 left, 900 in raw |
| 8 | Financial calculations | Net revenue, CM before refunds and CM recomputed for all 316,981 orders from the raw cost files | PASS: largest difference ₹0.000000; night CM −₹24.36 per order |
| 9 | Zero-order store-night costs | Calendar = 16 night stores × 56 nights; cost pool = ₹20,60,800 and all of it reaches the P&L | PASS: 896 store-nights, 0 with zero orders, ₹20,60,800 allocated |
| 10 | SQL/Python reconciliation | Every Stage 5 value matches between DuckDB SQL and Python | PASS: 32 of 32 |
| 11 | Experiment assignment integrity | One assignment per customer, two groups, every night order charged its group's fee | PASS: 42,000 customers (21,098 free, 20,902 control), 0 wrong fees |
| 12 | Statistical calculations | Lift and Welch 95% CI for night orders per assigned user, recomputed and compared with Stage 6 | PASS: lift 14.85%, difference 0.0966 (95% CI 0.0670 to 0.1262), identical to Stage 6 |
| 13 | Dashboard metrics | The dashboard's own KPI function returns the audit's values | PASS: 29,343 night orders, −₹24.36, 795 of 896 store-nights losing |
| 14 | Forecast validation | The chosen method has the lowest backtest error; the Stage 10 baseline equals the Stage 8 forecast | PASS: average of last 7 nights (WAPE 7.27%); 14,152 orders and −₹3,81,421 in both |
| 15 | Report consistency | Five key numbers, recomputed here, appear in README.md and the CFO memo | PASS: 0 missing |

## Checks done by a person (not automatable)

| Check | How | Status |
|---|---|---|
| Hand calculation of one order | `src/spot_check.py`, then redo the arithmetic with a calculator (Stage 12) | Done 25 Dec 2026: the script printed the same order and inputs on the analyst's PC, and the analyst's calculator result (−68.795) matches the model (−68.80). Details in `docs/ai_judgment.md` section 4 |
| Public repository has no private data | `src/check_public_safe.py` before every push; signed-out check of the live repo | PASS: raw data, database and customer-level files return "not found" on GitHub |
| PDF report | Every page rendered and reviewed for layout, captions and numbers | Done (32 pages) |
| Dashboard | Every page renders in an automated test (`tests/test_dashboard.py`); run locally and compared with the report | Done on the analyst's PC (Stage 9–10) |

## Problems found during QA

| Found | Problem | Fix |
|---|---|---|
| First audit run | Check 5 compared refund money with the raw refund rows *including* 123 duplicate refund rows, so the raw total looked ₹25,431.55 too high | A bug in the audit, not in the pipeline: raw refunds are now counted once per refund ID, as the pipeline does |
| First audit run | Check 15: the README did not state the measured ₹1,58,645 saving from stopping free delivery | Added to the README's summary paragraph |
| Writing the audit | The audit prints the ₹ sign, which can fail on a Windows console that is not set to UTF-8 | The script sets its output to UTF-8 |

## Known limits that QA cannot remove

- Two-way agreement (SQL vs Python, audit vs pipeline) catches coding slips, not a shared misunderstanding of a definition. The definitions come from the dataset's README and questions.md and were approved before coding.
- Store closures and shorter hours were never observed, so those scenarios cannot be validated against data.
- Only 8 weeks of post-launch data exist; the forecast's backtest covers at most 4 weeks ahead.
