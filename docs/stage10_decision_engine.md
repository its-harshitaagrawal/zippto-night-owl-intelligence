# Stage 10: The Night Owl Decision Intelligence Engine

**Files:**
- `src/decision_engine.py`: the engine (inputs, simulator, recommendation rules, hour actions, customer value, Ask Night Owl).
- `sql/stage10_engine_inputs.sql`: the measured inputs.
- `sql/stage10_ask_night_owl.sql`: the 10 approved questions.
- `dashboard/app.py`: pages 7–11 added.
- `tests/test_decision_engine.py`: 9 tests (112 in total).
- Outputs in `reports/stage10/*.csv`.

All numbers below come from `python src/decision_engine.py`. The script prints money as "Rs 381,421" so the Windows console stays plain ASCII; the dashboard and this document show the same values in Indian format (₹3,81,421).

---

## What the engine adds

Stages 4–8 answered **"what happened?"** Stage 10 answers **"what should we do, and what is each option worth?"**

It never invents an effect. Every lever is labelled with how much we actually know about it:

| Lever | Status | Source |
|---|---|---|
| ₹25 fee vs free night delivery | **Measured** in a randomised experiment | Stage 6: fee is exactly ₹25 (control) or ₹0 (free); lift 7.46% recent, 14.85% whole test |
| Demand if nothing changes | **Measured / forecast** | Stage 8 forecast, weeks 17–20 |
| Closing stores | **Untested**. The data always had 4 stores per city. | Assumption slider: % of a closed store's orders kept (default 100% = best case) |
| Closing earlier | **Untested** | Uses each city's real hour mix. Assumption slider: % of cut-hour orders that move earlier (default 0%) |
| Store cost when hours are cut | **Cost sheet says flat** ₹2,300 per store-night | A what-if switch makes it pro rata |

**Safety flag.** If a scenario makes the *average* store-night busier than the *busiest* store-night ever recorded in that city, the engine flags it. The data cannot tell us whether riders and stores could cope, or whether delivery times would hold.

## 1. Measured inputs

| City | Forecast night orders (4 wks) | Free-delivery share | Margin before store cost: pays ₹25 / free | Demand, wk 13–16 vs 9–12 | Busiest store-night ever |
|---|---|---|---|---|---|
| Bengaluru | 4,892 | 53.0% | ₹58.82 / ₹35.53 | −7.3% | 66 |
| Mumbai | 4,444 | 54.7% | ₹58.96 / ₹33.57 | −3.0% | 61 |
| Gurugram | 2,476 | 54.5% | ₹58.06 / ₹33.82 | −3.9% | 35 |
| Hyderabad | 2,340 | 52.5% | ₹61.10 / ₹34.46 | −6.1% | 34 |

"Margin before store cost" uses the same definition as the Stage 4 break-even: net revenue − rider − packaging − 22% refund loss. The gap between the two groups is about ₹25, because the delivery fee is the only thing that differs.

## 2. The simulator

**How one city is calculated:**
1. Start from the Stage 8 forecast. Split it into orders from free-delivery customers and from fee-paying customers, using the city's measured share.
2. **Offer.**
   - *Stop free delivery:* free customers' orders shrink by the measured lift (÷ 1.0746), and each of their orders earns ₹25 more.
   - *Free for all:* fee-paying customers' orders grow by the lift, and each earns ₹25 less.
3. **Hours.** Keep only the share of orders in the hours still open (plus any share moved earlier, if you set one).
4. **Stores.** Orders × (stores kept + stores closed × retention) ÷ 4. Store cost = stores × 7 nights × 4 weeks × ₹2,300.
5. Night CM = orders × margin before store cost − store cost.

**Built-in proof.** With every control at its default, the simulator reproduces the Stage 8 expected loss *to the rupee* in every city. The script asserts this and a test checks it.

### Ready-made scenarios (next 4 weeks, all cities)

| Scenario | Night CM | Change vs today | Flag |
|---|---|---|---|
| 0. Nothing changes | −₹3,81,421 | – | |
| 1. Stop free delivery (measured) | −₹2,22,776 | **+₹1,58,645** | |
| 2. Free delivery for everyone (measured) | −₹5,28,550 | −₹1,47,129 | |
| 3. 3 stores per city, all orders kept | −₹1,23,821 | +₹2,57,600 | |
| 4. 2 stores per city, all orders kept | +₹1,33,779 | +₹5,15,200 | ⚠ busier than ever seen |
| 5. Close at 03:00, cost sheet | −₹4,46,908 | −₹65,487 | |
| 6. Close at 03:00, cost pro rata (what-if) | −₹1,89,308 | +₹1,92,113 | |
| 7. Stop free delivery + 3 stores | +₹34,824 | +₹4,16,245 | |
| 8. Stop night delivery entirely | ₹0 | +₹3,81,421 | |
| 9. Combined: stop free delivery, Mumbai 3 stores, pause Gurugram + Hyderabad nights | +₹81,663 | +₹4,63,084 | |

**How to read it:**
- **Stopping free delivery is the one change backed by a randomised test.** It cuts the expected loss by about ₹1.6 lakh over 4 weeks.
- **Closing earlier makes things worse under the cost sheet** (scenario 5). The store cost is charged per night whatever the hours, so cutting an hour only loses that hour's margin. It helps only if the cost really falls with hours (scenario 6), which the cost sheet does not say.
- Scenarios with fewer stores look good, but they are **best cases**: every customer of a closed store is assumed to order from another one. The 2-store version also asks stores to be busier than they have ever been. These are things to pilot, not forecasts.
- Scenario 9 is the engine's combined plan. Its Mumbai part is untested and its Gurugram and Hyderabad part is a pause. It is the only mix here that is positive without breaking observed volumes.

## 3. City recommendations

The rules are written once in `RULES` in the code and shown in the dashboard. Fixes are tried smallest first:
1. stop free delivery;
2. 3 stores;
3. stop free delivery + 3 stores;
4. 2 stores;
5. stop free delivery + 2 stores.

| Label | Rule |
|---|---|
| SCALE | ≥ 100% of break-even and demand not falling more than 5% |
| OPTIMISE | ≥ 75% of break-even, **or** a fix reaches break-even without any store busier than ever observed |
| EXIT CANDIDATE | < 50% of break-even **and** no fix reaches break-even within observed volumes |
| INVESTIGATE | everything else |

| City | Label | Why (from the script) |
|---|---|---|
| Bengaluru | **OPTIMISE** | At 88% of break-even. Stopping free delivery alone gives 42.1 orders per store-night and +₹23,673 night CM in 4 weeks. |
| Mumbai | **OPTIMISE** | At 78%. Smallest fix: 3 stores instead of 4, giving 52.9 orders per store-night (busiest ever 61) and +₹7,125. Untested: assumes customers of the closed store order from the others. |
| Gurugram | **EXIT CANDIDATE** | At 43%. Even after stopping free delivery with only 2 stores and every order kept, a store would need 42.5 orders a night; the busiest night ever was 35. |
| Hyderabad | **EXIT CANDIDATE** | At 43%. Same test: 40.3 orders a night needed vs a busiest-ever 34. |

"EXIT CANDIDATE" means *put this on the table for a decision*. It does not mean *close it*. Things the data cannot see (strategy, competitors, brand) could still justify keeping a city.

## 4. City × hour: keep or cut?

The value of keeping an hour open per store-night = orders in that hour per store-night × margin before store cost.
- **Under the cost sheet**, all 16 city-hours are **KEEP**. Every hour earns some margin, and closing it saves no store cost.
- **What-if: cost falls pro rata (₹575 per hour)**: 13 of 16 city-hours become **CUT**. Only Bengaluru 00–01 h and 01–02 h and Mumbai 00–01 h stay KEEP. In Gurugram and Hyderabad, even midnight–1 AM doesn't cover a quarter of the store cost.

**What this means:** the hours are not the problem. Store-nights with too few orders are.

## 5. Customer value

| Night segment | Customers | Night margin before store cost (8 weeks) | Share |
|---|---|---|---|
| One-time (1 order) | 1,281 | ₹60,530 | 4.5% |
| Occasional (2–3) | 4,116 | ₹4,86,798 | 36.2% |
| Regular (4+) | 3,571 | ₹7,98,579 | 59.3% |
| **Total** | 8,968 | **₹13,45,907** | |

The total equals Stage 4's "night margin before store cost of about ₹13.46 lakh", against ₹20.61 lakh of store cost. Regulars carry about 59% of night margin in every city. Because Stage 7 found no daytime spillover, pausing night delivery in a city is not expected to cost day margin. That is an inference: the data never shows night delivery being switched off.

## 6. Ask Night Owl

There are 10 approved questions, for example "Which 10 store-nights lost the most money in a city?" and "How busy is each night store in a city?". Each is a fixed, tested SQL query in `sql/stage10_ask_night_owl.sql`.

Why it is safe:
1. **No free text.** The user picks a question from a list. The only input is a city, chosen from the 4 real cities and passed as a bound parameter (`$city`), never pasted into SQL.
2. **The loader refuses** any query in the file that contains `INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ATTACH`, `COPY` and similar, or a second statement.
3. **The database is opened read-only** as a second lock.
4. **Tests** run every question, check two of them against verified numbers (29,343 night orders and the Stage 4 break-evens), and check that an injection attempt and a file with `DELETE` are both rejected.

## 7. Executive scorecard (dashboard page 11)

The scorecard is one screen:
- the verdict: −₹7,14,893 in 8 weeks, and 795 of 896 store-nights lost money;
- four headline numbers;
- each city's label with its reason;
- the worth of the main levers.

Its footnote separates what is measured (the fee) from what is a best case (stores).

---

## Limits to state in any presentation

- **Store closures and earlier closing were never tested.** Their numbers are best cases under stated assumptions. A 2–4 week pilot in one city would turn them into measurements.
- **The lift used for "stop free delivery" is the recent one (7.46%).** With the whole-test lift (14.85%), more orders disappear when the offer stops, so the saving is smaller: about ₹1,31,584 instead of ₹1,58,645 over 4 weeks (checked in the simulator). Either way, stopping free delivery saves money.
- **All figures cover 4 weeks and contribution margin only.** Fixed overheads outside the cost sheet, and any one-off cost of closing stores, are not in the data.
- **"Busiest ever observed" is a simple capacity guard,** not a capacity model.
